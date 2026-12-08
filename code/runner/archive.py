# -*- coding: utf-8 -*-
"""Archive a finished batch into experiments/runstore/<run_id>/.

WHY (2026-11-06, user request): every experiment must land in the run store, not stay as a
flat pile of files under experiments/runs/ or a one-off summary under experiments/batches/.
`par_batch.py` now calls this automatically at the end of every run, so "跑完就入库" is the
default rather than something an operator remembers to do.

Layout written (same shape as the existing bundles, loaded by runner.runstore.load_run /
list_runs, and by the review server):

    runstore/<run_id>/
        manifest.json          what the run is: settings, fingerprints, provenance
        cases/case_NNN.json    one file per case: {"NoMem": trace, "Oracle-P": .., "AllMem": ..}
        indicators.json        flat list of the per-run indicator dicts
        summary.json           the compact one-row-per-unit table par_batch printed
        config.json            the exact protocol + prompts the run used (reproducibility)

The prompts are copied VERBATIM into config.json on purpose: a bundle that only records a
sha1 fingerprint cannot be interpreted six months later, and this project has already been
bitten once by silently reusing traces from a different prompt.
"""
import json
import os
import time

from .config import (SYSTEM_PROMPT, MAX_TURNS, POST_BUDGET_EXTRA_TURNS,
                     MAX_QUESTIONS_PER_TURN, VIRTUAL_TODAY_CN)
from .runstore import STORE, run_dir


def _read(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def _write(path, obj):
    # unique temp per PROCESS and per THREAD: --jobs N runs several threads in one
    # process, so a pid-only suffix still races on os.replace
    # (verified 2026-11-20: [WinError 5] on 3 units of the opencode batch).
    import threading
    tmp = "%s.%d-%d.tmp" % (path, os.getpid(), threading.get_ident())
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


def archive(run_id, trace_paths, *, tag="", agent="codex", cases=(), conditions=(),
            config_fp=None, elapsed_min=None, batch_summary=None, extra=None,
            injection="prompt"):
    """Bundle finished traces into the run store and return the bundle directory.

    trace_paths : absolute paths of the trace JSON files belonging to THIS run
                  (par_batch tracks them, so an archive can never pick up a stale trace
                  from an older run the way a mtime glob would)

    injection   : dimension C. Recorded in the manifest so a bundle can be told apart
                  from the same harness x condition under a different injection mode.
    """
    paths = [p for p in trace_paths if p and os.path.isfile(p)]
    if not paths:
        raise SystemExit("archive: no trace files to bundle for %s" % run_id)

    per_case, rows, source = {}, [], []
    stats = {"judge_calls": 0, "judge_cache_hits": 0, "parse_calls": 0, "parse_fallbacks": 0,
             "matcher_calls": 0, "matcher_cache_hits": 0, "sim_calls": 0, "sim_errors": 0}
    for p in sorted(paths):
        t = _read(p)
        cid, cond = int(t["case_id"]), t["condition"]
        per_case.setdefault(cid, {})[cond] = t
        ind = t.get("indicators") or {}
        rows.append(ind)
        source.append(os.path.basename(p))
        js = t.get("judge_stats") or {}
        stats["judge_calls"] += js.get("llm_calls") or 0
        stats["judge_cache_hits"] += js.get("cache_hits") or 0
        ps = t.get("parse_stats") or {}
        stats["parse_calls"] += ps.get("llm_calls") or 0
        stats["parse_fallbacks"] += ps.get("rule_fallbacks") or 0
        ms = t.get("matcher_stats") or {}
        stats["matcher_calls"] += ms.get("llm_calls") or 0
        stats["matcher_cache_hits"] += ms.get("cache_hits") or 0
        stats["sim_calls"] += len(t.get("simulator_calls") or [])
        stats["sim_errors"] += sum(1 for c in (t.get("simulator_calls") or [])
                                   if c.get("error"))

    rows.sort(key=lambda r: (r.get("case_id") or 0, r.get("condition") or ""))
    d = run_dir(run_id)
    os.makedirs(os.path.join(d, "cases"), exist_ok=True)
    for cid, by_cond in per_case.items():
        _write(os.path.join(d, "cases", "case_%03d.json" % cid), by_cond)
    _write(os.path.join(d, "indicators.json"), rows)

    n_plan = sum(1 for r in rows if r.get("plan_produced"))
    n_q = sum(r.get("n_questions") or 0 for r in rows)

    manifest = {
        "run_id": run_id,
        "kind": "run",
        "tag": tag,
        "description": extra.get("description") if extra else None,
        "agent": agent,
        "injection": injection,
        "cases": sorted(per_case),
        "conditions": sorted({c for b in per_case.values() for c in b}),
        "n_units": len(rows),
        "n_plan_produced": n_plan,
        "n_questions": n_q,
        "avg_questions_per_run": round(n_q / float(len(rows)), 2) if rows else None,
        "config_fp": config_fp,
        "protocol": {
            "max_turns": MAX_TURNS,
            "post_budget_extra_turns": POST_BUDGET_EXTRA_TURNS,
            "max_questions_per_turn": MAX_QUESTIONS_PER_TURN,
            "virtual_today": VIRTUAL_TODAY_CN,
            "parse_mode": "llm",
            "matcher": "llm",
            "judge": "llm (round-level)",
        },
        # scale of the bundled run: absolut paths here so a trace file can be located
        # even if it is (re)moved out of experiments/runs/
        "run_dir_abs": os.path.dirname(os.path.abspath(paths[0])),
        "source_traces": source,
        "elapsed_min": elapsed_min,
        "llm_stats": stats,
        "saved_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
    }
    if extra:
        for k, v in extra.items():
            manifest.setdefault(k, v)

    _write(os.path.join(d, "config.json"), {
        "system_prompt": SYSTEM_PROMPT,
        "simulator_prompt": _sim_prompt_snapshot(),
        "judge_prompt": _judge_prompt_snapshot(),
        "matcher_prompt": _match_prompt_snapshot(),
    })
    if batch_summary is not None:
        _write(os.path.join(d, "summary.json"), batch_summary)
    _write(os.path.join(d, "manifest.json"), manifest)
    return d


def _prompt_of(module_leaf, names):
    """First existing attribute, so a prompt rename cannot silently break archiving.

    (It did once: v4 renamed user_sim.SIM_SYSTEM_V2 -> SIM_SYSTEM_V4, and archiving raised
    AFTER a 15-unit run had already finished -- the traces survived, but the operator got
    a traceback instead of a bundle.)
    """
    import importlib
    mod = importlib.import_module("." + module_leaf, __package__)
    for n in names:
        v = getattr(mod, n, None)
        if v:
            return v
    return "（未找到提示词常量：%s 中的 %s）" % (module_leaf, "/".join(names))


def _sim_prompt_snapshot():
    # BOTH simulator prompts: v4 uses V4, and the outage path uses the fallback one
    return {"sim_system_v4": _prompt_of("user_sim", ["SIM_SYSTEM_V4", "SIM_SYSTEM_V2"]),
            "sim_system_fallback": _prompt_of("user_sim", ["SIM_SYSTEM_FALLBACK"]),
            "router": _prompt_of("llm_route", ["ROUTER_PROMPT"])}


def _judge_prompt_snapshot():
    return _prompt_of("llm_judge", ["JUDGE_PROMPT"])


def _match_prompt_snapshot():
    return _prompt_of("llm_match", ["MATCH_PROMPT"])