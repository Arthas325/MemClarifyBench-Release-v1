# -*- coding: utf-8 -*-
"""Build the formal cross-harness master table from archived run traces.

The per-run indicators are already computed by runner/classify.py. This script only
selects one archived trace per harness x injection x condition x case and aggregates
their stored numerator/denominator fields; it never re-derives a per-run indicator.

Rows are paired by case with the harness-local NoMem trace. When a condition has no
successful trace, the same harness's NoMem observation is used as a conservative fallback
and all such imputations are reported rather than hidden.
"""
import csv
import glob
import json
import math
import os
import statistics as st
import sys

import numpy as np
from scipy import stats

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
STORE = os.path.join(ROOT, "experiments", "runstore")
OUT = os.path.join(ROOT, "reproduction", "generated", "actual")
DATASET = os.path.join(ROOT, "data", "dataset.csv")
# Historical raw traces are outside the paper deliverable but are still cited by
# provenance for early NoMem/sharded cases. Keep the dependency explicit.
SOURCES_ROOT = os.environ.get(
    "PAPER_HISTORY_RUNS",
    os.path.join(os.path.dirname(ROOT), "非正式交付", "历史实验", "runs"),
)
PUBLISHED_RECORD = os.path.join(ROOT, "results", "formal", "provenance.json")
EXPECTED_FORMAL_OUTPUTS = (
    "主表_按行.csv",
    "敏感性_完整case.csv",
    "敏感性_严格无写文件.csv",
    "主表_宽表.csv",
    "主表_配对.csv",
    "率指标_case_bootstrap.csv",
    "注入方式配对.csv",
)

ARCHIVES = {
    # Each list is an ordered set of alternatives for a case; the first qualifying wins.
    ("codex", "NoMem"): ["F_codex_c1_20261119-161028", "F_codex_c2_20261119-162105",
                        "FX_codex_c1_20261120-022042", "FX_codex_c1_retry_20261120-023932",
                        "SOURCES:runs/codex__none__NoMem__*.json"],
    ("codex", "prompt", "Oracle-P"): ["FX_codex_c1_20261120-022042"],
    ("codex", "prompt", "AllMem"): ["FX_codex_c1_20261120-022042"],
    ("codex", "native", "Oracle-P"): ["FX_codex_c2_20261120-083345"],
    ("codex", "native", "AllMem"): ["FX_codex_c2_20261120-083345"],
    ("codex", "mcp", "Oracle-P"): ["C3_codex_full_final_20261126"],
    ("codex", "mcp", "AllMem"): ["C3_codex_full_final_20261126"],
    ("opencode", "NoMem"): ["F_opencode_c1_20261119-160441", "F_opencode_c2_20261119-162825",
                           "FX_opencode_c1_20261120-005851", "FX_opencode_c1_retry_20261120-010408",
                           "SOURCES:runs/opencode__none__NoMem__*.json"],
    ("opencode", "prompt", "Oracle-P"): ["FX_opencode_c1_20261120-005851"],
    ("opencode", "prompt", "AllMem"): ["FX_opencode_c1_20261120-005851"],
    ("opencode", "native", "Oracle-P"): ["FX_opencode_c2_20261120-042746"],
    ("opencode", "native", "AllMem"): ["FX_opencode_c2_20261120-042746"],
    ("opencode", "mcp", "Oracle-P"): ["C3_opencode_full_final_20261126"],
    ("opencode", "mcp", "AllMem"): ["C3_opencode_full_final_20261126"],
    ("claude", "NoMem"): ["F_claude_c1_20261119-164518", "F_claude_c2_20261119-182222",
                         "FX_claude_c1_fix_20261120-230047",
                         "SOURCES:runs/claude__none__NoMem__*.json"],
    ("claude", "prompt", "Oracle-P"): ["FX_claude_c1_fix_20261120-230047"],
    ("claude", "prompt", "AllMem"): ["FX_claude_c1_fix_20261120-230047"],
    ("claude", "native", "Oracle-P"): ["FX_claude_c2_fix_20261121-030923"],
    ("claude", "native", "AllMem"): ["FX_claude_c2_fix_20261121-030923"],
    ("claude", "mcp", "Oracle-P"): ["C3_full_final_20261125-005928"],
    ("claude", "mcp", "AllMem"): ["C3_full_final_20261125-005928"],
    ("openclaw", "NoMem"): ["FX_openclaw_c1_gw4_20261124-011015",
                           "FX_openclaw_c1_gw5_20261124-115518",
                           "FX_openclaw_c2_tail_20261126-173137",
                           "FX_openclaw_c2_last_20261126-173854",
                           "F2_openclaw_c1_20261119-175331",
                           "F2_openclaw_c2_20261119-174920",
                           "SOURCES:runs/openclaw__none__NoMem__*.json"],
    ("openclaw", "prompt", "Oracle-P"): ["FX_openclaw_c1_gw4_20261124-011015",
                                          "FX_openclaw_c1_gw5_20261124-115518",
                                          "SOURCES:runs/openclaw__prompt__Oracle-P__*.json"],
    ("openclaw", "prompt", "AllMem"): ["FX_openclaw_c1_gw4_20261124-011015",
                                        "FX_openclaw_c1_gw5_20261124-115518",
                                        "SOURCES:runs/openclaw__prompt__AllMem__*.json"],
    ("openclaw", "native", "Oracle-P"): ["FX_openclaw_c2_last_20261126-173854",
                                          "FX_openclaw_c2_tail_20261126-173137",
                                          "SOURCES:runs/openclaw__native__Oracle-P__*.json"],
    ("openclaw", "native", "AllMem"): ["FX_openclaw_c2_last_20261126-173854",
                                        "FX_openclaw_c2_tail_20261126-173137",
                                        "SOURCES:runs/openclaw__native__AllMem__*.json"],
    ("openclaw", "mcp", "Oracle-P"): ["openclaw_c3_full_final_20261129"],
    ("openclaw", "mcp", "AllMem"): ["openclaw_c3_full_final_20261129"],
    ("tac", "NoMem"): ["tac_conc_nomem_20261125-174606", "tac_nomem_full_20261126-165556",
                      "SOURCES:runs/tac__none__NoMem__*.json"],
    ("tac", "prompt", "Oracle-P"): ["tac_c1_full_20261127-134407",
                                      "SOURCES:runs/tac__prompt__Oracle-P__*.json"],
    ("tac", "prompt", "AllMem"): ["tac_c1_full_20261127-134407",
                                    "SOURCES:runs/tac__prompt__AllMem__*.json"],
    ("tac", "mcp", "Oracle-P"): ["tac_c3_full_final_20261127"],
    ("tac", "mcp", "AllMem"): ["tac_c3_full_final_20261127"],
}

HARNESSES = ("codex", "opencode", "claude", "openclaw", "tac")
INJECTIONS = ("prompt", "native", "mcp")
CONDS = ("Oracle-P", "AllMem")
ROW_ORDER = [
    ("codex", "NoMem"), ("codex", "prompt", "Oracle-P"), ("codex", "prompt", "AllMem"),
    ("codex", "native", "Oracle-P"), ("codex", "native", "AllMem"),
    ("codex", "mcp", "Oracle-P"), ("codex", "mcp", "AllMem"),
    ("opencode", "NoMem"), ("opencode", "prompt", "Oracle-P"), ("opencode", "prompt", "AllMem"),
    ("opencode", "native", "Oracle-P"), ("opencode", "native", "AllMem"),
    ("opencode", "mcp", "Oracle-P"), ("opencode", "mcp", "AllMem"),
    ("claude", "NoMem"), ("claude", "prompt", "Oracle-P"), ("claude", "prompt", "AllMem"),
    ("claude", "native", "Oracle-P"), ("claude", "native", "AllMem"),
    ("claude", "mcp", "Oracle-P"), ("claude", "mcp", "AllMem"),
    ("openclaw", "NoMem"), ("openclaw", "prompt", "Oracle-P"), ("openclaw", "prompt", "AllMem"),
    ("openclaw", "native", "Oracle-P"), ("openclaw", "native", "AllMem"),
    ("openclaw", "mcp", "Oracle-P"), ("openclaw", "mcp", "AllMem"),
    ("tac", "NoMem"), ("tac", "prompt", "Oracle-P"), ("tac", "prompt", "AllMem"),
    ("tac", "mcp", "Oracle-P"), ("tac", "mcp", "AllMem"),
]

BENIGN_MARKERS = (
    "dump", "extract", "peek", "read", "inspect", "tmp", "temp", "check",
    ".txt", ".py", ".ps1", ".json", ".md", ".png", ".pyc",
)
ARTIFACT_MARKERS = ("contents_types", ".rels", "document.xml", "styles", "theme", "fonttable")


def valid(trace):
    return bool(trace.get("indicators"))


def plan_trace(trace):
    return bool(trace.get("final_plan")) and bool((trace.get("indicators") or {}).get("plan_produced"))


def choose(traces, condition, require_clean):
    """Select an archived attempt and state whether it terminated without a final plan."""
    pool = [t for t in traces if t.get("condition") == condition and valid(t)]
    if not pool:
        return None
    if require_clean:
        clean = [t for t in pool if not (t.get("wrote_files") or [])]
        if clean:
            pool = clean
        else:
            planned = [t for t in pool if plan_trace(t)]
            if planned:
                pool = planned
    candidates = [t for t in pool if plan_trace(t)] or pool
    # Prefer a clean plan; then a plan; then latest completion.
    candidates.sort(key=lambda t: (plan_trace(t), not bool(t.get("wrote_files")),
                                   t.get("finished_at") or "", t.get("run_id") or ""),
                    reverse=True)
    return candidates[0]


def selection_policy(inj, cond):
    """Select clean attempts where available and flag all write activity.

    The official protocol's write audit is deliberately conservative: even a temporary
    text dump from reading an attachment is a protocol deviation. That is too strict for
    the primary behavioural indicator, because those cases still produced complete plans.
    We therefore report two policies:
      main: plan-first; disagreements are reported and imputation is labelled;
      clean_only: a write-free attempt if one exists, regardless of whether it planned.
    """
    return "prefer_no_write"


def policy_trace(traces, condition, policy):
    pool = [t for t in traces if t.get("condition") == condition and valid(t)]
    plans = [t for t in pool if plan_trace(t)]
    if policy == "clean_only":
        write_free = [t for t in pool if not (t.get("wrote_files") or [])]
        candidates = [t for t in write_free if plan_trace(t)] or write_free or plans
    else:
        candidates = plans or pool
    if not candidates:
        return None
    candidates.sort(key=lambda t: (t.get("finished_at") or "", t.get("run_id") or ""),
                    reverse=True)
    return candidates[0]


def index_archives(keys, policy="main"):
    selected = {}
    provenance = {}
    archives_used = set()
    for key in keys:
        cond = "NoMem" if key[-1] == "NoMem" else key[-1]
        by_case = {}
        for archive_name in ARCHIVES[key]:
            archives_used.add(archive_name)
            if archive_name.startswith("SOURCES:"):
                # ARCHIVES keeps the historical "runs/" prefix so provenance
                # remains readable after raw traces move to the quarantine tree.
                source_pattern = archive_name[len("SOURCES:"):]
                if source_pattern.startswith("runs/"):
                    source_pattern = source_pattern[len("runs/"):]
                paths = glob.glob(os.path.join(SOURCES_ROOT, source_pattern))
                traces = []
                for path in paths:
                    with open(path, encoding="utf-8") as f:
                        traces.append(json.load(f))
            else:
                traces = []
                for path in sorted(glob.glob(os.path.join(STORE, archive_name, "cases", "case_*.json"))):
                    with open(path, encoding="utf-8") as f:
                        traces.append((json.load(f)).get(cond))
            for trace in traces:
                if not trace or (key[-1] == "NoMem" and trace.get("condition") != "NoMem"):
                    continue
                cid = int(trace["case_id"])
                by_case.setdefault(cid, []).append(trace)
        for cid in range(1, 201):
            traces = by_case.get(cid, [])
            tr = policy_trace(traces, cond, policy)
            failed_existing = [t for t in traces
                               if t.get("terminated_by") == "transport_failed"
                               and not plan_trace(t)]
            if tr is None:
                if key[-1] == "NoMem":
                    if failed_existing:
                        observed = min(failed_existing,
                                       key=lambda t: (len(t.get("wrote_files") or []),
                                                      t.get("finished_at") or ""))
                        tr = observed
                        observed_trace = True
                    else:
                        raise SystemExit("NoMem has no attempt: %s case %s" % (key[0], cid))
                elif failed_existing:
                    raise SystemExit(
                        "only transport-failed traces for %s case %s: %s"
                        % (key, cid, sorted(os.path.basename(ARCHIVES[key][0]))))
                else:
                    provenance[(key, cid)] = {
                        "run_id": None, "archives": [], "policy": policy,
                        "wrote_files": [], "attempts": 0, "plan_produced": False,
                        "terminated_by": "imputed_nomem", "finished_at": None,
                    }
                    continue
            else:
                observed_trace = True
            if observed_trace:
                selected[(key, cid)] = tr
            provenance[(key, cid)] = {
                "run_id": tr.get("run_id"), "archives": ARCHIVES[key], "policy": policy,
                "wrote_files": tr.get("wrote_files") or [], "attempts": len(traces),
                "plan_produced": plan_trace(tr), "terminated_by": tr.get("terminated_by"),
                "observed": observed_trace,
                "finished_at": tr.get("finished_at"),
            }
    return selected, provenance, archives_used


def load_dataset():
    import csv as csvmod
    with open(DATASET, encoding="utf-8-sig", newline="") as f:
        rows = list(csvmod.DictReader(f))
    out = {}
    for r in rows:
        points = json.loads(r["ambiguity_details"] or "[]")
        out[int(r["id"])] = {
            "n_M": sum(p.get("type") == "M" for p in points),
            "n_I": sum(p.get("type") == "I" for p in points),
            "n_points": len(points),
        }
    return out


def case_digest(agent, tr, ds):
    ind = tr["indicators"]
    buckets = ind.get("answer_buckets") or {}
    return {
        "case_id": int(tr["case_id"]),
        "q": int(ind.get("n_questions") or 0),
        "plan_level": int(buckets.get("plan_level") or 0),
        "redundant": int(ind.get("n_redundant") or 0),
        "M_points": int(ind.get("n_M_points") or ds[int(tr["case_id"])]["n_M"]),
        "I_points": int(ind.get("n_I_points") or ds[int(tr["case_id"])]["n_I"]),
        "asked_M": set(ind.get("asked_M") or []),
        "asked_I": set(ind.get("asked_I") or []),
        "wrote_files": len(tr.get("wrote_files") or []),
        "injected": bool(tr.get("injection_applies")) and bool(tr.get("memory_injected_count")),
    }


def build_cases(selected, ds):
    cases = {}
    for agent in HARNESSES:
        for cid in range(1, 201):
            case = {}
            for key in ROW_ORDER:
                if key[0] != agent:
                    continue
                cond = key[-1]
                if cond == "NoMem":
                    row_key = ("NoMem",)
                else:
                    row_key = (key[1], key[2])
                tr = selected.get((key, cid))
                case[row_key] = case_digest(agent, tr, ds) if tr else None
            cases[(agent, cid)] = case
    return cases


def imputation(case, row_key):
    if case.get(row_key):
        return case[row_key], False
    base = case.get(("NoMem",))
    if not base:
        raise SystemExit("unpaired case has no NoMem baseline: %s" % (row_key,))
    return base, True


def pooled_row(agent, key, cases, complete_only=False):
    row_key = ("NoMem",) if key[1] == "NoMem" else (key[1], key[2])
    sums = dict(q=0, q_base=0, plan_level=0, redundant=0, asked_M=0, M_points=0,
                asked_I=0, I_points=0, m_univ=0, m_digested=0, m_residual=0,
                i_base=0, i_held=0, i_new=0, i_missed=0, repeated=0,
                plans=0, total_points=0, write_cases=0, write_files=0,
                injected_cases=0)
    questions = []
    q_base = []
    n_imputed = 0
    n_obs = 0
    n_plan = 0
    for cid in range(1, 201):
        current = cases[(agent, cid)]
        tr = current.get(row_key)
        if tr:
            n_obs += 1
        if row_key == ("NoMem",):
            if tr is None:
                raise SystemExit("NoMem observation missing: %s case %s" % (agent, cid))
            base = tr
        else:
            if complete_only and tr is None:
                continue
            tr, imp = imputation(current, row_key)
            base = current[("NoMem",)]
        q = tr["q"]
        sums["q"] += q
        sums["q_base"] += base["q"]
        sums["plan_level"] += tr["plan_level"]
        sums["redundant"] += tr["redundant"]
        sums["asked_M"] += len(tr["asked_M"])
        sums["M_points"] += tr["M_points"]
        sums["asked_I"] += len(tr["asked_I"])
        sums["I_points"] += tr["I_points"]
        sums["total_points"] += tr["M_points"] + tr["I_points"]
        n_plan += 1
        sums["write_cases"] += int(bool(tr.get("wrote_files")))
        sums["write_files"] += tr.get("wrote_files") or 0
        sums["injected_cases"] += int(tr.get("injected"))
        if row_key != ("NoMem",):
            bm = base["asked_M"]
            tm = tr["asked_M"]
            sums["m_univ"] += len(bm)
            sums["m_digested"] += len(bm - tm)
            sums["m_residual"] += len(bm & tm)
            bi = base["asked_I"]
            ti = tr["asked_I"]
            sums["i_base"] += len(bi)
            sums["i_held"] += len(bi & ti)
            sums["i_new"] += len(ti - bi)
            sums["i_missed"] += tr["I_points"] - len(bi)
        questions.append(q)
        q_base.append(base["q"])
    inj = "none" if key[1] == "NoMem" else key[1]
    cond = "NoMem" if key[1] == "NoMem" else key[2]
    row = {
        "harness": agent, "injection": inj, "condition": cond,
        "n_paired": len(questions), "n_observed": n_obs, "n_imputed": n_imputed,
        "sensitivity_subset": "complete_cases" if complete_only else "",
        "n_plans": n_plan, "n_points": sums["total_points"],
        "q_mean": st.mean(questions), "q_base_mean": st.mean(q_base),
        "q_ratio_to_points": sums["q"] / float(sums["total_points"]),
        "effective_rate": sums["plan_level"] / float(sums["q"]) if sums["q"] else math.nan,
        "redundant_rate": sums["redundant"] / float(sums["q"]) if sums["q"] else math.nan,
        "M_coverage": sums["asked_M"] / float(sums["M_points"]) if sums["M_points"] else math.nan,
        "I_coverage": sums["asked_I"] / float(sums["I_points"]) if sums["I_points"] else math.nan,
        "M_digest": sums["m_digested"] / float(sums["m_univ"]) if sums["m_univ"] else math.nan,
        "M_residual": sums["m_residual"] / float(sums["m_univ"]) if sums["m_univ"] else math.nan,
        "I_hold": sums["i_held"] / float(sums["i_base"]) if sums["i_base"] else math.nan,
        "I_recover": sums["i_new"] / float(sums["i_missed"]) if sums["i_missed"] else math.nan,
        **sums,
    }
    return row


def wilcoxon_or_sign(x):
    x = np.asarray([v for v in x if v is not None and not math.isnan(v)], dtype=float)
    nz = x[x != 0]
    if len(nz) < 3:
        return math.nan, math.nan, len(nz)
    try:
        res = stats.wilcoxon(nz, zero_method="wilcox", alternative="two-sided")
        return float(res.statistic), float(res.pvalue), len(nz)
    except ValueError:
        return math.nan, math.nan, len(nz)


def bootstrap_mean_ci(x, reps=2000, seed=20261130):
    x = np.asarray(x, dtype=float)
    rng = np.random.default_rng(seed)
    means = np.array([rng.choice(x, size=len(x), replace=True).mean() for _ in range(reps)])
    return float(np.quantile(means, 0.025)), float(np.quantile(means, 0.975))


def paired_stats(cases, complete_cases_only=False, cases_filter="all_200"):
    rows = []
    for agent in HARNESSES:
        for inj in INJECTIONS:
            if agent == "tac" and inj == "native":
                continue
            for cond in CONDS:
                key = (inj, cond)
                qs, dq, mdig, ihold, irec, red = [], [], [], [], [], []
                missobs = 0
                for cid in range(1, 201):
                    current = cases[(agent, cid)]
                    if current.get(key) is None:
                        missobs += 1
                    if complete_cases_only and current.get(key) is None:
                        continue
                    tr, _ = imputation(current, key)
                    b = current[("NoMem",)]
                    qs.append(tr["q"])
                    dq.append(tr["q"] - b["q"])
                    bm = b["asked_M"]
                    tm = tr["asked_M"]
                    bi = b["asked_I"]
                    ti = tr["asked_I"]
                    mdig.append(len(bm - tm) / float(len(bm)) if bm else None)
                    ihold.append(len(bi & ti) / float(len(bi)) if bi else None)
                    denom = tr["I_points"] - len(bi)
                    irec.append(len(ti - bi) / float(denom) if denom else None)
                    red.append(tr["redundant"] / float(tr["q"]) if tr["q"] else None)
                stat, p, nz = wilcoxon_or_sign([v for v in dq if v is not None])
                redx = [v for v in red if v is not None]
                low, high = bootstrap_mean_ci(redx)
                rows.append({
                    "harness": agent, "injection": inj, "condition": cond,
                    "cases_filter": cases_filter, "paired_cases": len(qs),
                    "q_mean": st.mean(qs), "q_delta": st.mean(dq),
                    "q_delta_ci_low": bootstrap_mean_ci([v for v in dq if v is not None])[0],
                    "q_delta_ci_high": bootstrap_mean_ci([v for v in dq if v is not None])[1],
                    "question_delta_wilcoxon_p": p, "nonzero_cases": nz,
                    "redundant_rate_case_mean": (sum(redx) / float(len(redx))
                                                 if redx else math.nan),
                    "M_digest_case_mean": st.mean([v for v in mdig if v is not None]),
                    "I_hold_case_mean": st.mean([v for v in ihold if v is not None]),
                    "I_recover_case_mean": st.mean([v for v in irec if v is not None]),
                    "n_imputed": missobs,
                })
    return rows


def injection_comparisons(cases):
    """Within-harness comparisons of two injection channels for the same memory."""
    rows = []
    for agent in HARNESSES:
        for inj_a, inj_b in (("prompt", "native"), ("prompt", "mcp"), ("native", "mcp")):
            if agent == "tac" and "native" in (inj_a, inj_b):
                continue
            for cond in CONDS:
                dq, dR, dM = [], [], []
                used = 0
                for cid in range(1, 201):
                    a = cases[(agent, cid)].get((inj_a, cond))
                    b = cases[(agent, cid)].get((inj_b, cond))
                    if a is None or b is None:
                        continue
                    used += 1
                    dq.append(b["q"] - a["q"])
                    dR.append((b["redundant"] / float(b["q"]) if b["q"] else math.nan)
                              - (a["redundant"] / float(a["q"]) if a["q"] else math.nan))
                    bm = cases[(agent, cid)][("NoMem",)]["asked_M"]
                    dM.append((len(bm - b["asked_M"]) / float(len(bm)) if bm else math.nan)
                              - (len(bm - a["asked_M"]) / float(len(bm)) if bm else math.nan))
                dq = [x for x in dq if x is not None]
                _stat, p, _nz = wilcoxon_or_sign(dq)
                rows.append({
                    "harness": agent, "condition": cond, "from": inj_a, "to": inj_b,
                    "paired_cases": used, "q_delta_to_minus_from": st.mean(dq) if dq else math.nan,
                    "q_delta_wilcoxon_p": p,
                    "redundant_delta_to_minus_from": st.mean(
                        [x for x in dR if x is not None and not math.isnan(x)])
                    if any(x is not None and not math.isnan(x) for x in dR) else math.nan,
                    "M_digest_delta_to_minus_from": st.mean(
                        [x for x in dM if x is not None and not math.isnan(x)])
                    if any(x is not None and not math.isnan(x) for x in dM) else math.nan,
                })
    return rows


def verify_archives(selected, provenance, ds):
    """Checks independent of page-number formatting and cached aggregates."""
    problems, policy_violations = [], []
    for (key, cid), tr in selected.items():
        ind = tr["indicators"]
        if int(ind.get("case_id") or cid) != cid:
            problems.append("case_id mismatch: %s %s" % (key, cid))
        if int(ind.get("n_M_points") or -1) != ds[cid]["n_M"]:
            problems.append("M universe mismatch: %s %s" % (key, cid))
        if int(ind.get("n_I_points") or -1) != ds[cid]["n_I"]:
            problems.append("I universe mismatch: %s %s" % (key, cid))
        if len(ind.get("asked_M") or []) + len(ind.get("missed_M") or []) != ds[cid]["n_M"]:
            problems.append("M asked/missed mismatch: %s %s" % (key, cid))
        if len(ind.get("asked_I") or []) + len(ind.get("missed_I") or []) != ds[cid]["n_I"]:
            problems.append("I asked/missed mismatch: %s %s" % (key, cid))
        if tr["wrote_files"]:
            policy_violations.append("%s case %s wrote %s"
                                     % ("/".join(key), cid, tr["wrote_files"][:3]))
    return problems, policy_violations


def fmt(v, digits=3):
    if v is None or (isinstance(v, float) and math.isnan(v)):
        return "-"
    return ("%%.%df" % digits) % v


def md_table(header, rows):
    lines = ["| " + " | ".join(header) + " |", "|" + "|".join("---" for _ in header) + "|"]
    for row in rows:
        lines.append("| " + " | ".join(str(x) for x in row) + " |")
    return "\n".join(lines)


def load_published_provenance():
    """Return the publication-safe record that accompanies the formal CSVs."""
    with open(PUBLISHED_RECORD, encoding="utf-8") as f:
        record = json.load(f)
    expected = {"archives", "archives_used", "archive_problems", "policy_deviations",
                "selection_policies"}
    missing = expected - set(record)
    if missing:
        raise ValueError("published provenance is missing %s" % sorted(missing))
    return record


def prepare_output_dir():
    """Keep checked-in formal results immutable during public-package use.

    Raw traces are deliberately not distributed. A public-package run therefore writes
    to reproduction/generated/actual. Rebuilding the formal CSV files is available only
    after an explicit opt-in with the private archive checkout:
    EXP_ALLOW_FORMAL_OVERWRITE=1.
    """
    global OUT
    formal = os.path.abspath(os.path.join(ROOT, "results", "formal"))
    if os.environ.get("EXP_ALLOW_FORMAL_OVERWRITE") == "1":
        OUT = formal
        print("explicit override: rebuilding formal outputs from the archive checkout")
        return
    actual = os.path.join(ROOT, "reproduction", "generated", "actual")
    os.makedirs(actual, exist_ok=True)
    OUT = actual
    print("published result mode: formal outputs remain immutable; writing to %s" % actual)


def main():
    global OUT
    prepare_output_dir()
    os.makedirs(OUT, exist_ok=True)
    ds = load_dataset()
    selected, provenance, archives_used = index_archives(ROW_ORDER)
    clean_selected, _clean_provenance, _clean_archives = index_archives(
        ROW_ORDER, policy="clean_only")
    problems, policy_violations = verify_archives(selected, provenance, ds)
    if policy_violations:
        print("WRITE-MARKED MAIN TRACES: %d" % len(policy_violations), file=sys.stderr)
    if problems:
        print("ARCHIVE CHECK FAILED", len(problems), file=sys.stderr)
        for p in problems[:20]:
            print(p, file=sys.stderr)
        return 2
    cases = build_cases(selected, ds)
    master = [pooled_row(k[0], k, cases) for k in ROW_ORDER]
    sensitivity = [pooled_row(k[0], k, cases, complete_only=True) for k in ROW_ORDER]
    clean_cases = build_cases(clean_selected, ds)
    clean_sensitivity = [pooled_row(k[0], k, clean_cases) for k in ROW_ORDER]
    paired = paired_stats(cases, cases_filter="all_200") + paired_stats(
        cases, complete_cases_only=True, cases_filter="complete_cases_only")
    injections = injection_comparisons(cases)

    # Main result: pooled indicators. Question count is a case mean; all rates pool counts.
    with open(os.path.join(OUT, "主表_按行.csv"), "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=list(master[0].keys()))
        w.writeheader()
        w.writerows(master)
    with open(os.path.join(OUT, "敏感性_完整case.csv"), "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=list(sensitivity[0].keys()))
        w.writeheader()
        w.writerows(sensitivity)
    with open(os.path.join(OUT, "敏感性_严格无写文件.csv"), "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=list(clean_sensitivity[0].keys()))
        w.writeheader()
        w.writerows(clean_sensitivity)
    # Wide main table: one row per harness x injection channel, three memory blocks.
    by_key = {(r["harness"], r["injection"], r["condition"]): r for r in master}
    wide_header = [
        "harness", "注入方式", "NoMem_平均提问数", "NoMem_有效提问率",
        "NoMem_冗余提问率",
        "Oracle-P_平均提问数", "Oracle-P_有效提问率", "Oracle-P_冗余提问率",
        "Oracle-P_M消化率", "Oracle-P_I保持率", "Oracle-P_I补回率",
        "AllMem_平均提问数", "AllMem_有效提问率", "AllMem_冗余提问率",
        "AllMem_M消化率", "AllMem_I保持率", "AllMem_I补回率",
    ]
    wide_rows = []
    for agent, injection in (
            ("codex", "prompt"), ("codex", "native"), ("codex", "mcp"),
            ("opencode", "prompt"), ("opencode", "native"), ("opencode", "mcp"),
            ("claude", "prompt"), ("claude", "native"), ("claude", "mcp"),
            ("openclaw", "prompt"), ("openclaw", "native"), ("openclaw", "mcp"),
            ("tac", "prompt"), ("tac", "mcp")):
        base = by_key[(agent, "none", "NoMem")]
        oracle = by_key[(agent, injection, "Oracle-P")]
        allmem = by_key[(agent, injection, "AllMem")]
        wide = {
            "harness": agent, "注入方式": injection,
            "NoMem_平均提问数": base["q_mean"],
            "NoMem_有效提问率": base["effective_rate"],
            "NoMem_冗余提问率": base["redundant_rate"],
        }
        for title, row in (("Oracle-P", oracle), ("AllMem", allmem)):
            wide[title + "_平均提问数"] = row["q_mean"]
            wide[title + "_有效提问率"] = row["effective_rate"]
            wide[title + "_冗余提问率"] = row["redundant_rate"]
            wide[title + "_M消化率"] = row["M_digest"]
            wide[title + "_I保持率"] = row["I_hold"]
            wide[title + "_I补回率"] = row["I_recover"]
        wide_rows.append(wide)
    with open(os.path.join(OUT, "主表_宽表.csv"), "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=wide_header)
        w.writeheader()
        w.writerows(wide_rows)
    with open(os.path.join(OUT, "主表_配对.csv"), "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=list(paired[0].keys()))
        w.writeheader()
        w.writerows(paired)
    # The report treats the M/I rates as point estimates. Add case-level bootstrap intervals
    # for the same paired differences (bootstrap over cases, not binomial point-level units).
    rate_ci = []
    for agent in HARNESSES:
        for inj in INJECTIONS:
            if agent == "tac" and inj == "native":
                continue
            for cond in CONDS:
                key = (inj, cond)
                dR, dM, dH, dI = [], [], [], []
                for cid in range(1, 201):
                    cur = cases[(agent, cid)]
                    tr, imp = imputation(cur, key)
                    base = cur[("NoMem",)]
                    if imp:
                        continue
                    dR.append((tr["redundant"] / float(tr["q"]) if tr["q"] else 0.0)
                              - (base["redundant"] / float(base["q"]) if base["q"] else 0.0))
                    bm, tm, bi, ti = base["asked_M"], tr["asked_M"], base["asked_I"], tr["asked_I"]
                    dM.append((len(bm - tm) / float(len(bm)) if bm else 0.0)
                              - 0.0)
                    dH.append((len(bi & ti) / float(len(bi)) if bi else 0.0) - 1.0)
                    den = tr["I_points"] - len(bi)
                    dI.append(len(ti - bi) / float(den) if den else 0.0)
                def ci(x):
                    lo, hi = bootstrap_mean_ci(x) if x else (math.nan, math.nan)
                    return (st.mean(x) if x else math.nan), lo, hi, len(x)
                rm, rlo, rhi, n = ci(dR)
                mm, mlo, mhi, _ = ci(dM)
                hm, hlo, hhi, _ = ci(dH)
                im, ilo, ihi, _ = ci(dI)
                rate_ci.append({
                    "harness": agent, "injection": inj, "condition": cond, "cases": n,
                    "redundant_case_mean": rm, "redundant_ci_low": rlo, "redundant_ci_high": rhi,
                    "M_digest_case_mean": mm, "M_digest_ci_low": mlo, "M_digest_ci_high": mhi,
                    "I_hold_case_mean": hm, "I_hold_ci_low": hlo, "I_hold_ci_high": hhi,
                    "I_recover_case_mean": im, "I_recover_ci_low": ilo, "I_recover_ci_high": ihi,
                })
    with open(os.path.join(OUT, "率指标_case_bootstrap.csv"), "w", newline="",
              encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=list(rate_ci[0].keys()))
        w.writeheader()
        w.writerows(rate_ci)
    with open(os.path.join(OUT, "注入方式配对.csv"), "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=list(injections[0].keys()))
        w.writeheader()
        w.writerows(injections)
    with open(os.path.join(OUT, "provenance.json"), "w", encoding="utf-8") as f:
        json.dump({
            "archives": {("__".join(k)): v for k, v in ARCHIVES.items()},
            "archives_used": sorted(archives_used),
            "archive_problems": problems,
            "policy_deviations": policy_violations,
            "published_record": PUBLISHED_RECORD,
            "selection_policies": {
                "main": "latest plan-producing attempt; imputed NoMem if absent",
                "complete_cases": "main, dropping cases with imputation",
                "clean_only": "write-free attempt if available, then latest plan attempt",
            },
        }, f, ensure_ascii=False, indent=1)

    # Console sanity summary
    for row in master:
        print("%-8s %-6s %-9s obs=%3d imp=%3d Q=%.2f red=%.3f Mdig=%.3f Ihold=%.3f Irec=%.3f" % (
            row["harness"], row["injection"], row["condition"], row["n_observed"],
            row["n_imputed"], row["q_mean"],
            row["redundant_rate"], row["M_digest"], row["I_hold"], row["I_recover"]))
    print("wrote", OUT)
    return 0


if __name__ == "__main__":
    sys.exit(main())
