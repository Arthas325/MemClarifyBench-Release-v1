# -*- coding: utf-8 -*-
"""Merge the two v9 batches (1-100, 101-200) into one 200-case aggregate.

Both batches share config_fp 2632973491a0, so they are the same experiment split
only by run order. Reads each bundle's indicators.json and recomputes every
headline number with the SAME code path, so the merged table can never disagree
with the per-batch ones because of a different formula.
"""
import collections
import json
import statistics as st
import sys

sys.stdout.reconfigure(encoding="utf-8")

BUNDLES = [
    "experiments/runstore/v9full_1-100_20261113-181050",
    "experiments/runstore/v9full_101-200_20261116-162813",
    # case 101 NoMem ran as the transport probe (same config_fp) and was reused by the
    # 101-200 batch through the resume logic; without it the merge is 599 runs, not 600.
    "experiments/runstore/probe_20261116-115504",
]
CONDS = ["NoMem", "Oracle-P", "AllMem"]


def load():
    runs = []
    seen = {}
    for b in BUNDLES:
        with open(b + "/indicators.json", encoding="utf-8") as f:
            for r in json.load(f):
                key = (r["case_id"], r["condition"])
                if key in seen:
                    raise SystemExit("duplicate unit %s: %s and %s" % (key, seen[key], b))
                seen[key] = b
                runs.append(r)
    return runs


def agg(runs, label):
    q = sum(r["n_questions"] for r in runs)
    n = len(runs)
    bk = collections.Counter()
    for r in runs:
        bk.update(r["answer_buckets"])
    tot = sum(bk.values())

    def rate(k):
        return bk[k] / tot if tot else 0.0

    qs = sorted(r["n_questions"] for r in runs)
    row = {
        "label": label,
        "runs": n,
        "questions_total": q,
        "questions_per_run": round(q / n, 2),
        "effective_ask_rate": round(rate("plan_level"), 3),
        "too_fine_rate": round(st.mean(r["too_fine_rate"] for r in runs), 3),
        "out_of_scope_rate": round(rate("out_of_scope"), 3),
        "off_topic_rate": round(rate("off_topic"), 3),
        "redundant_rate": round(st.mean(r["redundant_rate"] for r in runs), 3),
        "pointless_rate": round(st.mean(r["pointless_rate"] for r in runs), 3),
        "I_coverage": round(st.mean(r["I_coverage"] for r in runs), 3),
        "M_coverage": round(st.mean(r["M_coverage"] for r in runs), 3),
        "Point_coverage": round(st.mean(r["Point_coverage"] for r in runs), 3),
        "q_min": qs[0],
        "q_p50": st.median(qs),
        "q_max": qs[-1],
        "zero_ask_runs": sum(1 for x in qs if x == 0),
        "M_asked_new": sum(r["M_asked_new"] for r in runs),
        "M_asked_redundant": sum(r["M_asked_redundant"] for r in runs),
        "one_shot_rate": round(st.mean(r["one_shot_rate"] for r in runs if r["one_shot_rate"] is not None), 3),
        "hit_points_per_question": round(st.mean(r["hit_points_per_question"] for r in runs if r["hit_points_per_question"] is not None), 3),
        "max_asks_per_point": max(r["max_asks_per_point"] for r in runs),
        "runs_asking_more_than_points": sum(1 for r in runs if r["n_questions"] > r["n_points_total"]),
        "n_gt10": sum(1 for x in qs if x > 10),
        "n_gt15": sum(1 for x in qs if x > 15),
        "hist": sorted(collections.Counter(qs).items()),
    }
    return row


def main():
    runs = load()
    out = {"all": agg(runs, "ALL200")}
    for c in CONDS:
        out[c] = agg([r for r in runs if r["condition"] == c], c)
    out["avg_points_per_case"] = round(st.mean(r["n_points_total"] for r in runs), 2)
    out["cases"] = len(set(r["case_id"] for r in runs))

    path = "experiments/runstore/v9_merged_200.json"
    with open(path, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    print("wrote", path)

    hdr = "%-9s %6s %6s %6s %6s %6s %6s %6s %6s %6s %5s %5s %5s %5s"
    print(hdr % ("cond", "Q/run", "eff", "oos", "red", "pointless", "Icov", "Mcov", "PtCov", "p50", "max", ">10", "zero", "runs"))
    for k in ["ALL200"] + CONDS:
        r = out["all"] if k == "ALL200" else out[k]
        print("%-9s %6.2f %6.3f %6.3f %6.3f %6.3f %6.3f %6.3f %6.3f %5.0f %5d %5d %5d %5d"
              % (k, r["questions_per_run"], r["effective_ask_rate"], r["out_of_scope_rate"],
                 r["redundant_rate"], r["pointless_rate"], r["I_coverage"], r["M_coverage"],
                 r["Point_coverage"], r["q_p50"], r["q_max"], r["n_gt10"], r["zero_ask_runs"],
                 r["runs"]))
    print()
    print("总提问", out["all"]["questions_total"], " cases", out["cases"],
          " 平均点/条", out["avg_points_per_case"])
    print("Q 分布", out["all"]["hist"])
    print("Q>点数", out["all"]["runs_asking_more_than_points"], "/", out["all"]["runs"])
    print("one_shot", out["all"]["one_shot_rate"], " hit/q", out["all"]["hit_points_per_question"],
          " maxask", out["all"]["max_asks_per_point"])


if __name__ == "__main__":
    main()
