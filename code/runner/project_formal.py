# -*- coding: utf-8 -*-
"""Formal-experiment readiness matrix + time/cost projection.

Reads today's real batch summaries (experiments/batches/par_*.json) and reports, per
(agent, branch), how the validation actually performed: units, plans produced, C=2
delivery verification, and the serialised cost per unit.

Then projects the full run:
    cases        = 200
    NoMem branch = 3 units per case          (ONE shared baseline row per case)
    memory branch= 3 conditions x 2 injections = 6 units per case
    per agent    = (3 + 6) x 200 = 1800 units
    all agents   = 4 x 1800      = 7200 units

Wall-clock = serialised minutes / jobs. `--jobs` is bounded per harness by what the
validation showed to be safe (openclaw must stay on --local, claude is proxy-bound).
"""
import argparse
import glob
import json
import os
import statistics as st

HERE = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

#: harnesses in the formal experiment, and the --jobs each was validated at
AGENTS = ["codex", "opencode", "claude", "openclaw"]
#: safe parallelism per harness (from the validation runs, not guessed)
SAFE_JOBS = {"codex": 8, "opencode": 8, "claude": 3, "openclaw": 3}


def load_batches():
    rows = []
    for f in sorted(glob.glob(os.path.join(HERE, "experiments", "batches", "par_*.json"))):
        try:
            d = json.load(open(f, encoding="utf-8"))
        except Exception:
            continue
        n = len(d.get("rows") or [])
        j = d.get("jobs") or 1
        el = d.get("elapsed_min")
        if not n or not el:
            continue
        plans = sum(1 for r in d["rows"] if r.get("plan"))
        rows.append({
            "file": os.path.basename(f),
            "agent": d.get("agent"),
            "injection": d.get("injection"),
            "units": n, "plans": plans, "jobs": j, "elapsed": el,
            "serial": el * j / n,
        })
    return rows


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--jobs", type=int, nargs="*", default=None,
                    help="override safe jobs per harness (order: codex opencode claude openclaw)")
    a = ap.parse_args()
    jobs = SAFE_JOBS
    if a.jobs:
        jobs = dict(zip(AGENTS, a.jobs))

    rows = load_batches()
    out = []
    out.append("=== validation history (today) ===")
    out.append("%-18s %-9s %-7s %-6s %-6s %-6s %-8s %-9s"
               % ("batch", "agent", "inj", "units", "plans", "jobs", "elapsed", "ser/unit"))
    for r in rows[-14:]:
        out.append("%-18s %-9s %-7s %-6d %-6d %-6d %-8.1f %-9.1f"
                   % (r["file"][4:-5][:18], r["agent"], (r["injection"] or "")[:7],
                      r["units"], r["plans"], r["jobs"], r["elapsed"], r["serial"]))

    # per-harness serial cost, using the median of today's real runs
    cost = {}
    for agent in AGENTS:
        xs = [r["serial"] for r in rows if r["agent"] == agent]
        cost[agent] = st.median(xs) if xs else None

    out.append("")
    out.append("=== projected formal experiment ===")
    out.append("cases per agent: 200 | NoMem 3 units/case (shared baseline) + "
               "memory 3 cond x 2 injections = 6 units/case")
    per_agent_units = 200 * 9
    out.append("units per harness: %d | total: %d" % (per_agent_units,
                                                      per_agent_units * len(AGENTS)))
    out.append("")
    out.append("%-9s %-9s %-6s %-11s %-11s" %
               ("agent", "ser/unit", "jobs", "serial hours", "wall hours"))
    total_serial = 0.0
    total_wall = 0.0
    for agent in AGENTS:
        c = cost.get(agent)
        if c is None:
            out.append("%-9s %-9s %-6s %-11s %-11s" % (agent, "n/a", "-", "-", "-"))
            continue
        j = jobs[agent]
        serial = c * per_agent_units / 60.0
        wall = serial / j
        total_serial += serial
        total_wall += wall
        out.append("%-9s %-9.1f %-6d %-11.1f %-11.1f" % (agent, c, j, serial, wall))
    out.append("-" * 52)
    out.append("%-9s %-9s %-6s %-11.1f %-11.1f" %
               ("TOTAL", "", "", total_serial, total_wall))
    out.append("")
    out.append("wall-clock is if harnesses run SEQUENTIALLY; running two harnesses "
               "at once (e.g. codex+opencode) roughly halves it but contends on the proxy")
    out.append("estimated LLM calls (control plane): about 1 parse + 1 route + 1 judge "
               "per turn; ~%d turns expected" % (per_agent_units * 6 * len(AGENTS)))

    text = "\n".join(out)
    print(text)
    with open(os.path.join(HERE, "projection.txt"), "w", encoding="utf-8") as f:
        f.write(text + "\n")


if __name__ == "__main__":
    main()
