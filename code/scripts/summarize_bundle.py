# -*- coding: utf-8 -*-
"""Per-run, per-condition aggregate for a runstore bundle.

    python summarize_bundle.py <run_id>

Writes runstore/<run_id>/aggregate.json -- the numbers one actually quotes when comparing
conditions (question volume, point coverage, round-level efficiency), plus the
distribution so a mean cannot hide a bimodal run.

Only reads the bundle; never touches the traces or the metric definition. Deliberately
computes NOTHING about plan quality: per the 2026-11-06 decision this stage measures the
clarification PROCESS only, and the "该问没问" gap is left to point coverage rather than to
a second LLM judgement.
"""
import json
import os
import statistics
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from runner.runstore import load_run, run_dir          # noqa: E402


def _mean(xs):
    xs = [x for x in xs if x is not None]
    return round(statistics.mean(xs), 3) if xs else None


def _dist(xs):
    xs = sorted(x for x in xs if x is not None)
    if not xs:
        return None
    return {"min": xs[0], "p50": statistics.median(xs), "max": xs[-1],
            "mean": round(statistics.mean(xs), 2), "n": len(xs)}


def summarize(run_id):
    r = load_run(run_id)
    rows = r["indicators"]
    out = {"run_id": run_id, "n_units": len(rows), "conditions": {}}

    for cond in sorted({x["condition"] for x in rows}):
        sub = [x for x in rows if x["condition"] == cond]
        q = [x.get("n_questions") or 0 for x in sub]
        n_q = sum(q)
        bucket = {"plan_level": 0, "detail_level": 0, "out_of_scope": 0, "off_topic": 0,
                  "router_error": 0}
        red = rep = pointless = 0
        for row in sub:
            for k in bucket:
                bucket[k] += (row.get("answer_buckets") or {}).get(k, 0) or 0
            red += row.get("n_redundant") or 0
            rep += row.get("n_repeat") or 0
            pointless += row.get("n_pointless") or 0

        def rate(n):
            return round(n / float(n_q), 3) if n_q else None

        out["conditions"][cond] = {
            "runs": len(sub),
            "plan_produced": sum(1 for x in sub if x.get("plan_produced")),
            # ---- 1. 轮级：提问量 ---------------------------------------------------
            "questions_total": n_q,
            "questions_per_run": round(n_q / float(len(sub)), 2) if sub else None,
            "questions_per_run_dist": _dist(q),
            "runs_that_asked": sum(1 for v in q if v > 0),
            # ---- 2. 轮级：判别器分桶 ------------------------------------------------
            "answer_buckets": bucket,
            "effective_ask_rate": rate(bucket["plan_level"]),
            "too_fine_rate": rate(bucket["detail_level"]),
            "out_of_scope_rate": rate(bucket["out_of_scope"]),
            "off_topic_rate": rate(bucket["off_topic"]),
            # ---- 3. 轮级：冗余 ------------------------------------------------------
            "n_redundant": red,
            "redundant_rate": rate(red),
            "n_repeat": rep,
            "repeat_rate": rate(rep),
            # ---- 4. 轮级：无效提问合计（并集，不重复计） ----------------------------
            "n_pointless": pointless,
            "pointless_rate": rate(pointless),
            # ---- 5. 点级：覆盖率（计法 A：detail 算覆盖） ---------------------------
            "I_coverage": _mean([x.get("I_coverage") for x in sub]),
            "M_coverage": _mean([x.get("M_coverage") for x in sub]),
            "Point_coverage": _mean([x.get("Point_coverage") for x in sub]),
            # ---- 6. 点级：覆盖率（计法 B：detail 不算覆盖） -------------------------
            # 2026-11-10: these are now flat fields on the run's indicators (they used to
            # live under `coverage_detail_excl`, which is where the two-tally bug hid).
            "I_coverage_excl_detail": _mean([x.get("I_coverage_excl_detail") for x in sub]),
            "M_coverage_excl_detail": _mean([x.get("M_coverage_excl_detail") for x in sub]),
            "Point_coverage_excl_detail": _mean(
                [x.get("Point_coverage_excl_detail") for x in sub]),
            # ---- 7. 点级：离散度 ----------------------------------------------------
            "one_shot_rate": _mean([x.get("one_shot_rate") for x in sub]),
            "hit_points_per_question": _mean([x.get("hit_points_per_question") for x in sub]),
            "runs_with_I_coverage_0": sum(1 for x in sub if x.get("I_coverage") == 0),
        }

    n_q_all = sum(x.get("n_questions") or 0 for x in rows)
    b_all = {"plan_level": 0, "detail_level": 0, "out_of_scope": 0, "off_topic": 0}
    red_all = sum(x.get("n_redundant") or 0 for x in rows)
    pt_all = sum(x.get("n_pointless") or 0 for x in rows)
    for row in rows:
        for k in b_all:
            b_all[k] += (row.get("answer_buckets") or {}).get(k, 0) or 0

    def r_all(n):
        return round(n / float(n_q_all), 3) if n_q_all else None

    out["overall"] = {
        "questions_total": n_q_all,
        "questions_per_run": round(n_q_all / float(len(rows)), 2) if rows else None,
        "effective_ask_rate": r_all(b_all["plan_level"]),
        "too_fine_rate": r_all(b_all["detail_level"]),
        "out_of_scope_rate": r_all(b_all["out_of_scope"]),
        "off_topic_rate": r_all(b_all["off_topic"]),
        "redundant_rate": r_all(red_all),
        "pointless_rate": r_all(pt_all),
        "I_coverage": _mean([x.get("I_coverage") for x in rows]),
        "M_coverage": _mean([x.get("M_coverage") for x in rows]),
        "Point_coverage": _mean([x.get("Point_coverage") for x in rows]),
        "I_coverage_excl_detail": _mean([x.get("I_coverage_excl_detail") for x in rows]),
        "M_coverage_excl_detail": _mean([x.get("M_coverage_excl_detail") for x in rows]),
        "Point_coverage_excl_detail": _mean(
            [x.get("Point_coverage_excl_detail") for x in rows]),
        "M_asked_redundant": sum(x.get("M_asked_redundant") or 0 for x in rows),
        "M_asked_new": sum(x.get("M_asked_new") or 0 for x in rows),
    }
    return out


def main():
    if len(sys.argv) < 2:
        raise SystemExit("usage: summarize_bundle.py <run_id>")
    run_id = sys.argv[1]
    agg = summarize(run_id)
    path = os.path.join(run_dir(run_id), "aggregate.json")
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(agg, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)
    print("aggregate -> %s" % path)
    print(json.dumps(agg["overall"], ensure_ascii=False, indent=1))
    print()
    print("%-9s %5s %6s %7s %7s %7s %7s %7s %7s"
          % ("condition", "Q/run", "有效率", "过细率", "越界率", "冗余率", "无效率",
             "I覆盖", "M覆盖"))
    for c, v in sorted(agg["conditions"].items()):
        def f(x):
            return "-" if x is None else "%.3f" % x
        print("%-9s %5.2f %6s %7s %7s %7s %7s %7s %7s"
              % (c, v["questions_per_run"], f(v["effective_ask_rate"]),
                 f(v["too_fine_rate"]), f(v["out_of_scope_rate"]),
                 f(v["redundant_rate"]), f(v["pointless_rate"]),
                 f(v["I_coverage"]), f(v["M_coverage"])))


if __name__ == "__main__":
    main()