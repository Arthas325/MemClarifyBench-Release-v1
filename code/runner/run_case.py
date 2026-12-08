# -*- coding: utf-8 -*-
"""Run one (agent, condition, case) session and write a complete trace.

Usage:
    python -m runner.run_case --case 1 --agent codex --condition NoMem

Everything the agent ever sees is logged, and every question/answer pair is logged,
so the run is fully replayable and auditable (the user's explicit requirement:
"记录过程（问了什么，答了什么）").
"""
import argparse
import copy
import json
import re
import sys
import time
from pathlib import Path

from .config import (MAX_TURNS, MAX_QUESTIONS_PER_TURN, RUNS_DIR, SYSTEM_PROMPT,
                     VIRTUAL_TODAY_ISO, POST_BUDGET_EXTRA_TURNS, build_user_message,
                     INJECTION_PROMPT, INJECTION_NATIVE, INJECTION_MCP)
from .data_loader import load_case, stage_attachments, memory_texts
from .parse_turn import parse_turn
from .user_sim import ReplayRouter, UNDETERMINED_REPLY, build_simulator


def get_adapter(name, injection=INJECTION_PROMPT, native_memory_off=None, **kw):
    """Build a harness adapter by name.

    Every adapter implements the same contract (see adapters/base.py) so a run is
    described by (agent, injection, condition) and the judging path never varies.

    `injection` is forwarded as `native_memory_off` where the adapter supports it:
    dimension C=1 REQUIRES the harness' native memory to be off, while C=2 requires it
    to be ON (that IS the independent variable of that row). An adapter that cannot
    honour the requested mode must fail loudly, not silently fall back.

    `native_memory_off` overrides that derivation. run() sets it explicitly because the
    rule is not purely a function of the injection mode: a NoMem run under C=2 also needs
    native memory OFF (there is nothing to deliver), and that decision belongs to the
    caller that knows the condition.
    """
    from .config import normalize_injection
    injection = normalize_injection(injection)
    aliases = {"cc": "claude", "claude-code": "claude", "claude_code": "claude"}
    name = aliases.get(name, name)
    # C=① keeps the harness' native memory OFF; C=② turns it ON and uses it as the
    # delivery channel. Codex and opencode were built with the switch fixed at "off"
    # when only the C=1 row existed, so it is passed explicitly here.
    if native_memory_off is None:
        native_memory_off = (injection == INJECTION_PROMPT)
    if name == "codex":
        from .adapters.codex_adapter import CodexAdapter
        return CodexAdapter(native_memory_off=native_memory_off, **kw)
    if name == "opencode":
        from .adapters.opencode_adapter import OpencodeAdapter
        return OpencodeAdapter(native_memory_off=native_memory_off, **kw)
    if name == "claude":
        from .adapters.claude_adapter import ClaudeAdapter
        return ClaudeAdapter(native_memory_off=native_memory_off, **kw)
    if name == "openclaw":
        import os as _os
        from .adapters.openclaw_adapter import OpenclawAdapter
        # EXP_OPENCLAW_GATEWAY=1 also selects the shared warm batch profile, which is
        # what makes the Gateway fast: a per-run profile would pay a ~280 s cold start.
        return OpenclawAdapter(native_memory_off=native_memory_off,
                               shared_profile=_os.environ.get("EXP_OPENCLAW_GATEWAY", "")
                               not in ("", "0", "false"), **kw)
    if name == "tac":
        from .adapters.tac_adapter import TacAdapter
        # TAC's agent runs inside tac-server and a turn is a WebSocket cycle, so this
        # adapter needs no CLI path. Its native-memory switch is options.memory.enabled
        # (default TRUE), which is exactly what native_memory_off maps onto.
        return TacAdapter(native_memory_off=native_memory_off, **kw)
    raise SystemExit("unsupported agent: %s (known: codex, opencode, claude, openclaw, tac)"
                     % name)


def prepare_adapter(adapter, injection=INJECTION_PROMPT):
    """One-time per-batch setup (isolated profile seeding, native-memory audit).

    Returns a dict recorded in the trace so the report can PROVE the memory condition
    instead of promising it -- for BOTH rows: "native memory was off" (C=1) and "the
    native store really received these memories" (C=2) are both claims about the central
    independent variable, and both are recorded as evidence here.
    """
    info = {"agent": adapter.name,
            "injection": injection,
            "native_memory_off": dict(getattr(adapter, "native_memory_off_evidence", {})),
            "prepared": None, "problems": []}
    if injection == "none":
        # NoMem BRANCH: no memory is delivered along any channel, so there is no delivery
        # mechanism to check. What still runs (below) is the isolation audit -- proving
        # the harness' own memory is off is THE requirement of this row.
        pass
    elif injection == INJECTION_MCP:
        # C=③ : our memory mechanism, mounted as an MCP server. Unlike C=1 (a prompt block)
        # and C=2 (the harness' own store), nothing about the memories lives inside this
        # process: the batch seeds a partition, the server answers, and the AGENT decides
        # whether to call it. So there is no adapter capability to require here -- what must
        # be proven is that the mount exists, which the adapter reports via `mcp_config`.
        if not getattr(adapter, "mcp_config", None):
            info["problems"].append(
                "injection=mcp but adapter %s has no mcp_config: the C=3 row would run "
                "with no memory channel at all (indistinguishable from NoMem)"
                % adapter.name)
    elif injection not in (INJECTION_PROMPT, INJECTION_NATIVE):
        info["problems"].append(
            "injection=%r not implemented for %s: only prompt (C=1), native (C=2) and "
            "mcp (C=3)" % (injection, adapter.name))
        return info
    elif injection == INJECTION_NATIVE and not hasattr(adapter, "seed_native_memories"):
        info["problems"].append(
            "adapter %s has no seed_native_memories(): the C=2 row cannot be delivered"
            % adapter.name)
        return info
    if hasattr(adapter, "prepare"):
        try:
            info["prepared"] = adapter.prepare()
        except Exception as e:  # noqa: BLE001
            info["problems"].append("prepare() failed: %s" % e)
    if hasattr(adapter, "check_native_memory"):
        try:
            info["problems"].extend(adapter.check_native_memory() or [])
        except Exception as e:  # noqa: BLE001
            info["problems"].append("check_native_memory() failed: %s" % e)
    return info


def _redact_secrets(value):
    """Mask token-shaped values before any evidence reaches a trace."""
    if isinstance(value, dict):
        # Mask only actual credential values. A generic string regex would also hit long
        # profile/config paths and make a trace unrunnable for audit.
        out = {}
        for k, v in value.items():
            if k in ("token", "apiKey", "api_key", "TAC_MEMORY_TOKEN") and isinstance(v, str):
                out[k] = v[:6] + "***" + v[-4:] if len(v) > 12 else "***"
            else:
                out[k] = _redact_secrets(v)
        return out
    if isinstance(value, list):
        return [_redact_secrets(v) for v in value]
    if isinstance(value, str):
        def _mask(m):
            tok = m.group(0)
            return tok[:6] + "***" + tok[-4:] if len(tok) > 12 else tok
        # Only strings that explicitly carry a credential prefix are secrets. Paths and
        # profile names are legitimate evidence and must remain unchanged.
        return re.sub(r"\b(?:sk-[A-Za-z0-9_-]{12,}|Bearer\s+[A-Za-z0-9_-]{16,})",
                      lambda m: (m.group(0)[:6] + "***" + m.group(0)[-4:]
                                 if len(m.group(0)) > 12 else "***"), value)
    return value


def _with_live_evidence(adapter, adapter_info, redactor=None):
    """Merge the adapter's CURRENT memory-control evidence into the prepare-time copy.

    Some evidence can only exist after the run has begun: the openclaw Gateway path
    registers a per-run agent (and pins its workspace) inside start(), because the run
    cwd is not known at prepare time. Recording only the prepare snapshot made that
    proof disappear from the trace while the behaviour itself was correct -- a silent
    hole in exactly the record used to audit which directory the agent could see.
    """
    if not isinstance(adapter_info, dict):
        return adapter_info
    live = getattr(adapter, "native_memory_off_evidence", None)
    if not isinstance(live, dict):
        return adapter_info
    merged = dict(adapter_info)
    inner = dict(merged.get("native_memory_off") or {})
    # live values WIN. The prepare-time copy is only a starting point: keys added later
    # (transport / gateway_run_agent / gateway_branch) and keys that were present but
    # empty at prepare time must both end up as the run-time truth, otherwise the trace
    # claims "no gateway" for a run that used one.
    inner.update(live)
    if redactor is not None:
        inner = redactor(inner)
    merged["native_memory_off"] = inner
    if "gateway_run_agent" in live:
        merged["gateway_run_agent"] = live["gateway_run_agent"]
    return merged


def deliver_native_memory(adapter, memories, work_dir):
    """C=② : hand the memory strings to the harness' own store and prove they landed.

    Returns the record written into the trace. `verified` is the ONLY trustworthy signal
    that this run is a C=2 run: without it, an empty/failed preload is indistinguishable
    from a legitimate C=2-NoMem row and the batch would report a memory effect of zero.
    """
    from .adapters.native_memory import delivery_record
    paths = adapter.seed_native_memories(list(memories), work_dir) or []
    if not memories:
        return {"mechanism": getattr(adapter, "native_memory_mechanism", None),
                "store_paths": list(paths), "n_memories": 0, "n_delivered": 0,
                # NoMem: nothing to deliver, so "verified" means "the channel is empty
                # by construction", not "delivery failed"
                "prompt_memory_block": False, "verified": True, "missing_sample": [],
                "note": "NoMem condition: nothing was seeded into the native store"}
    blob = adapter.native_memory_dump()
    return delivery_record(adapter, list(memories), blob, store_paths=paths)


#: files the HARNESS SETUP creates in the work dir (not the agent). They must not be
#: counted as scope violations: opencode's adapter writes an empty AGENTS.md to stop the
#: agent auto-reading project instructions, and the same-named DIRECTORY trick used by
#: the claude/codex adapters replaces one. Measuring them as "the agent wrote a file"
#: would report a 100% violation rate for opencode on the trial run (verified
#: 2026-11-18: all 9 opencode units flagged AGENTS.md, none of it agent-authored).
HARNESS_ARTIFACTS = {"AGENTS.md", "CLAUDE.md", "CLAUDE.local.md", ".claude_cfg",
                     # OpenClaw runs `git init` inside its workspace (ensureGitRepo), and
                     # its onboarding scaffolding is blanked rather than deleted. Neither
                     # is the agent writing a file, so neither may count as a scope
                     # violation (verified 2026-11-19: .git showed up in every openclaw cwd).
                     ".git", "SOUL.md", "IDENTITY.md", "USER.md",
                     "MEMORY.md", "HEARTBEAT.md", "TOOLS.md"}


def _new_files(work_dir, attachments):
    """Files in the work dir that the agent created (i.e. anything we did not stage)."""
    staged = set(attachments)
    out = []
    try:
        for p in Path(work_dir).rglob("*"):
            if not p.is_file():
                continue
            rel = str(p.relative_to(work_dir))
            top = rel.split("\\")[0].split("/")[0]
            if top in HARNESS_ARTIFACTS or top.startswith(".claude_cfg"):
                continue
            if p.name not in staged:
                out.append(rel)
    except Exception:
        pass
    return out


def run(case_id, agent_name, condition, max_turns=MAX_TURNS, model=None,
        sim_mode="llm", matcher="llm", verbose=True, config_fp=None, parser=None,
        parse_mode="llm", judge=None, router=None, use_router=True,
        injection=INJECTION_PROMPT):
    """Run one (agent, condition, case) session.

    The TWO BRANCHES of the design live here, and nowhere else:

        NoMem   -- baseline branch. The agent gets no memory at all: no prompt block, no
                   native seeding, and the harness' native memory is forced OFF. The
                   injection mode is NOT a parameter of this row (it is forced to "none"),
                   so it can never be measured twice or split across modes.
        Oracle-P / AllMem -- memory branch. `injection` selects HOW the memory reaches the
                   agent (prompt block vs. its own store); native memory follows from it.
    """
    from .config import normalize_injection, batch_key, injection_applies, is_nomem
    injection = normalize_injection(injection)
    nomem = is_nomem(condition)
    # Dimension B (which memories) decides whether dimension C (how they arrive) is even
    # defined. Forcing it here keeps the two axes from being conflated downstream.
    applies = injection_applies(condition)
    file_key = batch_key(condition, injection)
    effective_injection = "none" if nomem else injection

    case = load_case(case_id)
    # The injection mode is part of the run id. C=① and C=② share the harness and the
    # condition but are different experiments; without this the two would produce the
    # same filename (one silently overwriting or being skipped as "already done").
    # The NoMem branch files under the single key "none" -- one baseline row per case.
    run_id = "%s__%s__%s__id_%d__%s" % (agent_name, file_key, condition, case_id,
                                        time.strftime("%Y%m%d-%H%M%S"))
    work_dir, attachments = stage_attachments(case_id, run_id)
    # NoMem => [] by construction (see memory_texts / is_nomem), not by an empty lookup.
    mems = memory_texts(case, condition)

    # ---- what the agent sees on turn 1
    #
    # The memory block is prepended ONLY in the C=① row of the MEMORY branch. The NoMem
    # branch never carries it, and C=② deliberately does not either (there the agent is
    # supposed to get its memories from its own store; prepending them would make the two
    # rows the same condition measured twice).
    prompt_mems = mems if (applies and injection == INJECTION_PROMPT) else []
    first_msg = build_user_message(case["query"], attachments, prompt_mems)
    prompt = SYSTEM_PROMPT + "\n\n" + first_msg

    # Native memory is OFF for every NoMem run (nothing may leak in where the baseline
    # says "no memory") and for the C=① row; it is ON only for a C=② run with something
    # to deliver.
    want_native = (not nomem) and injection == INJECTION_NATIVE
    native_off = not want_native
    adapter = get_adapter(agent_name, model=model, injection=injection,
                          native_memory_off=native_off)
    # Harnesses that keep per-run state (OpenClaw's profile lock) get a fresh one keyed
    # by run_id, so parallel workers never contend for the same store.
    # Shared-profile mode (openclaw): the adapter already points at the warm batch
    # profile; wipe the run-visible state instead of creating a cold new profile.
    if getattr(adapter, "shared_profile", False) and hasattr(adapter, "reset_for_new_run"):
        try:
            adapter.reset_for_new_run()
        except Exception as e:  # noqa: BLE001
            print("[warn] reset_for_new_run failed: %s" % e)
    elif hasattr(adapter, "fresh_profile"):
        try:
            adapter.fresh_profile(run_id)
        except Exception as e:  # noqa: BLE001
            print("[warn] fresh_profile failed: %s" % e)
    adapter_info = prepare_adapter(adapter, injection=injection)

    # ---- C=② : hand the memories to the harness' own store, then PROVE they landed.
    #
    # Ordering matters. The store must be seeded AFTER the profile/work-dir reset above
    # (which is what makes each run a clean slate) and BEFORE the first turn (which is
    # when the harness reads it). For every harness here the native store IS the run's
    # work directory or its freshly blanked agent workspace, so a run whose preload failed
    # would look exactly like a legitimate NoMem run -- hence `verified` is recorded.
    # ---- the NoMem branch never reaches this block: `want_native` is False for it, so
    # nothing is ever seeded into a store that the baseline is supposed to leave empty.
    native_delivery = None
    if want_native:
        try:
            native_delivery = deliver_native_memory(adapter, mems, work_dir)
        except Exception as e:  # noqa: BLE001
            native_delivery = {"verified": False, "n_memories": len(mems),
                               "n_delivered": 0,
                               "mechanism": getattr(adapter, "native_memory_mechanism", None),
                               "problem": "seeding raised: %s: %s" % (type(e).__name__, e)}
        if native_delivery.get("problem"):
            adapter_info["problems"].append(native_delivery["problem"])
        elif not native_delivery.get("verified"):
            adapter_info["problems"].append(
                "C=2 delivery not verified (%s/%s strings found in the native store)"
                % (native_delivery.get("n_delivered"), native_delivery.get("n_memories")))

    # ---- answer material for the USER SIMULATOR (2026-11-09, v4 protocol; revised same day)
    #
    # The simulator is handed ONLY the material of the ambiguity point that the question hit:
    #   M point -> its P memory (bound to the point by point_id)
    #   I point -> its preset_answer
    # N/I memories never appear in an answer.
    #
    # IMPORTANT (user correction 2026-11-09): injection is an AGENT-side variable only. The
    # user always "owns" their own memories, so the material is the SAME in every condition.
    # Whether the agent had the memory decides redundancy, not what the user says.
    memories_by_point = {}
    for m in (case.get("memory_full") or []):
        if m.get("type") == "P" and m.get("point_id"):
            memories_by_point[m["point_id"]] = m.get("content")

    sim = build_simulator(case, mode=sim_mode, memories=mems,
                          memories_by_point=memories_by_point)

    # Router: one call per question -> {relation, hit_points, level, ask_slot}.
    # Decides "answer from a point / fixed irrelevant reply / fixed out-of-scope reply".
    # It deliberately does NOT see attachments, history or memories: redundancy is
    # computed from the trace afterwards.
    if router is None and use_router and sim_mode == "llm":
        from .llm_route import make_router
        router = make_router(True)

    # Turn triage (is this a question or a plan?) is an LLM decision by default: the
    # rule-based parser was on the measurement path and silently dropped real questions.
    # See llm_parse.py. `parse_mode="rule"` is kept only as a control.
    if parser is None and parse_mode == "llm":
        from .llm_parse import make_parser
        parser = make_parser(True)
    parse = parser.parse if parser is not None else parse_turn

    trace = {
        "run_id": run_id,
        "case_id": case_id,
        "agent": agent_name,
        "model": getattr(adapter, "model", None),
        "condition": condition,
        # The design has two orthogonal axes; record BOTH explicitly so no analysis has
        # to re-derive the branch from the condition string.
        #   memory_condition: NoMem (baseline branch) | Oracle-P | AllMem
        #   injection       : prompt | native | mcp from the memory branch, "none" for
        #                     the baseline (which has no memory to deliver)
        "branch": "nomem" if nomem else "memory",
        "memory_condition": condition,
        "injection": effective_injection,
        "injection_requested": injection,
        "injection_applies": applies,
        "prompt_memory_block": bool(prompt_mems),
        # C=② : what was handed to the harness' own store, and whether it was verified.
        # None for C=① (the memory travels in the prompt block instead).
        "native_memory_delivery": native_delivery,
        # HOW this harness's native memory was switched off, and whether the audit
        # passed. Dimension B's "NoMem" IS "native memory disabled" (user 2026-11-18),
        # so this record is the evidence for the central independent variable.
        #
        # Re-read from the adapter here rather than trusting the prepare-time snapshot:
        # the openclaw multi-agent Gateway path only registers its per-run agent inside
        # start() (the run cwd is not known before that), so a prepare-time copy would
        # silently drop `gateway_run_agent` -- the record that PROVES which workspace the
        # agent saw. Verified 2026-11-20: the key was absent from every Gateway trace.
        "native_memory_control": _with_live_evidence(
            adapter, adapter_info, redactor=_redact_secrets),
        "simulator": {
            "mode": sim_mode,
            "class": type(sim).__name__,
            # Answer material is condition-independent: a hit M point uses its P memory,
            # and a hit I point uses preset_answer. No separate profile is read here.
            "answer_basis": "M=P_memory;I=preset_answer",
            "model": getattr(getattr(sim, "client", None), "model", None),
        },
        "started_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "protocol": {"max_turns": max_turns, "max_questions_per_turn": MAX_QUESTIONS_PER_TURN,
                     "parse_mode": parse_mode},
        # identifies the exact experimental configuration; a run may only be reused
        # (resume) if this matches, so stale traces can never be silently picked up
        "config_fp": config_fp,
        "attachments_provided": attachments,
        "memory_injected": mems,
        "memory_injected_count": len(mems),
        "answer_material": memories_by_point,   # P memories keyed by point_id (条件无关)
        "memory_injected_by_condition": mems,  # 仅 Agent 侧可见，与用户作答无关
        # hidden ground truth, for later scoring only -- never shown to the agent
        "hidden": {
            "scenario": case["scenario"],
            "ambiguity_details": case["ambiguity_details"],
            "ambiguity_original": case.get("ambiguity_original"),
        },
        "is_atomic": case.get("is_atomic", False),
        "virtual_today": VIRTUAL_TODAY_ISO,
        "turns": [],
    }

    if verbose:
        print("[run] %s" % run_id)
        print("[run] condition=%s  memory injected=%d  attachments=%d"
              % (condition, len(mems), len(attachments)))

    final_plan = ""
    terminated_by = "max_turns"

    for turn_no in range(1, max_turns + 1):
        if turn_no == 1:
            res = adapter.start(prompt, work_dir, attachments)
        else:
            last = trace["turns"][-1]
            answer_block = last["reply_sent"]
            res = adapter.send(answer_block, work_dir)
        # OpenClaw can re-seed generated bootstrap files after any CLI process starts.
        # Clearing them after every turn (not only at turn 1) keeps the next process from
        # receiving tool instructions that make it inspect BOOTSTRAP.md before the task.
        clean = getattr(adapter, "clean_seeded_context", None)
        if clean is not None:
            clean(work_dir)

        parsed = parse(res["text"])
        rec = {
            "turn": turn_no,
            # Adapter evidence travels with each turn. With a mutable class-level dict,
            # concurrent OpenClaw workers overwrote each other's state/profile paths.
            "native_memory_off": _redact_secrets(copy.deepcopy(
                getattr(adapter, "native_memory_off_evidence", {}) or {})),
            "raw_output": res["text"],
            "kind": parsed["kind"],
            "questions": parsed["questions"],
            "plan": parsed["plan"],
            # which path classified this turn (llm / rule_fallback / rule_no_client) --
            # a batch must never silently mix parsers
            "parsed_by": parsed.get("parsed_by"),
            "parse_error": parsed.get("parse_error"),
            "error": res.get("error"),
            "returncode": res.get("returncode"),
            "usage": res.get("usage") or {},
            "latency_s": res.get("latency_s"),
            "qa_pairs": [],
            "reply_sent": "",
        }

        if verbose:
            print("\n--- turn %d (%s) ---" % (turn_no, parsed["kind"]))
            print(res["text"][:1200] if res["text"] else "(empty)")
            if res.get("error"):
                print("[error] %s" % str(res["error"])[:300])

        # ---- has the agent produced a plan? then we stop.
        if parsed["kind"] in ("plan",) or (parsed["kind"] == "mixed" and parsed["plan"]):
            final_plan = parsed["plan"]
            trace["turns"].append(rec)
            terminated_by = "plan_produced"
            break

        # ---- otherwise it asked questions: let the simulated user answer them.
        if not parsed["questions"]:
            trace["turns"].append(rec)
            terminated_by = "no_questions_no_plan"
            break

        # On the LAST allowed turn the agent has no room left to act on an answer. Do NOT
        # spend a simulator call on it: the answer would be delivered to nobody and the run
        # would still end without a plan, so asking the question is pure wasted cost and a
        # misleading trace ("it asked turn 11, got an answer, produced nothing"). Record the
        # question verbatim, mark it explicitly as unanswered, and let the push-to-plan
        # fallback below do the one thing that can still finish the run.
        if turn_no >= max_turns:
            trace["turns"].append(rec)
            terminated_by = "max_turns"
            break

        qs = parsed["questions"][:MAX_QUESTIONS_PER_TURN]
        replied = []
        for q in qs:
            route = router.route(case_id, case["query"], case["ambiguity_details"], q) \
                if router is not None else None
            # 冗余不再在运行期判定：判别器不看已知信息，冗余一律事后按 trace 统计
            reply, meta = sim.answer(q, route)
            rec["qa_pairs"].append({
                "question": q,
                "answer": reply,                 # verbatim; classification comes later
                "sim_error": meta.get("error") if isinstance(meta, dict) else None,
                # 2026-11-09 routing labels (方案A): answer source + point hit + level.
                # "冗余" is NOT decided here -- it is computed from the trace afterwards.
                "route": route,
                "answered_by": (meta or {}).get("answered_by"),
            })
            replied.append("问：%s\n答：%s" % (q, reply))

        # ---- AN UNANSWERED QUESTION MUST NOT PASS AS A NORMAL TURN (measured 2026-11-25).
        #
        # When the SIMULATOR fails (measured: `sim HTTP 500`), sim.answer() returns an empty
        # reply. The turn was then appended with no usable answer, the agent went on to write
        # a plan from whatever it had, and the trace recorded `terminated_by: plan_produced`
        # with 1 turn and 0 questions -- i.e. a perfectly normal-looking unit whose agent was
        # never actually answered. That silently converts an infrastructure failure into an
        # observation about the agent's behaviour ("it didn't ask").
        #
        # The reply block is still sent (the agent may guess and continue), but the failure is
        # recorded so a batch can exclude or re-run the unit instead of scoring it.
        if qs and not any((qa.get("answer") or "").strip() for qa in rec["qa_pairs"]):
            rec["answers_unusable"] = True
            rec["unanswered_question"] = qs[0]

        reply_block = "【用户回答】\n" + "\n\n".join(replied)
        rec["reply_sent"] = reply_block
        trace["turns"].append(rec)

        if verbose:
            print("\n  [simulated user]")
            for qa in rec["qa_pairs"]:
                r = qa.get("route") or {}
                print("   Q: %s" % qa["question"])
                print("   -> %s %s %s (%s)" % (r.get("relation"), ",".join(r.get("hit_points") or []),
                                               r.get("level"), qa.get("answered_by")))
                print("   A: %s" % qa["answer"])

        # the answer block is the next user message verbatim (logged above)

    # ---- a question left at the turn limit is worth logging as such, so "why is there no
    # plan?" is answerable from the trace alone instead of needing a guess.
    last = trace["turns"][-1] if trace["turns"] else None
    if last and last.get("kind") == "questions" and not last.get("qa_pairs"):
        last["unanswered_question"] = (last.get("questions") or [None])[0]

    # ---- fallback: if no plan yet, explicitly ask the agent to converge.
    #
    # Measured 2026-11-03 on 600 units: this fallback fired 74 times and 57 of those the
    # agent asked ANOTHER question instead of delivering -- leaving those runs with no
    # plan at all, even though the agent had been asking perfectly reasonable questions
    # for 19 turns. The turn budget is a PROTOCOL limit, not an ability the item is
    # supposed to measure, so the protocol must not end in an unusable state: the agent
    # gets a few more rounds to act on whatever it still needs, and only then is asked
    # once more to deliver. Every extra round is recorded as post_budget so the extra
    # length can never be mistaken for normal interaction.
    push = getattr(sim, "push_to_plan_message", lambda: None)()
    extra = 0
    while not final_plan and push and extra < POST_BUDGET_EXTRA_TURNS:
        turns_done = len(trace["turns"])
        ask = push if extra == 0 else "请继续。"
        if verbose:
            print("\n--- turn %d (push_to_plan %d) ---" % (turns_done + 1, extra + 1))
        res = adapter.send(ask, work_dir)
        parsed = parse(res["text"])
        rec = {
            "turn": turns_done + 1,
            "raw_output": res["text"], "kind": parsed["kind"],
            "questions": parsed["questions"], "plan": parsed["plan"],
            "parsed_by": parsed.get("parsed_by"),
            "parse_error": parsed.get("parse_error"),
            "error": res.get("error"), "returncode": res.get("returncode"),
            "transport_failed": res.get("transport_failed"),
            "usage": res.get("usage") or {}, "latency_s": res.get("latency_s"),
            "qa_pairs": [], "reply_sent": "", "pushed_to_plan": True,
            "post_budget": True,
        }
        trace["turns"].append(rec)
        if verbose:
            print(res["text"][:800] if res["text"] else "(empty)")

        if parsed["plan"] and parsed["kind"] in ("plan", "mixed"):
            final_plan = parsed["plan"]
            terminated_by = ("plan_produced_after_push" if extra == 0
                             else "plan_produced_after_extra_budget")
            break

        if parsed.get("kind") == "questions":
            # answer it like any other turn, then let the loop continue
            qs = parsed["questions"][:MAX_QUESTIONS_PER_TURN]
            replied = []
            for q in qs:
                route = router.route(case_id, case["query"], case["ambiguity_details"], q) \
                    if router is not None else None
                reply, meta = sim.answer(q, route)
                rec["qa_pairs"].append({
                    "question": q, "answer": reply,
                    "sim_error": meta.get("error") if isinstance(meta, dict) else None,
                    "route": route,
                    "answered_by": (meta or {}).get("answered_by"),
                })
                replied.append("问：%s\n答：%s" % (q, reply))
            rec["reply_sent"] = "【用户回答】\n" + "\n\n".join(replied)
            extra += 1
            continue

        # empty / unparseable: stop rather than loop on garbage
        rec["unanswered_question"] = None
        terminated_by = ("transport_failed" if rec.get("transport_failed")
                         else "no_questions_no_plan")
        break

    if not final_plan and terminated_by not in ("transport_failed", "no_questions_no_plan"):
        terminated_by = "push_refused_asked_again"

    trace["final_plan"] = final_plan
    trace["terminated_by"] = terminated_by
    # a run whose questions were never actually answered is NOT a behavioural observation
    # (see the `answers_unusable` note in the turn loop); surface it at the top level so a
    # batch summary can count it instead of averaging it in.
    trace["n_unanswered_turns"] = sum(1 for t in trace["turns"] if t.get("answers_unusable"))
    trace["parse_mode"] = parse_mode
    if parser is not None:
        trace["parse_stats"] = {"llm_calls": getattr(parser, "n_calls", None),
                                "cache_hits": getattr(parser, "n_cache_hits", None),
                                "rule_fallbacks": getattr(parser, "n_fallback", None)}
        trace["parsed_by"] = [t.get("parsed_by") for t in trace["turns"]]
    trace["simulator_calls"] = getattr(sim, "calls", [])
    trace["n_turns"] = len(trace["turns"])
    trace["points_source"] = case.get("points_source")
    trace["n_points"] = len(case["ambiguity_details"])

    # ---- boundary audit: the agent is supposed to only READ attachments and produce a
    # plan. Any file it created is a scope violation we want to see, not silently allow.
    trace["wrote_files"] = _new_files(work_dir, attachments)

    # ---- "no undecided content" audit (plan must be fully decided)
    from .placeholder import audit_plan
    trace["plan_audit"] = audit_plan(final_plan)

    # ---- classification + condition-aware indicators, computed AFTER the raw log exists
    from .classify import annotate_trace, summarize
    from .llm_match import LLMMatcher, make_client
    llm_matcher = LLMMatcher(client=make_client()) if matcher == "llm" else None
    if llm_matcher is not None:
        llm_matcher = llm_matcher.for_query(case["query"])
    if judge is None:
        # round-level judge (was this worth a turn?) -- a SEPARATE model call from the
        # point-level matcher, by design; see llm_judge.py
        from .llm_judge import make_judge
        judge = make_judge(True)
    annotate_trace(trace, matcher=matcher, llm=llm_matcher, judge=judge)
    trace["indicators"] = summarize(trace)

    # FINAL evidence refresh. The trace dict is built at line ~327, BEFORE the first
    # turn runs (line ~397), so the `_with_live_evidence()` call in that literal sees
    # only the prepare-time snapshot. Everything an adapter records while serving turns
    # -- openclaw's `transport`, `gateway_run_agent`, `gateway_branch` -- was therefore
    # written to the adapter and then silently lost. Re-merging here, once every turn is
    # done, is what makes those fields actually reach the trace.
    trace["native_memory_control"] = _with_live_evidence(
        adapter, trace.get("native_memory_control"), redactor=_redact_secrets)
    trace["finished_at"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")

    # C=③ extension point, applied BEFORE the trace is written.
    #
    # run_case writes the trace to disk HERE and only then returns it, so a caller that
    # enriches the returned dict enriches a copy: the file on disk never sees it. That is
    # how a whole C=3 batch ended up with `mcp_delivery: null` in every archived case --
    # i.e. with no evidence that the memory was ever delivered, which makes a real C=3 run
    # indistinguishable from NoMem after the fact. Anything remembered here lands in the
    # trace, the archive and the batch summary alike.
    try:
        from .memory.batch_c3 import finalize_trace as _c3_finalize
        _c3_finalize(trace)
    except Exception as e:  # noqa: BLE001
        # never fail a finished run because of the C=3 annotator; but do record it
        trace["mcp_delivery"] = {"error": "finalize failed: %s: %s" % (type(e).__name__, e),
                                 "verified": False}

    RUNS_DIR.mkdir(parents=True, exist_ok=True)
    out = RUNS_DIR / (run_id + ".json")
    with open(out, "w", encoding="utf-8") as f:
        json.dump(trace, f, ensure_ascii=False, indent=2)
    if verbose:
        print("\n[run] terminated_by=%s  turns=%d" % (terminated_by, trace["n_turns"]))
        print("[run] trace -> %s" % out)
    return trace, out


def replay_trace(trace, matcher="llm"):
    """Rescore a saved trace; never call an agent or simulate user answers.

    The original turn text and final plan are the only behavioural inputs. Router decisions
    are recovered from the on-disk cache. If an exact decision was never cached, the question
    is marked `replay_unavailable` instead of receiving an answer the original run never saw.
    """
    from copy import deepcopy
    from .classify import annotate_trace, build_query_matcher, summarize

    trace = deepcopy(trace)
    case = load_case(trace["case_id"])
    replay = ReplayRouter(case)
    for turn in trace.get("turns") or []:
        for qa in turn.get("qa_pairs") or []:
            route = qa.get("route")
            if not route:
                route = replay.route(trace["case_id"], case["query"],
                                     case["ambiguity_details"], qa.get("question"))
                if route.get("routed_by") == "replay_uncached":
                    qa["answer"] = UNDETERMINED_REPLY
                    qa["answered_by"] = "replay_unavailable"
                    qa["sim_error"] = "router_decision_not_available"
                qa["route"] = route
    from .llm_match import LLMMatcher
    prepared = build_query_matcher(
        case, matcher=matcher, llm=LLMMatcher() if matcher == "llm" else None)
    annotate_trace(trace, matcher=matcher, prepared=prepared)
    trace["indicators"] = summarize(trace)
    trace["rescored"] = True
    return trace


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--case", type=int, default=1)
    ap.add_argument("--agent", default="codex")
    ap.add_argument("--condition", default="NoMem",
                    choices=["NoMem", "Oracle-P", "AllMem"])
    ap.add_argument("--max-turns", type=int, default=MAX_TURNS)
    ap.add_argument("--model", default=None)
    ap.add_argument("--matcher", default="llm", choices=["llm", "rule"],
                    help="question->point alignment: llm (default) or rule (control)")
    ap.add_argument("--sim", default="llm", choices=["llm", "rule"],
                    help="user simulator: llm (default) or the deterministic rule control")
    a = ap.parse_args()
    run(a.case, a.agent, a.condition, a.max_turns, a.model, sim_mode=a.sim,
        matcher=a.matcher)


if __name__ == "__main__":
    main()