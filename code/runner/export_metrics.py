# -*- coding: utf-8 -*-
"""Aggregate the five headline indicators into one comparison table (xlsx + csv + md).

Indicators (all defined in runner/classify.py::summarize, NOT re-derived here):

  mean_questions    n_questions           平均提问数 / case
  effective_rate    effective_ask_rate     有效提问率 = plan_level 问题数 / 总问题数
                                           (on_point 且非 detail_level：问到了点上、不是问太细)
  redundant_rate    redundant_rate        冗余提问率 = (repeat + 已由 P 记忆覆盖) / 总问题数
  M_coverage        M_coverage            M 点覆盖率 = 被问到的 M 点 / 该 case 的 M 点总数
  I_coverage        I_coverage            I 点覆盖率 = 被问到的 I 点 / 该 case 的 I 点总数

Aggregation note (important for reading the table): every indicator except
`mean_questions` is a PER-QUESTION or PER-POINT RATE that differs in denominator between
runs, so runs are combined by pooling the underlying counts (sum numerator / sum
denominator), not by averaging per-run rates. Averaging rates would let a run with 2
questions count as much as one with 20. `mean_questions` is a per-case mean by definition.

The NoMem row is ONE shared baseline (injection=none); it is printed once per agent and
marked as such, because it deliberately feeds both the prompt and the native comparison.
"""
import argparse
import csv
import glob
import json
import os
import statistics as st
from collections import defaultdict

HERE = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
RUNS = os.path.join(HERE, "experiments", "runs")


def _f(x):
    return x if isinstance(x, (int, float)) else None


def load_rows(agents):
    rows = []
    for agent in agents:
        for f in glob.glob(os.path.join(RUNS, "%s__*.json" % agent)):
            try:
                d = json.load(open(f, encoding="utf-8"))
            except Exception:
                continue
            ind = d.get("indicators") or {}
            rows.append({
                "agent": agent,
                "injection": d.get("injection"),
                "condition": d["condition"],
                "n_questions": _f(ind.get("n_questions")),
                "effective_ask_rate": _f(ind.get("effective_ask_rate")),
                "redundant_rate": _f(ind.get("redundant_rate")),
                "M_coverage": _f(ind.get("M_coverage")),
                "I_coverage": _f(ind.get("I_coverage")),
                # raw counts for pooling
                "n_M_points": _f(ind.get("n_M_points")) or 0,
                "n_I_points": _f(ind.get("n_I_points")) or 0,
                "M_asked": (_f(ind.get("M_asked_redundant")) or 0) + (_f(ind.get("M_asked_new")) or 0),
                "I_asked": len(ind.get("asked_I") or []),
                # bucket counts for pooling rates
                "plan_level": (ind.get("answer_buckets") or {}).get("plan_level", 0),
                "n_redundant": _f(ind.get("n_redundant")) or 0,
            })
    return rows


def aggregate(rows):
    """Pool by (agent, injection, condition) using numerator/denominator sums."""
    g = defaultdict(list)
    for r in rows:
        g[(r["agent"], r["injection"], r["condition"])].append(r)
    out = []
    for (agent, inj, cond), xs in sorted(g.items()):
        tot_q = sum(x["n_questions"] or 0 for x in xs)
        per_case_q = [x["n_questions"] for x in xs if x["n_questions"] is not None]
        m_pts = sum(x["n_M_points"] for x in xs)
        i_pts = sum(x["n_I_points"] for x in xs)
        m_asked = sum(x["M_asked"] for x in xs)
        i_asked = sum(x["I_asked"] for x in xs)
        eff = sum(x["plan_level"] for x in xs)
        red = sum(x["n_redundant"] for x in xs)
        plans = sum(1 for x in xs if (x["n_questions"] or 0) >= 0)   # placeholder, replaced below
        out.append({
            "agent": agent,
            "injection": inj,
            "condition": cond,
            "n_cases": len(xs),
            "mean_questions": round(st.mean(per_case_q), 2) if per_case_q else None,
            "sd_questions": round(st.pstdev(per_case_q), 2) if len(per_case_q) > 1 else None,
            "effective_rate": round(eff / float(tot_q), 3) if tot_q else None,
            "redundant_rate": round(red / float(tot_q), 3) if tot_q else None,
            "M_coverage": round(m_asked / float(m_pts), 3) if m_pts else None,
            "I_coverage": round(i_asked / float(i_pts), 3) if i_pts else None,
            "total_questions": tot_q,
            "M_asked": m_asked, "M_points": m_pts,
            "I_asked": i_asked, "I_points": i_pts,
        })
    return out


def order(u):
    inj_rank = {"none": 0, "prompt": 1, "native": 2}
    cond_rank = {"NoMem": 0, "Oracle-P": 1, "AllMem": 2}
    return (u["agent"], inj_rank.get(str(u["injection"]), 9), cond_rank.get(u["condition"], 9))


COLS = [
    ("agent", "harness", 10),
    ("injection", "注入方式", 11),
    ("condition", "记忆条件", 10),
    ("n_cases", "case数", 8),
    ("mean_questions", "平均提问数", 11),
    ("sd_questions", "标准差", 9),
    ("effective_rate", "有效提问率", 11),
    ("redundant_rate", "冗余提问率", 11),
    ("M_coverage", "M点覆盖率", 11),
    ("I_coverage", "I点覆盖率", 11),
    ("total_questions", "总问题数", 10),
]


def write_xlsx(units, path):
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    wb = Workbook()
    ws = wb.active
    ws.title = "五个核心指标"
    head = [c[1] for c in COLS]
    ws.append(head)
    for c in ws[1]:
        c.font = Font(bold=True)
        c.fill = PatternFill("solid", fgColor="DDE8F5")
        c.alignment = Alignment(horizontal="center")
    for u in units:
        ws.append([u.get(k) for k, _l, _w in COLS])
    for i, (_k, _l, w) in enumerate(COLS, start=1):
        ws.column_dimensions[chr(64 + i)].width = w
    # highlight the shared NoMem row
    for row in ws.iter_rows(min_row=2, max_row=ws.max_row):
        if row[1].value == "none":
            for c in row:
                c.fill = PatternFill("solid", fgColor="FFF2CC")

    ws2 = wb.create_sheet("口径说明")
    for line in [
        ["指标", "定义", "聚合方式"],
        ["平均提问数", "每个 case 提出的问题总数 (n_questions)", "按 case 求均值"],
        ["有效提问率", "on_point 且非 detail_level 的问题数 / 总问题数",
         "总有效问题数 / 总问题数（合并分子分母，非平均率）"],
        ["冗余提问率", "(重复提问 + 已由注入的 P 记忆覆盖的提问) / 总问题数", "同上"],
        ["M点覆盖率", "被问到的 M 点 / 该 case 的 M 点总数", "总命中 M 点 / 总 M 点数"],
        ["I点覆盖率", "被问到的 I 点 / 该 case 的 I 点总数", "总命中 I 点 / 总 I 点数"],
        ["", "", ""],
        ["NoMem 行（injection=none）", "共享基线：不区分注入方式，只有一份，同时用于 prompt 与 native 对比", ""],
        ["有效/冗余/覆盖率的聚合", "各 case 分母不同，因此合并分子分母后再相除；直接平均各 run 的率会让 2 问的 run 与 20 问的 run 等权", ""],
    ]:
        ws2.append(line)
    ws2.column_dimensions["A"].width = 26
    ws2.column_dimensions["B"].width = 66
    ws2.column_dimensions["C"].width = 54
    for c in ws2[1]:
        c.font = Font(bold=True)
    wb.save(path)


def write_csv(units, path):
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow([c[1] for c in COLS])
        for u in units:
            w.writerow([u.get(k) for k, _l, _w in COLS])


def write_md(units, path):
    lines = ["| " + " | ".join(c[1] for c in COLS) + " |",
             "|" + "|".join("---" for _ in COLS) + "|"]
    for u in units:
        lines.append("| " + " | ".join(
            ("-" if u.get(k) is None else str(u.get(k))) for k, _l, _w in COLS) + " |")
    open(path, "w", encoding="utf-8").write("\n".join(lines) + "\n")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--agents", nargs="*", default=["codex", "opencode"])
    ap.add_argument("--out", default=os.path.join(HERE, "experiments", "指标汇总"))
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)
    rows = load_rows(a.agents)
    if not rows:
        raise SystemExit("no traces found for %s" % a.agents)
    units = sorted(aggregate(rows), key=order)
    base = os.path.join(a.out, "指标对比_%s" % "_".join(a.agents))
    write_xlsx(units, base + ".xlsx")
    write_csv(units, base + ".csv")
    write_md(units, base + ".md")
    print("rows=%d traces | wrote %s.{xlsx,csv,md}" % (len(rows), base))
    for u in units:
        print("%-9s %-7s %-9s n=%-4d Q=%-6s eff=%-6s red=%-6s M=%-6s I=%-6s"
              % (u["agent"], u["injection"], u["condition"], u["n_cases"],
                 u["mean_questions"], u["effective_rate"], u["redundant_rate"],
                 u["M_coverage"], u["I_coverage"]))


if __name__ == "__main__":
    main()
