# -*- coding: utf-8 -*-
"""Score finished traces without rerunning any agent turn.

    python run.py runner.evaluate_traces --traces "reproduction/work/runs/*.json"
    python run.py runner.evaluate_traces --bundle reproduction/work/runstore/<run_id>

The output is one JSON object per case and condition under
reproduction/work/scores/. The saved transcript and final plan are read-only inputs;
only the LLM point match, coverage fields, and indicators are rebuilt. Router decisions
come from the original trace or the on-disk cache. A question with neither is explicitly
marked `replay_unavailable`; its original simulated answer is never reconstructed.
"""
import argparse
import json
import time
from pathlib import Path

from .config import EXP_ROOT


def trace_files(patterns):
    paths = []
    for pattern in patterns:
        path = Path(pattern).expanduser()
        root = path.parent if path.is_absolute() else Path(".")
        paths.extend(p for p in root.glob(path.name)
                     if p.is_file() and p.suffix.lower() == ".json")
    return sorted(set(p.resolve() for p in paths))


def bundle_traces(bundle):
    """Load a runstore case bundle without any dependence on its original path."""
    root = Path(bundle)
    manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
    traces = []
    for case_file in sorted((root / "cases").glob("case_*.json")):
        by_condition = json.loads(case_file.read_text(encoding="utf-8"))
        for condition, trace in sorted(by_condition.items()):
            if isinstance(trace, dict) and trace.get("turns"):
                traces.append(dict(trace, _bundle_case=str(case_file),
                                   _bundle_condition=condition))
    if not traces:
        raise SystemExit("no traces in %s; source traces=%d" % (root, len(manifest.get(
            "source_traces") or [])))
    return traces


def direct_traces(paths):
    traces = []
    for path in paths:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        if isinstance(data, dict) and data.get("turns"):
            traces.append(dict(data, _bundle_case=str(path)))
        elif isinstance(data, dict):
            for condition in sorted(k for k, v in data.items() if isinstance(v, dict)):
                trace = data[condition]
                if trace.get("turns"):
                    traces.append(dict(trace, _bundle_case=str(path),
                                       _bundle_condition=condition))
    return traces


def score(records, matcher="llm"):
    from .run_case import replay_trace

    out = []
    for trace in records:
        replay = replay_trace(trace, matcher=matcher)
        replay["matcher_requested"] = matcher
        replay["scored_at"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")
        out.append(replay)
    return out


def summarize(records):
    """Pool question and point counts; do not average per-run rates."""
    by_condition = {}
    for trace in records:
        key = trace.get("condition")
        acc = by_condition.setdefault(key, {
            "runs": 0, "plans": 0, "questions": 0, "plan_level": 0, "detail_level": 0,
            "redundant": 0, "M_asked": 0, "M_points": 0, "I_asked": 0, "I_points": 0})
        ind = trace.get("indicators") or {}
        acc["runs"] += 1
        acc["plans"] += int(bool(ind.get("plan_produced")))
        acc["questions"] += int(ind.get("n_questions") or 0)
        acc["plan_level"] += int((ind.get("answer_buckets") or {}).get("plan_level") or 0)
        acc["detail_level"] += int((ind.get("answer_buckets") or {}).get("detail_level") or 0)
        acc["redundant"] += int(ind.get("n_redundant") or 0)
        acc["M_asked"] += len(ind.get("asked_M") or [])
        acc["M_points"] += int(ind.get("n_M_points") or 0)
        acc["I_asked"] += len(ind.get("asked_I") or [])
        acc["I_points"] += int(ind.get("n_I_points") or 0)
    rows = []
    for condition, acc in sorted(by_condition.items()):
        def rate(n, d):
            return round(float(n) / d, 3) if d else None
        rows.append({
            "condition": condition,
            "runs": acc["runs"],
            "plan_rate": rate(acc["plans"], acc["runs"]),
            "questions_per_run": round(float(acc["questions"]) / acc["runs"], 2)
            if acc["runs"] else None,
            "effective_ask_rate": rate(acc["plan_level"], acc["questions"]),
            "too_fine_rate": rate(acc["detail_level"], acc["questions"]),
            "redundant_rate": rate(acc["redundant"], acc["questions"]),
            "M_coverage": rate(acc["M_asked"], acc["M_points"]),
            "I_coverage": rate(acc["I_asked"], acc["I_points"]),
        })
    return rows


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--traces", nargs="+", default=[])
    ap.add_argument("--bundle")
    ap.add_argument("--out", default=str(Path(EXP_ROOT) / "scores"))
    ap.add_argument("--name", default="scores_" + time.strftime("%Y%m%d-%H%M%S"))
    ap.add_argument("--matcher", default="llm", choices=["llm", "rule"])
    a = ap.parse_args()
    if not a.traces and not a.bundle:
        raise SystemExit("pass --traces PATTERN ... or --bundle DIR")
    records = (bundle_traces(a.bundle) if a.bundle else []) + (
        direct_traces(trace_files(a.traces)) if a.traces else [])
    if not records:
        raise SystemExit("no trace records found")
    records = score(records, matcher=a.matcher)

    out_dir = Path(a.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    by_condition = out_dir / (a.name + ".json")
    nested = {}
    for trace in records:
        nested.setdefault(str(trace["case_id"]), {})[str(trace["condition"])] = trace
    by_condition.write_text(json.dumps(nested, ensure_ascii=False, indent=1), encoding="utf-8")
    aggregate = out_dir / (a.name + "_aggregate.json")
    aggregate.write_text(json.dumps(summarize(records), ensure_ascii=False, indent=1),
                         encoding="utf-8")
    print("scored %d trace(s) -> %s" % (len(records), by_condition))
    print("%-10s %5s %6s %6s %6s %6s %7s %7s" % (
        "condition", "runs", "Q/run", "eff", "red", "fine", "M_cov", "I_cov"))
    for row in summarize(records):
        def fmt(x):
            return "-" if x is None else ("%.3f" % x if isinstance(x, float) else str(x))
        print("%-10s %5s %6s %6s %6s %6s %7s %7s" % (
            row["condition"], row["runs"], row["questions_per_run"],
            fmt(row["effective_ask_rate"]), fmt(row["redundant_rate"]),
            fmt(row["too_fine_rate"]), fmt(row["M_coverage"]), fmt(row["I_coverage"])))
    print("aggregate -> %s" % aggregate)


if __name__ == "__main__":
    main()
