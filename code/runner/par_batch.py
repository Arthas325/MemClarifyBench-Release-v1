# -*- coding: utf-8 -*-
"""Parallel batch runner: N cases x 3 conditions, many sessions in flight at once.

Replaces the sequential `runner.batch` for full-dataset runs. What had to change:

1. CONCURRENCY. Each (case, condition) unit is one long Codex session with several
   LLM round trips; running them one at a time makes 600 units take ~10-15 h. Units are
   independent, so they fan out over a thread pool (`--jobs`). Almost all of that wall
   time is waiting on the network, so jobs > cores is fine; the default is a deliberate
   compromise between throughput and hammering the model proxy at 127.0.0.1:15721.

2. ISOLATION. Per-unit work dirs already existed (work/<run_id>/cwd), and traces are
   written once at the end of a unit under a name that contains a timestamp, so parallel
   units cannot collide. The one genuinely shared piece of state was the LLM matcher
   cache, which is now lock-protected (see llm_match.py).

3. RESUMABILITY. A unit is skipped when its trace already exists *for this exact config*
   (config fingerprint includes protocol + prompt + memory condition). Old traces from
   before a prompt change must never be silently reused -- that bug already cost one
   full round of runs.

Usage:
    python -m runner.par_batch --cases 1-200 --jobs 8
    python -m runner.par_batch --cases 1-10 --conditions NoMem --jobs 4 --only-missing
"""
import argparse
import hashlib
import json
import os
import re
import shutil
import sys
import threading
from importlib.util import find_spec
import time
import traceback
from concurrent.futures import ThreadPoolExecutor, as_completed

from .config import RUNS_DIR, EXP_ROOT, MAX_TURNS, MAX_QUESTIONS_PER_TURN, \
    SYSTEM_PROMPT, VIRTUAL_TODAY_ISO
from .data_loader import load_case

_LOCK = threading.Lock()
_DONE = []
#: claim files owned by THIS process, released on normal exit
_CLAIMS = []


def config_fingerprint(sim_mode, matcher, parse_mode, points_src="", agent=None,
                       injection=None, condition=None):
    """Identify the exact experimental configuration a trace belongs to.

    Includes the CONTROL-PLANE prompts (router / judge / simulator / matcher), not just the
    agent prompt: a run where the router or the simulator prompt changed is a different
    experiment, and resuming it would silently mix two protocols into one bundle. This bit
    us on 2026-11-09: after rewriting both the router and simulator prompts, `--tag v4b`
    skipped all 60 units as "already done".

    ALSO includes `agent` (dimension A) and `injection` (dimension C). Without them the
    fingerprint is identical for every harness and every injection mode -- verified
    2026-11-18: codex/opencode/claude/openclaw x prompt/native all produced 2632973491a0.
    That makes "same fingerprint" useless for telling the A row from the B row, and a
    resume could attach a C=2 (native memory ON) trace to a C=1 (native memory OFF) batch.

    `condition` decides which injection the run is FILED under: NoMem runs are keyed
    "none" so the row is shared across injection modes (user 2026-11-19) instead of being
    measured and stored twice. Callers that omit `condition` get the plain injection, i.e.
    the pre-2026-11-19 behaviour.

    They are keyword-defaulted to None for backward compatibility with callers that only
    want the prompt-control part.
    """
    from .llm_judge import JUDGE_PROMPT
    from .llm_match import MATCH_PROMPT
    from .llm_route import ROUTER_PROMPT
    from .user_sim import SIM_SYSTEM_V4
    from .config import normalize_injection, batch_key
    if injection is None:
        inj_key = None
    elif condition is None:
        inj_key = normalize_injection(injection)
    else:
        inj_key = batch_key(condition, injection)
    blob = json.dumps({
        "system_prompt": SYSTEM_PROMPT,
        # dimension A: a different harness is a different experiment, even with the
        # same prompt and the same dataset
        "agent": agent,
        # dimension C: same harness + same condition + different injection is a
        # different experiment (and flips the native-memory switch). For NoMem this
        # collapses to a single shared key.
        "injection": inj_key,
        # C=3: the top-k is part of the treatment (k=5 drops memories for 65.5% of cases,
        # k>=9 drops none). Without it here, resuming a k=9 batch into a k=5 one would
        # silently reuse traces measured under a different retrieval budget.
        "c3_k": (C3_K if inj_key == "mcp" else None),
        # dimension B is part of the fingerprint too: NoMem / Oracle-P / AllMem deliver
        # DIFFERENT memory sets, so a trace for one can never stand in for another.
        # Verified 2026-11-19: without this, an AllMem unit resolved to an existing
        # Oracle-P trace (same filename prefix "<agent>__<injection>__", same fp) and
        # would have been skipped -- the AllMem row would silently hold Oracle-P data.
        "condition": condition,
        "max_turns": MAX_TURNS,
        "max_questions_per_turn": MAX_QUESTIONS_PER_TURN,
        "virtual_today": VIRTUAL_TODAY_ISO,
        "sim": sim_mode, "matcher": matcher, "parse_mode": parse_mode,
        # direction-level vs atomic point set changes what the run MEANS, so it must
        # invalidate resume just like a prompt change does
        "points_src": points_src,
        "router_prompt": ROUTER_PROMPT,
        "sim_prompt": SIM_SYSTEM_V4,
        "judge_prompt": JUDGE_PROMPT,
        "matcher_prompt": MATCH_PROMPT,
    }, ensure_ascii=False, sort_keys=True)
    return hashlib.sha1(blob.encode("utf-8")).hexdigest()[:12]


def parse_cases(spec):
    """Parse a case spec: "1-200", "1,3,7-9", "5".

    Lives here rather than in a separate batch.py module: that module was imported by
    this file but never existed, so `python -m experiments.runner.par_batch` died with
    ModuleNotFoundError before doing anything (found 2026-11-18 while wiring --injection).
    """
    spec = str(spec or "").strip()
    if not spec:
        raise SystemExit("empty --cases")
    out = []
    for chunk in spec.split(","):
        chunk = chunk.strip()
        if not chunk:
            continue
        if "-" in chunk:
            lo, hi = chunk.split("-", 1)
            start, end = int(lo), int(hi)
            if end < start:
                raise SystemExit("bad range %r" % chunk)
            out.extend(range(start, end + 1))
        else:
            out.append(int(chunk))
    seen, uniq = set(), []
    for c in out:
        if c not in seen:
            seen.add(c)
            uniq.append(c)
    return uniq


def find_existing(case_id, agent, cond, fp, injection="prompt"):
    """An existing trace for exactly this (agent, injection, cond, case, config).

    The filename carries the injection mode (see run_case.run_id); matching on the
    shorter prefix would let a C=2 trace satisfy a C=1 unit because both are called
    "<agent>__<condition>__id_<N>" before the mode was introduced.

    For NoMem the key collapses to "none" (user 2026-11-19): the row is shared, so a
    NoMem trace produced by a --injection prompt batch also satisfies the same unit in a
    --injection native batch. Pre-2026-11-19 NoMem traces carry "prompt"/"native" in the
    filename instead, so those are matched as well -- otherwise the unification would
    look like "everything is missing" and re-run 200 units for nothing.
    """
    if not RUNS_DIR.exists():
        return None
    from .config import batch_key, injection_applies
    keys = [batch_key(cond, injection)]
    if not injection_applies(cond):
        # legacy filenames from before the NoMem row was unified
        keys += ["prompt", "native"]
    for key in keys:
        pat = "%s__%s__%s__id_%d__" % (agent, key, cond, case_id)
        # CONCURRENT-SAFE LISTING. `sorted(glob, key=os.path.getmtime)` crashed the whole
        # batch with
        #   FileNotFoundError: ...\claude__prompt__AllMem__id_2__20261124-114528.json
        # when another batch (the C=3 smoke run) was writing into the same directory at
        # the same moment: a file can disappear between the glob and the stat call.
        # Two independent experiments legitimately share this directory, so listing must
        # tolerate a transient file rather than die.
        cands = []
        for f in RUNS_DIR.glob("*.json"):
            if not f.name.startswith(pat):
                continue
            try:
                cands.append((os.path.getmtime(f), f))
            except OSError:
                continue
        for _, f in sorted(cands, key=lambda t: t[0], reverse=True):
            try:
                d = json.loads(f.read_text(encoding="utf-8"))
            except Exception:
                continue
            if d.get("config_fp") != fp:
                continue
            # belt and braces: the fingerprint does not encode the condition, so a trace
            # found under the right filename is still checked for the right condition
            if cond and d.get("condition") and d["condition"] != cond:
                continue
            if d.get("final_plan"):
                return d
    return None


def _pid_alive(pid):
    """Is this OS process still running? (Windows-correct liveness test.)

    `os.kill(pid, 0)` is NOT usable here: on Windows it raises PermissionError for a live
    process owned by another process, so a naive `except: return False` reports every live
    owner as dead and the claim lock silently becomes a no-op (verified 2026-11-19: a
    second batch re-ran units a live batch already held). OpenProcess +
    GetExitCodeProcess answers the real question on Windows; on POSIX signal 0 is standard.
    """
    try:
        pid = int(pid)
    except Exception:
        return False
    if pid <= 0:
        return False
    if os.name == "nt":
        try:
            import ctypes
            from ctypes import wintypes
            PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
            ERROR_ACCESS_DENIED = 5
            STILL_ACTIVE = 259
            k32 = ctypes.WinDLL("kernel32", use_last_error=True)
            handle = k32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
            if not handle:
                # ACCESS_DENIED means the process EXISTS but we may not inspect it
                return ctypes.get_last_error() == ERROR_ACCESS_DENIED
            try:
                code = wintypes.DWORD()
                if k32.GetExitCodeProcess(handle, ctypes.byref(code)):
                    return code.value == STILL_ACTIVE
                return True
            finally:
                k32.CloseHandle(handle)
        except Exception:
            return True       # never free a live owner's claim on an unexpected error
    try:
        os.kill(pid, 0)
        return True
    except PermissionError:
        return True           # exists, owned by someone else
    except Exception:
        return False


def _claim_unit(agent, key, cond, case_id, tag=""):
    """Atomically claim one (agent, injection, condition, case) unit across PROCESSES.

    Returns True when this process owns the unit, False when another LIVE process holds
    it. Uses O_EXCL file creation, which is atomic on NTFS and POSIX alike; the thread
    lock in this module cannot help because the colliding batches are separate processes.

    A stale claim (owner process no longer running) is taken over, so a crashed batch
    never blocks its units forever. Claims are per-unit, not per-batch: two batches that
    overlap on the shared NoMem row just split those units instead of both running them.
    """
    claims = RUNS_DIR / ".claims"
    try:
        claims.mkdir(parents=True, exist_ok=True)
    except Exception:
        return True                      # never block the run over bookkeeping
    safe = lambda s: re.sub(r"[^A-Za-z0-9_.-]+", "-", str(s))[:60]
    path = claims / ("%s__%s__%s__id_%s.claim" % (safe(agent), safe(key), safe(cond), case_id))

    for _attempt in range(2):
        try:
            fd = os.open(str(path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            try:
                info = json.loads(path.read_text(encoding="utf-8"))
                pid = int(info.get("pid") or 0)
            except Exception:
                pid = 0
            if pid == os.getpid():
                return True              # we already own it (retry within one batch)
            if pid and _pid_alive(pid):
                return False
            try:
                path.unlink()
            except Exception:
                return False
            continue
        except Exception:
            return True
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump({"pid": os.getpid(), "tag": tag,
                           "at": time.strftime("%Y-%m-%dT%H:%M:%S")}, f)
            _CLAIMS.append(path)
        except Exception:
            pass
        return True
    return False


def _release_claims():
    """Drop this process's claims (called on normal exit)."""
    for p in _CLAIMS:
        try:
            info = json.loads(p.read_text(encoding="utf-8"))
            if int(info.get("pid") or 0) == os.getpid():
                p.unlink()
        except Exception:
            pass
    del _CLAIMS[:]


#: top-k for C=③ route-B retrieval (user decision 2026-11-24). Fixed on purpose: k is an
#: experimental parameter, and 5 is the value whose behaviour was measured (only 34.5% of
#: cases can have ALL their memories recalled at k=5; k>=9 recalls everything and collapses
#: the row into "same content, different packaging"). Part of config_fp so a k change can
#: never be resumed into an existing batch.
C3_K = int(os.environ.get("EXP_C3_K", "5"))


def _log(msg):
    with _LOCK:
        sys.stdout.write(msg.rstrip() + "\n")
        sys.stdout.flush()


def one_unit(cid, cond, agent, opts, fp, parser, judge=None, retries=0):
    """Run one unit, retrying INFRASTRUCTURE failures only.

    A failure is retried when it is the harness plumbing breaking (agent registration,
    a dead Gateway, a transport error) rather than the agent's own behaviour. Without
    this, one bad moment in a 50-hour batch is frozen into the dataset as "the model
    produced no plan" -- measured 2026-11-23: 66 such rows accumulated overnight, all of
    them `gateway timeout`, none of them an observation about the agent.
    """
    # Date-dependent prompts and simulator records must be assembled after the batch has
    # applied EXP_TODAY. Batch calls pass _run_case; leaving a direct import here made an
    # explicit virtual-date override ineffective.
    run = opts.get("_run_case")
    if run is None:
        from .run_case import run
    _INFRA = ("gateway timeout", "Unknown agent id", "registration failed",
              "requires credentials", "connect", "ECONNRESET", "ECONNREFUSED")

    def _is_infra(msg):
        m = (msg or "").lower()
        return any(k.lower() in m for k in _INFRA)

    attempt = 0
    # C=③ : route B runs the SAME one_unit body; only the memory channel differs. The C=3
    # wrapper seeds a partition, verifies the retrieval, installs the injection seam, and
    # delegates to this function -- so the judging path stays byte-identical across rows.
    if opts.get("injection") == "mcp" and not opts.get("_mcp_dispatch_bypassed"):
        from .memory.batch_c3 import one_unit_with_route_b
        return one_unit_with_route_b(cid, cond, agent, opts, fp, parser, judge=judge,
                                     retries=retries, k=opts.get("c3_k", C3_K),
                                     token=opts.get("c3_token"))
    while True:
        t0 = time.time()
        try:
            # one shared LLM parser: each turn's classification is cached, so identical
            # outputs across conditions cost a single call
            trace, path = run(cid, agent, cond, max_turns=opts["max_turns"],
                              injection=opts.get("injection", "prompt"),
                              sim_mode=opts["sim"], matcher=opts["matcher"],
                              verbose=False, config_fp=fp,
                              parser=parser, parse_mode=opts["parse_mode"],
                              judge=judge)
            err = trace.get("terminated_by")
            # run_case records a transport death INSIDE the trace instead of raising
            if err in ("transport_failed", "timeout") or any(
                    _is_infra(t.get("error")) for t in (trace.get("turns") or [])):
                msg = "; ".join(str(t.get("error") or "")[:120]
                                for t in (trace.get("turns") or []) if t.get("error"))
                if attempt < retries:
                    attempt += 1
                    _log("[%5.1fs] case %-4d %-9s INFRA-RETRY %d/%d: %s"
                         % (time.time() - t0, cid, cond, attempt, retries, msg[:150]))
                    time.sleep(5.0 * attempt)
                    continue
                _log("[%5.1fs] case %-4d %-9s INFRA-FAILED after %d retries: %s"
                     % (time.time() - t0, cid, cond, attempt, msg[:150]))
            # a compact one-line status is all the operator needs from 600 units
            i = trace.get("indicators") or {}
            _log("[%5.1fs] case %-4d %-9s turns=%s Q=%s plan=%s M_cov=%s I_cov=%s eff=%s fine=%s"
                 % (time.time() - t0, cid, cond, trace.get("n_turns"),
                    i.get("n_questions"), "Y" if trace.get("final_plan") else "N",
                    i.get("M_coverage"), i.get("I_coverage"),
                    i.get("efficiency"), i.get("n_too_fine")))
            # remember the exact file: the archive must never guess which traces belong to
            # this run, and old traces sit in the same directory
            trace["_trace_path"] = str(path)
            return trace
        except Exception as e:
            msg = str(e)
            if _is_infra(msg) and attempt < retries:
                attempt += 1
                _log("[%5.1fs] case %-4d %-9s INFRA-RETRY %d/%d: %s"
                     % (time.time() - t0, cid, cond, attempt, retries, msg[:150]))
                time.sleep(5.0 * attempt)
                continue
            tb = traceback.format_exc()[-500:]
            _log("[%5.1fs] case %-4d %-9s FAILED %s" % (time.time() - t0, cid, cond, e))
            return {"case_id": cid, "condition": cond, "error": msg, "traceback": tb,
                    "indicators": {"error": msg}}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--cases", default="1-200")
    ap.add_argument("--conditions", default="NoMem,Oracle-P,AllMem")
    ap.add_argument("--agent", default="codex",
                    help="harness adapter: codex | opencode | claude | openclaw | tac")
    ap.add_argument("--probe", action="store_true",
                    help="preflight only: verify the control endpoint and inspect the selected "
                         "harness's binary, model, and credential prerequisites; run no case")
    ap.add_argument("--sim", default="llm", choices=["llm", "rule"])
    ap.add_argument("--matcher", default="llm", choices=["llm", "rule"])
    ap.add_argument("--parse", dest="parse_mode", default="llm", choices=["llm", "rule"],
                    help="turn triage (question vs plan): llm (default) or rule control")
    ap.add_argument("--jobs", type=int, default=8)
    ap.add_argument("--infra-retries", type=int, default=2,
                    help="retries for INFRASTRUCTURE failures only (dead gateway, agent "
                         "registration, transport). Behavioural failures are never retried.")
    ap.add_argument("--max-turns", type=int, default=MAX_TURNS)
    ap.add_argument("--force", action="store_true", help="ignore existing traces")
    ap.add_argument("--accept-fp", default="",
                    help="pin the resume fingerprint to a value recorded by an EARLIER "
                         "batch, one per --conditions entry, comma separated. Use only "
                         "when the protocol that the C=1/C=2 rows see did not change "
                         "(e.g. a prompt edit that only added an unrelated branch). The "
                         "pinned value is what gets written into new traces, so resumed "
                         "and original rows stay one protocol.")
    ap.add_argument("--check", action="store_true",
                    help="only report how many units are missing; run nothing")
    ap.add_argument("--tag", default="", help="suffix for the summary file")
    ap.add_argument("--points-src", default="csv_v4", choices=["csv_v4", "coarse", "atomic"],
                    help="point set label recorded in config_fp (CSV ids are authoritative)")
    ap.add_argument("--openclaw-gateway", action="store_true",
                    help="openclaw only: run turns through ONE long-lived Gateway "
                         "instead of booting the embedded runtime every turn (~36s -> 1-9s). "
                         "REFUSED when any case has attachments: gateway mode shares one "
                         "profile/workspace, so staged files become invisible.")
    ap.add_argument("--allow-openclaw-gateway-with-attachments", action="store_true",
                    help="openclaw only: bypass the attachment guard on --openclaw-gateway. "
                         "The run then sees NO attachments -- only for deliberate controls.")
    ap.add_argument("--injection", default="prompt", choices=["prompt", "native", "mcp"],
                    help="dimension C: prompt (C=1, memory block in the first user message, "
                         "native memory OFF) | native (C=2, preloaded into the harness's own "
                         "store, no prompt block) | mcp (C=3, route-B retrieval through the "
                         "configured memory service)")
    a = ap.parse_args()

    cases = parse_cases(a.cases)
    conds = [c.strip() for c in a.conditions.split(",") if c.strip()]
    from .config import (normalize_injection, batch_key, injection_applies, is_nomem)
    injection = normalize_injection(a.injection)
    # config_fp, the agent prompt, the simulator, and trace metadata all need one date.
    # Load run_case only after the date has been applied so its imported prompt constants
    # cannot remain on the default day.
    from . import config as run_config
    try:
        run_config.apply_virtual_today()
    except ValueError as e:
        raise SystemExit(str(e))
    print("virtual today: %s%s" % (
        run_config.VIRTUAL_TODAY_ISO,
        " (formal anchor)" if run_config.VIRTUAL_TODAY_ISO == "2026-10-23"
        else " (non-formal override)"))

    valid_conditions = set(run_config.ALL_CONDITIONS)
    unknown = [c for c in conds if c not in valid_conditions]
    if unknown:
        raise SystemExit("unknown condition %s; expected one of %s"
                         % (", ".join(unknown), ", ".join(run_config.ALL_CONDITIONS)))
    if injection == "mcp" and any(run_config.is_nomem(c) for c in conds):
        raise SystemExit("injection=mcp cannot run NoMem: there is no partition to retrieve")
    c3_token = None
    # ONE fingerprint per condition, because NoMem is filed under a single shared key
    # (user 2026-11-19). With a per-batch fingerprint the NoMem rows of a --injection
    # prompt batch and a --injection native batch would still differ, and the shared row
    # would be re-run once per recipe anyway.
    #
    # --accept-fp: pin the fingerprint to the value an EARLIER batch recorded.
    #
    # Why this exists (user decision 2026-11-24). Adding the C=3 (mcp) branch touched
    # prompt constants that participate in the hash, so every fingerprint changed even
    # though the wording that the C=1/C=2 rows actually see did NOT change in meaning.
    # Without a way to pin it, `find_existing()` treats all 600 finished openclaw units
    # as missing and re-runs them (~28 h) while leaving the originals in place -- two
    # fingerprints for one protocol, which is worse than not resuming at all.
    #
    # It is deliberately explicit and per-batch: --accept-fp 6214907305c2,e9da7973f50a
    # means "I assert these finished rows were measured under this same protocol".
    # Order follows --conditions; when the count matches the condition list, values are
    # bound by position, otherwise they are bound by the order of --conditions anyway, so
    # always pass one value per condition.
    fps = {}
    for cond in conds:
        fps[cond] = config_fingerprint(a.sim, a.matcher, a.parse_mode, a.points_src,
                                       agent=a.agent, injection=injection, condition=cond)
    if a.accept_fp:
        pinned = [s.strip() for s in str(a.accept_fp).split(",") if s.strip()]
        if len(pinned) != len(conds):
            raise SystemExit(
                "--accept-fp needs exactly one value per condition (%d), got %d: %s"
                % (len(conds), len(pinned), pinned))
        for cond, fp in zip(conds, pinned):
            print("  fingerprint PINNED  %-10s %s (computed %s)"
                  % (cond, fp, fps[cond]))
            fps[cond] = fp
    from .run_case import run as _run_case
    opts = {"max_turns": a.max_turns, "sim": a.sim, "matcher": a.matcher,
            "parse_mode": a.parse_mode, "injection": injection,
            "_run_case": _run_case,
            # k participates in resume identity via opts + config_fp below
            "c3_k": C3_K,
            # the resolved token travels with the unit so the MOUNT carries it too (see the
            # measured note above): a mount without the token authenticates nothing
            "c3_token": c3_token}

    units, skipped, claimed_elsewhere = [], 0, 0
    for cid in cases:
        for cond in conds:
            key = batch_key(cond, injection)
            if not a.force and find_existing(cid, a.agent, cond, fps[cond], key):
                skipped += 1
                continue
            # --check is a READ-ONLY preview: it must never claim units. Verified
            # 2026-11-19: running four --check previews before the real batches left 852
            # claim files whose owner processes had exited immediately afterwards. They
            # should have been taken over as stale, but the sheer number made the real
            # batches skip live-looking units ("64 unit(s) already claimed"). A preview
            # that mutates shared scheduler state is a bug regardless of the recovery path.
            if a.check:
                units.append((cid, cond))
                continue
            # Two batches started at the same moment both see "missing" (each looks at
            # the trace dir before the other has written anything) and both run the unit
            # -- verified 2026-11-19: concurrent --injection prompt and --injection native
            # batches produced 9 NoMem traces for 3 cases instead of 3, all with the same
            # config_fp. Because NoMem is a SHARED row by design, that wastes real compute.
            # Units are therefore claimed atomically through the filesystem; a unit
            # already claimed by a live process is skipped rather than duplicated.
            if a.force or not _claim_unit(a.agent, key, cond, cid, a.tag):
                if not a.force:
                    claimed_elsewhere += 1
                    continue
            units.append((cid, cond))

    fp_desc = ", ".join("%s=%s" % (c, fps[c]) for c in conds)
    print("config_fp: %s  cases=%d  conditions=%d  total=%d  existing=%d  to-run=%d  jobs=%d"
          % (fp_desc, len(cases), len(conds), len(cases) * len(conds), skipped, len(units),
             a.jobs))
    # Mirror the two branches of the design in the log, so an operator can see immediately
    # that the baseline row is NOT an injection experiment.
    nomem_rows = [c for c in conds if is_nomem(c)]
    mem_rows = [c for c in conds if not is_nomem(c)]
    if nomem_rows:
        print("branch NoMem : %d case(s) x %d row(s); injection=none, native memory OFF, "
              "shared across --injection batches"
              % (len(cases), len(nomem_rows)))
    if mem_rows:
        print("branch memory: %d case(s) x %d condition(s) x injection=%s"
              % (len(cases), len(mem_rows), injection))
    if claimed_elsewhere:
        print("note: %d unit(s) are already claimed by another RUNNING batch and were "
              "skipped (their traces will appear when that batch finishes)"
              % claimed_elsewhere)
    c3_token = ""
    if injection == "mcp":
        from .memory.batch_c3 import check_route_b
        from .memory.tac_client import TacClient, TacError
        if a.check or a.probe:
            # The setup preview launches only the local stdio MCP server. Remote retrieval
            # and Agent adapters require live dependencies; checking those here would make
            # a read-only CI check depend on optional packages.
            _, detail = check_route_b(live=False)
            print("C=3 (mcp): %s; k=%d%s" % (
                detail, C3_K, " (read-only preview)" if a.check else ""))
        else:
            if find_spec("websockets") is None:
                raise SystemExit(
                    "injection=mcp needs websockets; install requirements-live.txt")
            try:
                c3_token = TacClient("u_launch_check").token
                c3_token, detail = check_route_b(token=c3_token, live=True)
            except (TacError, RuntimeError) as e:
                raise SystemExit("injection=mcp cannot start: %s" % e)
            print("C=3 (mcp): %s; k=%d" % (detail, C3_K))
    if a.check:
        return
    if a.probe:
        from .data_loader import stage_attachments
        from .preflight import probe_harness
        if conds != ["NoMem"]:
            raise SystemExit("--probe supports NoMem only; do not reserve or bill a treatment row")
        probe_dir = stage_attachments(cases[0], "preflight_%d" % os.getpid())[0]
        try:
            result = probe_harness(a.agent, injection)
        finally:
            shutil.rmtree(probe_dir.parent, ignore_errors=True)
        for item in result["checks"]:
            print("[%s] %s: %s" % (item["status"].upper(), item["name"], item["detail"]))
        if not result["ok"]:
            raise SystemExit("configuration preflight failed; no case was run")
        print("configuration preflight: PASS (no case was run)")
        return
    if not units:
        print("nothing to run: every requested unit already has a matching trace")
        return

    # openclaw: one Gateway for the whole batch. Booting the embedded runtime per turn
    # costs ~36 s/turn (measured) versus 1-9 s through a warm Gateway.
    #
    # DISABLED for runs that have attachments (user question 2026-11-19: "会影响并行吗").
    # Yes -- it breaks attachments, in two independent ways, both measured:
    #   1. Gateway mode forces ONE shared profile (shared_profile=True), and the workspace
    #      is written into THAT one config file. Every parallel worker overwrites
    #      agents.entries.main.workspace with its own cwd, so the last writer wins and the
    #      others point at a foreign directory.
    #   2. A per-run profile does not help: connected to a shared Gateway, the WORKSPACE
    #      is resolved by the Gateway process, not by the client's profile. Verified --
    #      two per-run profiles with different cwds both reported the gateway profile's
    #      workspace and saw neither attachment.
    # So the Gateway path is only safe when NO case has attachments. Rather than silently
    # producing attachment-free data (which is exactly the bug that invalidated the
    # earlier openclaw rows), the batch refuses unless --allow-openclaw-gateway-with-attachments.
    gw = None
    if a.agent in ("openclaw",) and a.openclaw_gateway:
        # 2026-11-20: attachments are NO LONGER a reason to refuse the Gateway.
        #
        # The old refusal was based on "Gateway mode shares ONE profile, so all parallel
        # workers point at the same workspace". That was true of the way the batch used
        # it (a single `agents.entries.main.workspace`), not of OpenClaw itself:
        # `agents.entries` is keyed by agent id and `openclaw agent --agent <id>` speaks
        # as that id, so one warm Gateway can host many agents with independent
        # workspaces. Verified live: agent A saw only _gwtest_a / MARKER_A_12345, agent B
        # saw only _gwtest_b / MARKER_B_67890.
        #
        # Each run now registers its own agent (OpenclawAdapter.register_run_agent), so
        # attachments stay visible while every turn keeps the warm Gateway path.
        # Measured: ~29 s/turn warm versus ~93 s/turn embedded.
        #
        # What is still true and is printed once so it cannot be missed: the Gateway
        # serialises requests internally (3 parallel turns: 230 s versus 193 s
        # sequential), so --jobs does NOT shorten an openclaw batch. Speed comes from
        # the warm runtime only.
        import os as _os
        _os.environ["EXP_OPENCLAW_GATEWAY"] = "1"
        from .adapters.openclaw_adapter import OpenclawAdapter
        # The mount must be in the batch profile BEFORE the Gateway loads it. The previous
        # `fresh_profile()` only renamed the profile; it never called seed_profile(), and
        # prepare_c3_batch_profile was dead code, so the warm C=3 path ran with an
        # unprepared/empty profile. Seed it here, then start the Gateway.
        gw = OpenclawAdapter.prepare_c3_batch_profile(a.tag or "run")
        print("starting openclaw gateway for profile %s ..." % gw.profile)
        port, pid = gw.start_gateway()
        # The run adapters must name the SAME profile as the Gateway.
        #
        # Measured 2026-11-20, twice, both ending in
        #   'cli_error: Unknown agent id "run-cwd-N". Use "openclaw --profile eval-nomem
        #    agents list" to see configured agents.'
        # The Gateway was started as one profile ("<base>-<tag>-batch") while every run
        # adapter kept its own base profile ("eval-nomem"). `--agent <id>` is resolved
        # against the roster of the profile named on the COMMAND LINE, so an agent
        # registered in the Gateway's profile was invisible to a caller that named a
        # different one. Pinning the batch profile removes the mismatch; per-run memory
        # isolation is still guaranteed, because reset_for_new_run() wipes the agent's
        # own state dir + workspace between units.
        OpenclawAdapter.bind_gateway(port, gw._gateway_token, gw.profile, force_profile=gw.profile)
        # belt-and-braces env channel: the class attribute above was not dependable
        # inside worker threads (see OpenclawAdapter._use_gateway), and the profile name
        # must agree with the Gateway's or `agents add` writes to a roster nobody reads.
        _os.environ["EXP_OPENCLAW_GATEWAY_PROFILE"] = str(gw.profile)
        print("openclaw gateway ready on port %d (pid %d)" % (port, pid))
        if a.jobs > 1:
            print("NOTE: openclaw Gateway serialises turns internally; --jobs %d will not "
                  "increase throughput (speed comes from the warm runtime, ~29s vs ~93s "
                  "per turn). Consider --jobs 1." % a.jobs)

    t0 = time.time()
    rows = []

    # ---- SIMULATOR PREFLIGHT. One call, before any unit runs.
    #
    # The simulator is the model that ANSWERS the agent's questions. On 2026-11-23 23:57
    # its model code started returning HTTP 402 (quota exhausted) and the batch kept
    # going: each turn quietly fell back to the rule parser, the summary still said
    # "plan produced: 100%", and 27 units (144 turns) were degraded before anyone looked.
    # A batch that cannot answer questions is not running the experiment, so this is a
    # hard stop rather than a warning.
    if a.sim == "llm":
        from .user_sim import preflight as _sim_preflight
        _sim_preflight()

    # One parser (and one matcher) shared by every worker: the underlying LLM client is
    # stateless and the caches are lock-protected.
    from .llm_parse import make_parser
    parser = make_parser(a.parse_mode == "llm")
    if parser is not None:
        print("turn triage: LLM (fallback to rules on LLM failure, recorded per turn)")

    # The round judge exists in the formal scoring chain, but its client remains lazy:
    # cache-only evaluation and adapter smoke tests must work without a hidden LLM call.
    from .llm_judge import RoundJudge
    judge = RoundJudge()

    # ---- Gateway health: recycle it periodically, and verify before every submit.
    #
    # Measured 2026-11-21..23 over a 53-hour batch: the long-lived Gateway degraded
    # steadily and then died. Every unit from 22:00 onward failed with
    #     "cli_error: gateway timeout after 10000ms"
    # and, because a dead Gateway is only discovered by TRYING, each unit burned
    # 740-1240 s before failing -- 12 hours produced ZERO usable units while the batch
    # kept accepting work. Two independent defences are needed:
    #   (a) recycle on a unit counter, because the leak is time/volume dependent;
    #   (b) probe the Gateway before each submit, so a dead one is replaced immediately
    #       instead of costing a full timeout per unit.
    GW_RESTART_EVERY = int(os.environ.get("EXP_OPENCLAW_GW_RESTART_EVERY", "25"))
    _gw_state = {"units": 0, "restarts": 0}

    def _gw_alive():
        if gw is None:
            return True
        try:
            import socket
            port = gw._gateway_port or gw.gateway_port()
            s = socket.create_connection(("127.0.0.1", port), timeout=5)
            s.close()
            return True
        except Exception:
            return False

    def _gw_recycle(reason):
        nonlocal gw
        if gw is None:
            return None
        print("   [gateway] recycling (%s) ..." % reason, flush=True)
        try:
            gw.stop_gateway()
        except Exception:
            pass
        gw2 = OpenclawAdapter(model=None, shared_profile=True,
                              mcp_config=getattr(gw, "mcp_config", None))
        gw2.profile = gw.profile
        gw2.base_profile = gw.profile
        # REUSE the token: start_gateway() otherwise mints a new one and writes it to the
        # profile config, while any adapter that already captured the old token would be
        # locked out ("gateway agent requires credentials before opening a websocket").
        gw2._gateway_token = getattr(gw, "_gateway_token", None)
        port2, pid2 = gw2.start_gateway()
        OpenclawAdapter.bind_gateway(port2, gw2._gateway_token, gw2.profile,
                                     force_profile=gw2.profile)
        os.environ["EXP_OPENCLAW_GATEWAY_PROFILE"] = str(gw2.profile)
        _gw_state["restarts"] += 1
        print("   [gateway] ready again on port %d (pid %d, restart #%d)"
              % (port2, pid2, _gw_state["restarts"]), flush=True)
        gw = gw2
        return gw

    def delayed(u, k):
        time.sleep(1.0 * k)
        return one_unit(u[0], u[1], a.agent, opts, fps[u[1]], parser, judge,
                        retries=a.infra_retries)

    with ThreadPoolExecutor(max_workers=a.jobs) as ex:
        futs = {}
        # BUG FIXED 2026-11-23: this loop used to submit EVERY unit up front and bump the
        # counter per SUBMISSION. Because submission is instant, the counter hit its
        # 25-unit multiple within milliseconds and launched three Gateway recycles before
        # a single turn had run -- the batch then sat in repeated recycling and produced
        # nothing (observed: 3 restarts in 5 minutes, 0 traces). The counter must follow
        # COMPLETION, and with jobs=1 there is no reason to queue ahead at all: submitting
        # one unit at a time makes the "recycle between units" check actually mean that.
        if gw is not None and a.jobs == 1:
            for k, u in enumerate(units):
                if _gw_state["units"] and _gw_state["units"] % GW_RESTART_EVERY == 0:
                    _gw_recycle("%d units since last boot" % GW_RESTART_EVERY)
                elif not _gw_alive():
                    _gw_recycle("health probe failed")
                fut = ex.submit(delayed, u, 0)
                rows.append(fut.result())
                _gw_state["units"] += 1
                done = len(rows)
                if done % 10 == 0:
                    el = time.time() - t0
                    eta = el / done * (len(units) - done) / 60.0
                    print("   progress %d/%d  elapsed %.1f min  eta %.0f min  gw_restarts=%d"
                          % (done, len(units), el / 60.0, eta, _gw_state["restarts"]),
                          flush=True)
        else:
            for k, u in enumerate(units):
                if gw is not None and _gw_state["units"] and \
                        _gw_state["units"] % GW_RESTART_EVERY == 0:
                    _gw_recycle("%d completed units" % GW_RESTART_EVERY)
                futs[ex.submit(delayed, u, k % a.jobs)] = u
            for f in as_completed(futs):
                rows.append(f.result())
                _gw_state["units"] += 1
                done = len(rows)
                if done % 10 == 0:
                    el = time.time() - t0
                    eta = el / done * (len(units) - done) / 60.0
                    print("   progress %d/%d  elapsed %.1f min  eta %.0f min  gw_restarts=%d"
                          % (done, len(units), el / 60.0, eta, _gw_state["restarts"]))

    if gw is not None:
        gw.stop_gateway()
        print("openclaw gateway stopped")

    el = time.time() - t0
    ok = [r for r in rows if r.get("final_plan")]
    print("\n" + "=" * 90)
    print("DONE %d units in %.1f min (%.1f min/unit serialised, %.2f min/unit effective)"
          % (len(rows), el / 60.0, el / 60.0 * a.jobs / max(1, len(rows)),
             el / 60.0 / max(1, len(rows))))
    print("plan produced: %d/%d" % (len(ok), len(rows)))

    # ---- C=2 data-quality gate. A run whose memories never reached the native store is
    # a NoMem run wearing a C=2 label; it must be counted out loud here, not discovered
    # later during analysis.
    if injection == "native":
        deliv = [(r.get("case_id"), r.get("condition"),
                  (r.get("native_memory_delivery") or {})) for r in rows]
        unverified = [(c, k, d) for c, k, d in deliv
                      if d and d.get("n_memories") and not d.get("verified")]
        if unverified:
            print("!! C=2 DELIVERY UNVERIFIED: %d/%d units" % (len(unverified), len(deliv)))
            for c, k, d in unverified[:10]:
                print("   case %s/%s: %s/%s delivered %s"
                      % (c, k, d.get("n_delivered"), d.get("n_memories"),
                         d.get("problem") or d.get("missing_sample")))
        else:
            print("C=2 delivery: verified for every unit with memories "
                  "(%d units, 0 verified failures)"
                  % len([1 for _c, _k, d in deliv if d and d.get("n_memories")]))

    if injection == "mcp":
        md = [(r.get("case_id"), r.get("condition"), (r.get("mcp_delivery") or {}))
              for r in rows]
        unverified = [(c, k, d) for c, k, d in md if not d.get("verified")]
        unclosed = []
        for c, k, d in md:
            if not d.get("verified"):
                continue
            if a.agent == "openclaw":
                mount = d.get("mount") or {}
                probe = mount.get("live_probe") or {}
                if not (mount.get("mounted") and mount.get("partition_matches")
                        and probe.get("launched") and probe.get("initialized")
                        and probe.get("had_memory_get")):
                    unclosed.append((c, k, mount))
        print("C=3 delivery: verified %d/%d; OpenClaw live mount closed %d/%d"
              % (len(md) - len(unverified), len(md),
                 len(md) - len(unverified) - len(unclosed), len(md)))
        if unverified:
            print("!! C=3 DELIVERY UNVERIFIED: %s"
                  % ["%s/%s" % (c, k) for c, k, _d in unverified][:20])
        if unclosed:
            print("!! C=3 MOUNT UNCLOSED: %s"
                  % ["%s/%s" % (c, k) for c, k, _m in unclosed][:20])

    if parser is not None:
        print("turn triage: %d LLM calls, %d cache hits, %d rule fallbacks"
              % (parser.n_calls, parser.n_cache_hits, parser.n_fallback))
        if parser.n_fallback:
            print("  WARNING: %d turns were classified by RULES -- inspect parsed_by"
                  % parser.n_fallback)
    failed = [r for r in rows if r.get("error")]
    if failed:
        print("failed: %d -> %s" % (len(failed),
                                    ["%s/%s" % (r["case_id"], r["condition"]) for r in failed][:20]))

    out = EXP_ROOT / "batches" / ("par_%s%s.json" % (time.strftime("%Y%m%d-%H%M%S"),
                                                     ("_" + a.tag) if a.tag else ""))
    out.parent.mkdir(parents=True, exist_ok=True)
    slim = [{"run_id": r.get("run_id"), "case_id": r.get("case_id"),
             "condition": r.get("condition"), "n_turns": r.get("n_turns"),
             "terminated_by": r.get("terminated_by"), "plan": bool(r.get("final_plan")),
             "indicators": r.get("indicators"), "error": r.get("error"),
             # C=2: per-unit proof that the memories actually reached the native store
             "native_memory_delivery": r.get("native_memory_delivery"),
             # C=3: the route-B proof plus the runtime mount/process probe
             "mcp_delivery": r.get("mcp_delivery")}
            for r in rows]
    summary = {"config_fp": fps, "agent": a.agent, "injection": a.injection,
               "jobs": a.jobs,
               "elapsed_min": round(el / 60.0, 1), "rows": slim}
    out.write_text(json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")
    print("summary -> %s" % out)

    # ---- archive into the run store (every run is preserved this way, per user request)
    # Archiving must NEVER make a finished run look failed: if it breaks, say so loudly and
    # still exit 0 -- the traces are already on disk and the batch itself succeeded.
    try:
        from .archive import archive
        run_id = "%s_%s" % ((a.tag or "run"), time.strftime("%Y%m%d-%H%M%S"))
        bundle = archive(
            run_id, [r.get("_trace_path") for r in rows if r.get("_trace_path")],
            tag=a.tag, agent=a.agent,
            # one per condition: NoMem is filed under its own shared key
            config_fp=", ".join("%s=%s" % (c, fps[c]) for c in conds),
            injection=a.injection, elapsed_min=round(el / 60.0, 1),
            batch_summary=summary,
            extra={"injection": a.injection,
                   "config_fp_by_condition": fps,
                   "description": "%s | cases=%s | conditions=%s | injection=%s | jobs=%d"
                                   % (a.tag or a.cases, a.cases, ",".join(conds),
                                      a.injection, a.jobs)})
        print("runstore -> %s" % bundle)
    except Exception as e:  # noqa: BLE001
        print("\n!! runstore ARCHIVE FAILED: %s" % e)
        print("!! traces are intact in %s ; re-run the archive step by hand" % RUNS_DIR)


if __name__ == "__main__":
    main()