# -*- coding: utf-8 -*-
"""Load a case from dataset.csv and stage its attachments into an isolated work dir.

Invariant (plan §C.4): in the NoMem condition the agent sees ONLY
`query` + attachment files. `scenario` is hidden background and is deliberately
NOT passed to the agent -- it is only available to the user simulator and the judge.
"""
import csv
import json
import shutil
from pathlib import Path

from .config import DATA_CSV, ATTACH_ROOT, WORK_DIR, EXP_ROOT
from .point_keys import POINT_KEYS

# ---------------------------------------------------------------------------
# data/dataset.csv is the SINGLE SOURCE OF TRUTH for ambiguity points.
#
# Historically the csv held the ORIGINAL compound points and an LLM split them into
# gold/atomic_points*.json at scoring time, so the file and the scored reality differed
# (865 points in the csv vs 1538 used for scoring). On 2026-11-05 the split was written
# into the csv itself (see experiments/write_split_to_csv.py) and this loader stops
# reading gold/ entirely: whatever is in the csv IS the point set, edited or not.
#
# The gold files are kept as a historical record only.
#
# 2026-11-06 REVERSAL (user decision): the atomic split was the wrong lever. Measured
# complaint: "并不是预设的模糊点不全，而是 agent 问的问题太细" -- a task PLAN legitimately
# leaves implementation detail open, so scoring it against 1500 micro-decisions rewards
# over-questioning. A point only has to cover ONE big direction the query leaves open.
# POINTS_FILE (gold/points_coarse.json) therefore holds the pre-split direction-level set
# (867 points, built by experiments/restore_coarse_points.py) and takes priority; the csv
# keeps the atomic set so old traces can still be re-scored against what they were run on.
# ---------------------------------------------------------------------------
import os as _os

# Raw run archives and legacy gold caches are not part of the public release. The
# versioned CSV point set is authoritative for the formal experiment.
POINTS_FILE = EXP_ROOT / "gold" / "points_coarse.json"
_COARSE = None


def _coarse_points():
    global _COARSE
    if _COARSE is None:
        try:
            with open(POINTS_FILE, encoding="utf-8") as f:
                _COARSE = json.load(f)
        except Exception:
            _COARSE = {}
    return _COARSE


def points_are_coarse():
    """True when the run is scored against direction-level (not atomic) points."""
    return bool(_coarse_points())


def _atomic_points(case_id, current_points=None):
    """Deprecated shim -- always None. Points now come from POINTS_FILE or the csv."""
    return None


def load_case(case_id):
    with open(DATA_CSV, encoding="utf-8-sig", newline="") as f:
        for r in csv.DictReader(f):
            if int(r["id"]) == int(case_id):
                amb = json.loads(r["ambiguity_details"] or "[]")
                csv_points = [dict(p) for p in amb]
                coarse = _coarse_points().get(r["id"])
                if coarse and coarse.get("points"):
                    # 2026-11-09 REVERSAL: v4's csv now carries its own point_id, and every
                    # M point is bound to exactly one P memory by that id. Scoring against
                    # the old direction-level file would drop the ids and break the binding,
                    # so the coarse file is only used when the csv has no ids at all.
                    if not all(p.get("point_id") for p in csv_points):
                        amb = [dict(p) for p in coarse["points"]]
                # points stored in the csv keep their own `keys` cues; fill in the ones
                # that predate them from the lexical table
                for p in amb:
                    if isinstance(p, dict) and p.get("content") and not p.get("keys"):
                        k = POINT_KEYS.get(p["content"].strip())
                        if k:
                            p["keys"] = list(k)
                mem = json.loads(r["memory"] or "[]")
                has_ids = all(p.get("point_id") for p in csv_points) and bool(csv_points)
                return {
                    "id": int(r["id"]),
                    "query": r["query"],
                    "scenario": r["scenario"],           # NEVER given to the agent
                    "task_type": r["task_type"],
                    "task_content": r["task_content"],
                    "ambiguity_details": amb,
                    "ambiguity_original": amb,
                    # v4 points carry a point_id that binds each M point to exactly one P
                    # memory; when they do, coverage is decided by that binding instead of
                    # by an LLM "does the memory answer this?" judgement.
                    "points_have_ids": has_ids,
                    # direction-level points: one point = one big open direction of the
                    # query, not one micro-decision. See the note above _coarse_points.
                    "is_atomic": not has_ids,
                    "points_source": "csv_v4" if has_ids
                    else (coarse.get("source") if coarse else "csv"),
                    "attachment_requirement": r["attachment_requirement"],
                    "memory": mem,
                    # 2026-11-09: the FULL memory records (with memory_id / type /
                    # point_id). The simulator's answer material is looked up from here by
                    # point_id, so P memories stay bound to the point they answer.
                    "memory_full": mem,
                }
    raise SystemExit("case id %s not found" % case_id)


def stage_attachments(case_id, run_id):
    """Copy this case's attachment files into a fresh per-run work dir.

    Returns (work_dir, [filenames]).

    Deletion is RETRIED. `run_id` carries a timestamp so a genuine collision is
    impossible, but a previous process may still be releasing handles inside the tree --
    verified 2026-11-19: OpenClaw writes a .git directory into its workspace, and a
    concurrent run died with "[WinError 145] 目录不是空的" while rmtree raced that writer.
    A retry loop turns a transient sharing violation into a non-event.
    """
    import time as _time
    src = ATTACH_ROOT / ("id_%d" % int(case_id))
    dst = WORK_DIR / run_id / "cwd"
    if dst.exists():
        last = None
        for _attempt in range(6):
            try:
                shutil.rmtree(dst)
                last = None
                break
            except Exception as e:      # noqa: BLE001
                last = e
                _time.sleep(0.5 * (_attempt + 1))
        if last is not None:
            # last resort: clear the CONTENTS rather than fighting the directory handle
            try:
                for child in dst.iterdir():
                    if child.is_dir():
                        shutil.rmtree(child, ignore_errors=True)
                    else:
                        try:
                            child.unlink()
                        except Exception:
                            pass
            except Exception:
                raise RuntimeError("could not reset work dir %s: %s" % (dst, last))
    dst.mkdir(parents=True, exist_ok=True)

    names = []
    if src.is_dir():
        for f in sorted(src.iterdir()):
            if f.is_file():
                shutil.copy2(f, dst / f.name)
                names.append(f.name)
    return dst, names


def memory_texts(case, condition):
    """Return the list of memory strings to inject, ALREADY shuffled and type-stripped.

    The NoMem baseline returns [] by CONSTRUCTION, not by a lookup that happens to come
    back empty: `is_nomem()` is the branch test, so no memory set can ever be attached to
    that row by accident.

    NoMem    -> []
    AllMem   -> all P/N/I of this case, shuffled (seed fixed by case id)
    Oracle-P -> only P memories, shuffled
    """
    import random
    from .config import is_nomem
    if is_nomem(condition):
        return []
    mem = case["memory"]
    if condition == "Oracle-P":
        picked = [m["content"] for m in mem if m.get("type") == "P"]
    elif condition == "AllMem":
        picked = [m["content"] for m in mem]
    else:
        raise ValueError("unknown condition %s" % condition)
    rnd = random.Random(case["id"])
    rnd.shuffle(picked)          # order must not leak the P/N/I structure
    return picked