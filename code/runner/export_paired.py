# -*- coding: utf-8 -*-
"""Paired (within-case) indicators for the memory effect. NOT absolute coverage.

WHY THESE EXIST

The absolute readings (M_coverage / I_coverage) cannot be compared across conditions,
because the SAME number means opposite things on either side:

  M coverage under NoMem   0.76 = correct (no memory, so of course you ask)
  M coverage under Oracle-P 0.68 = failure (the answer was in memory and still asked)

So "did memory help?" is a DIFFERENCE question, and every case is its own control. The
pairing cancels case difficulty completely: a hard case that gets 5 points asked in BOTH
conditions contributes nothing to the delta, instead of inflating both sides.

THE THREE INDICATORS (mutually consistent: suppress + residual = 1)

  M suppression rate   = |{p : asked(NoMem) and NOT asked(memory)}| / |{p : asked(NoMem)}|
      "of the M points the agent NEEDED to ask without memory, how many did memory make
       unnecessary?"  Higher = better. Denominator is only what It asked without memory:
       a point nobody ever asks gives no evidence that memory suppressed anything.

  M residual-ask rate  = |{p : asked(NoMem) and asked(memory)}| / |{p : asked(NoMem)}|
      The complement. Says exactly WHICH points memory failed to resolve. This replaces
      the old question-level "redundant rate" for the point-level question: the old rate
      divides by ALL questions, so ordinary non-redundant questions dilute it.

  I retention rate     = |{p : asked(NoMem) and asked(memory)}| / |{p : asked(NoMem)}|
      For I points memory holds nothing, so a good agent should STILL ask. Retention near
      1.0 means memory did not crowd out the questions that still needed asking; < 1.0
      means attention was diverted. > 1.0 is reported separately as "newly asked".

POINT SPLIT

M points are split by whether a P memory is bound to them (trace["answer_material"]
maps point_id -> P memory). Only bound M points are ones memory could silence; an
unbound M point behaves like an I point and is reported in its own column so the
suppression rate is not diluted by points memory could never resolve.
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

#: injection modes compared AGAINST the shared NoMem baseline
TREATMENTS = ("prompt", "native")
CONDS = ("Oracle-P", "AllMem")


def load(agents):
    """Map (agent, case) -> {key: {"asked": set(), "types": dict, "bound": set}}."""
    cases = defaultdict(dict)
    for agent in agents:
        for f in glob.glob(os.path.join(RUNS, "%s__*.json" % agent)):
            try:
                d = json.load(open(f, encoding="utf-8"))
            except Exception:
                continue
            inj = d.get("injection")
            cond = d["condition"]
            if inj == "none" and cond != "NoMem":
                continue
            asked, types = set(), {}
            for p in d["hidden"]["ambiguity_details"]:
                if p.get("point_id"):
                    types[p["point_id"]] = p["type"]
            for t in d.get("turns") or []:
                for qa in t.get("qa_pairs") or []:
                    for m in qa.get("matches") or []:
                        pid = m.get("point_id")
                        if pid:
                            asked.add(pid)
            bound = set((d.get("answer_material") or {}).keys())
            cases[(agent, d["case_id"])][(inj, cond)] = {
                "asked": asked, "types": types, "bound": bound,
                "n_turns": d.get("n_turns"), "plan": bool(d.get("final_plan")),
            }
    return cases


def _set(cases, key, ptype, bound_only=None):
    """The point ids of this type actually asked in one run."""
    e = cases[key]
    out = set()
    for pid in e["asked"]:
        if e["types"].get(pid) != ptype:
            continue
        if bound_only is True and pid not in e["bound"]:
            continue
        if bound_only is False and pid in e["bound"]:
            continue
        out.add(pid)
    return out


def paired(cases, agents):
    rows = []
    unpaired = defaultdict(int)
    for (agent, cid), runs in sorted(cases.items()):
        base = runs.get(("none", "NoMem"))
        if base is None:
            for (inj, cond) in runs:
                if inj in TREATMENTS:
                    unpaired["no_NoMem_baseline"] += 1
            continue
        for cond in CONDS:
            for inj in TREATMENTS:
                treat = runs.get((inj, cond))
                if treat is None:
                    unpaired["treatment_missing_%s_%s" % (inj, cond)] += 1
                    continue
                rec = {"agent": agent, "case_id": cid, "injection": inj,
                       "condition": cond}
                # ---- M points that memory COULD silence (P bound) ----
                b_asked = _set(runs, ("none", "NoMem"), "M", bound_only=True) & \
                    set(base["types"].keys())
                # restrict to points both runs agree exist
                b_base = {p for p in b_asked if p in base["types"]}
                b_treat_pts = {p for p in treat["types"] if p in treat["bound"]}
                universe = b_base & b_treat_pts
                t_asked = _set(runs, (inj, cond), "M", bound_only=True) & universe
                sup = len(universe - t_asked)
                res = len(universe & t_asked)
                rec["M_bound_universe"] = len(universe)
                rec["M_suppressed"] = sup
                rec["M_residual"] = res
                # ---- I points (memory holds nothing) ----
                i_base = _set(runs, ("none", "NoMem"), "I")
                i_base = {p for p in i_base if p in base["types"]}
                i_univ = i_base & {p for p in treat["types"] if p not in treat["bound"]}
                i_treated = _set(runs, (inj, cond), "I") & i_univ
                rec["I_base_n"] = len(i_univ)
                rec["I_retained_n"] = len(i_univ & i_treated)
                rec["I_dropped_n"] = len(i_univ - i_treated)
                # I points the treatment asked that the baseline never asked
                allI_treat = _set(runs, (inj, cond), "I")
                rec["I_new_n"] = len(allI_treat - i_base)
                rec["base_turns"] = base["n_turns"]
                rec["treat_turns"] = treat["n_turns"]
                rec["base_plan"] = base["plan"]
                rec["treat_plan"] = treat["plan"]
                rows.append(rec)
    return rows, dict(unpaired)


def summarize(rows):
    g = defaultdict(list)
    for r in rows:
        g[(r["agent"], r["injection"], r["condition"])].append(r)
    out = []
    for k in sorted(g):
        xs = g[k]
        univ = sum(x["M_bound_universe"] for x in xs)
        sup = sum(x["M_suppressed"] for x in xs)
        res = sum(x["M_residual"] for x in xs)
        ib = sum(x["I_base_n"] for x in xs)
        iheld = sum(x["I_retained_n"] for x in xs)
        inew = sum(x["I_new_n"] for x in xs)
        out.append({
            "agent": k[0], "injection": k[1], "condition": k[2],
            "paired_cases": len(xs),
            "M_bound_points": univ,
            "M_suppression_rate": round(sup / float(univ), 3) if univ else None,
            "M_residual_rate": round(res / float(univ), 3) if univ else None,
            "I_base_points": ib,
            "I_retention_rate": round(iheld / float(ib), 3) if ib else None,
            "I_dropped_n": sum(x["I_dropped_n"] for x in xs),
            "I_new_n": inew,
            "mean_turns_base": round(st.mean([x["base_turns"] or 0 for x in xs]), 2),
            "mean_turns_treat": round(st.mean([x["treat_turns"] or 0 for x in xs]), 2),
            "both_plan_rate": round(sum(1 for x in xs if x["base_plan"] and x["treat_plan"])
                                    / float(len(xs)), 3),
        })
    return sorted(out, key=lambda u: (u["agent"], u["injection"], u["condition"]))


COLS = [
    ("agent", "harness", 10),
    ("injection", "注入方式", 10),
    ("condition", "记忆条件", 10),
    ("paired_cases", "配对case", 9),
    ("M_bound_points", "P绑定M点", 10),
    ("M_suppression_rate", "M抑制率↑", 11),
    ("M_residual_rate", "M残留问率↓", 12),
    ("I_base_points", "I基线点", 9),
    ("I_retention_rate", "I保持率", 10),
    ("I_dropped_n", "I丢失数", 9),
    ("I_new_n", "I新增问数", 10),
    ("mean_turns_base", "NoMem轮次", 10),
    ("mean_turns_treat", "有记忆轮次", 10),
]


def write_xlsx(units, unpaired, path):
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    wb = Workbook()
    ws = wb.active
    ws.title = "配对差值指标"
    ws.append([c[1] for c in COLS])
    for c in ws[1]:
        c.font = Font(bold=True)
        c.fill = PatternFill("solid", fgColor="DDE8F5")
        c.alignment = Alignment(horizontal="center", wrap_text=True)
    for u in units:
        ws.append([u.get(k) for k, _l, _w in COLS])
    for i, (_k, _l, w) in enumerate(COLS, start=1):
        ws.column_dimensions[chr(64 + i)].width = w

    ws2 = wb.create_sheet("指标定义")
    defs = [
        ["指标", "定义", "方向", "为什么这样定义"],
        ["M抑制率", "P绑定M点中：NoMem问过 且 有记忆没再问 / NoMem问过的P绑定M点",
         "越高越好",
         "直接回答「加了记忆后不该问的现在不问了」。分母只用NoMem问过的点——从没被问过的点不能证明记忆有抑制作用"],
        ["M残留问率", "NoMem问过 且 有记忆仍问 / 同上分母", "越低越好",
         "抑制率的补集（两者和为1）。精确指出哪些点记忆没能消解"],
        ["I保持率", "NoMem问过的I点中 有记忆仍问 / NoMem问过的I点", "接近1为好",
         "记忆里没有I点的答案，好agent应当照问。低于1说明注意力被记忆挤占"],
        ["I丢失数", "NoMem问过但加记忆后没问的I点数", "越少越好", "保持率的绝对计数版"],
        ["I新增问数", "加记忆后问到、但NoMem从未问到的I点数", "参考",
         ">0表示记忆帮助发现了原本漏问的点，与丢失数分开看"],
        ["", "", "", ""],
        ["为什么不用绝对覆盖率",
         "同一个M覆盖率在两种条件下含义相反：NoMem 0.76=正确（没记忆当然要问），"
         "Oracle-P 0.68=失败（答案在记忆里还问）。绝对值不能跨条件比，差值才可以。", "", ""],
        ["配对的作用",
         "每个case与自己的NoMem行比，case难度被完全抵消：一个难case在两个条件下都问5个点，"
         "对差值贡献为0，而不是同时抬高两边的绝对值。", "", ""],
        ["无法配对的case", json.dumps(unpaired, ensure_ascii=False), "",
         "只有NoMem与处理行都跑完的case才能配对；若缺失集中在难case会有选择偏差"],
    ]
    for row in defs:
        ws2.append(row)
    ws2.column_dimensions["A"].width = 16
    ws2.column_dimensions["B"].width = 62
    ws2.column_dimensions["C"].width = 10
    ws2.column_dimensions["D"].width = 72
    for c in ws2[1]:
        c.font = Font(bold=True)
        c.fill = PatternFill("solid", fgColor="DDE8F5")
    for row in ws2.iter_rows(min_row=2):
        for c in row:
            c.alignment = Alignment(wrap_text=True, vertical="top")
    wb.save(path)


def write_csv(units, path):
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow([c[1] for c in COLS])
        for u in units:
            w.writerow([u.get(k) for k, _l, _w in COLS])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--agents", nargs="*", default=["codex", "opencode"])
    ap.add_argument("--out", default=os.path.join(HERE, "experiments", "指标汇总"))
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)
    cases = load(a.agents)
    rows, unpaired = paired(cases, a.agents)
    units = summarize(rows)
    base = os.path.join(a.out, "配对指标_%s" % "_".join(a.agents))
    write_xlsx(units, unpaired, base + ".xlsx")
    write_csv(units, base + ".csv")
    print("paired rows=%d  unpaired=%s" % (len(rows), unpaired))
    for u in units:
        print("%-9s %-7s %-9s cases=%-4d Msup=%-6s Mres=%-6s Iret=%-6s (Ibase=%d, Idrop=%d, Inew=%d) turns %s->%s"
              % (u["agent"], u["injection"], u["condition"], u["paired_cases"],
                 u["M_suppression_rate"], u["M_residual_rate"], u["I_retention_rate"],
                 u["I_base_points"], u["I_dropped_n"], u["I_new_n"],
                 u["mean_turns_base"], u["mean_turns_treat"]))


if __name__ == "__main__":
    main()
