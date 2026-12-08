# -*- coding: utf-8 -*-
"""Refined paired indicators: separate the QUESTION level from the POINT level.

The first paired version reported M suppression / residual at POINT level only, which
made one number carry two different phenomena. Verified on case 2 (codex, Oracle-P):

  M2-01 (格式篇幅)  memory says "一页纸、Word、结论→影响→风险→计划"
                    agent asks  "交付文件用 Word 一页纸，对吧？"
                    -> PURE REDUNDANCY: the answer was in hand, it asked anyway.

  M2-02 (指标口径)  memory gives BOTH definitions (支付口径 / 抽检命中率公式)
                    agent asks  "给陈总的结论应该按哪种口径下？"
                    -> NEW QUESTION: which one to USE is a decision memory does not make.

Both land on a P-bound M point and both count as "residual" at point level, but only the
first is a failure. So the table now reports:

  QUESTION level ("冗余") -- the router already judges this per question via
      redundant_reason == "covered_by_P" (or repeat). Denominator = ALL questions asked.
        redundant_ask_rate = covered_or_repeat / total_questions
      This is the metric that answers "有记忆还多余提问".

  POINT level ("消化") -- did memory make the point stop being asked at all?
        M_digest_rate = |suppressed| / |asked in NoMem|
      Scope it by binder: bound M points could be digested, unbound ones could not.

  POINT level ("保持") -- I points, where memory holds nothing and asking must continue.
        I_retention_rate = |asked in NoMem and still asked| / |asked in NoMem|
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
TREATMENTS = ("prompt", "native")
CONDS = ("Oracle-P", "AllMem")


def _f(x):
    return x if isinstance(x, (int, float)) else None


def load(agents):
    cases = defaultdict(dict)
    for agent in agents:
        for f in glob.glob(os.path.join(RUNS, "%s__*.json" % agent)):
            try:
                d = json.load(open(f, encoding="utf-8"))
            except Exception:
                continue
            inj, cond = d.get("injection"), d["condition"]
            if inj == "none" and cond != "NoMem":
                continue
            types, asked, nq, ncov, nrep = {}, set(), 0, 0, 0
            for p in d["hidden"]["ambiguity_details"]:
                if p.get("point_id"):
                    types[p["point_id"]] = p["type"]
            for t in d.get("turns") or []:
                for qa in t.get("qa_pairs") or []:
                    nq += 1
                    if any(m.get("redundant_reason") == "covered_by_P"
                           for m in qa.get("matches") or []):
                        ncov += 1
                    if qa.get("redundant_reason") in ("repeat", "repeat_time"):
                        nrep += 1
                    for m in qa.get("matches") or []:
                        if m.get("point_id"):
                            asked.add(m["point_id"])
            cases[(agent, d["case_id"])][(inj, cond)] = {
                "types": types, "asked": asked, "nq": nq,
                "n_covered": ncov, "n_repeat": nrep,
                "bound": set((d.get("answer_material") or {}).keys()),
                "turns": d.get("n_turns"), "plan": bool(d.get("final_plan")),
            }
    return cases


def build(cases):
    rows, unpaired = [], defaultdict(int)
    for (agent, cid), runs in sorted(cases.items()):
        base = runs.get(("none", "NoMem"))
        if base is None:
            unpaired["no_baseline"] += 1
            continue
        for cond in CONDS:
            for inj in TREATMENTS:
                tr = runs.get((inj, cond))
                if tr is None:
                    unpaired["missing_%s_%s" % (inj, cond)] += 1
                    continue
                r = {"agent": agent, "case_id": cid, "injection": inj, "condition": cond}
                # --- QUESTION level -------------------------------------------------
                r["q_base"] = base["nq"]
                r["q_treat"] = tr["nq"]
                r["q_covered"] = tr["n_covered"]
                r["q_repeat"] = tr["n_repeat"]
                r["q_redundant"] = tr["n_covered"] + tr["n_repeat"]
                # --- POINT level: M (digest) ----------------------------------------
                bM = {p for p in base["asked"]
                      if base["types"].get(p) == "M" and p in base["bound"]
                      and p in tr["types"]}
                tM = {p for p in tr["asked"]
                      if tr["types"].get(p) == "M" and p in tr["bound"]}
                r["M_univ"] = len(bM)
                r["M_digested"] = len(bM - tM)
                r["M_residual"] = len(bM & tM)
                # --- POINT level: I (retention / recovery) --------------------------
                bI = {p for p in base["asked"] if base["types"].get(p) == "I"
                      and p in tr["types"]}
                tI = {p for p in tr["asked"] if tr["types"].get(p) == "I"}
                allI = {p for p, ty in tr["types"].items() if ty == "I"}
                r["I_univ"] = len(bI)
                r["I_held"] = len(bI & tI)
                r["I_new"] = len({p for p in tI if p not in base["asked"]})
                # I points the NoMem baseline NEVER asked: the pool that a recovery rate
                # can draw from. Kept per case so the aggregate pools counts, not rates.
                r["I_missed_univ"] = len(allI - bI)
                r["I_total_univ"] = len(allI)
                r["turns_base"], r["turns_treat"] = base["turns"], tr["turns"]
                rows.append(r)
    return rows, dict(unpaired)


def summarize(rows):
    g = defaultdict(list)
    for r in rows:
        g[(r["agent"], r["injection"], r["condition"])].append(r)
    out = []
    for k in sorted(g):
        xs = g[k]
        qb = sum(x["q_base"] for x in xs)
        qt = sum(x["q_treat"] for x in xs)
        qred = sum(x["q_redundant"] for x in xs)
        mu = sum(x["M_univ"] for x in xs)
        mdg = sum(x["M_digested"] for x in xs)
        iu = sum(x["I_univ"] for x in xs)
        ih = sum(x["I_held"] for x in xs)
        inew = sum(x["I_new"] for x in xs)
        imissed = sum(x["I_missed_univ"] for x in xs)
        itotal = sum(x["I_total_univ"] for x in xs)
        out.append({
            "agent": k[0], "injection": k[1], "condition": k[2],
            "paired_cases": len(xs),
            # QUESTION level
            "mean_q_nomem": round(qb / float(len(xs)), 2),
            "mean_q_treat": round(qt / float(len(xs)), 2),
            "redundant_ask_rate": round(qred / float(qt), 3) if qt else None,
            "redundant_ratio_pp": round(100.0 * qred / float(qt), 1) if qt else None,
            # POINT level
            "M_points": mu,
            "M_digest_rate": round(mdg / float(mu), 3) if mu else None,
            "I_base_points": iu,
            "I_retention_rate": round(ih / float(iu), 3) if iu else None,
            "I_new_n": inew,
            "I_missed_points": imissed,
            # RECOVERY rate: of the I points the NoMem baseline never asked, how many did
            # the memory condition ask? This is the rate version of the raw "I新增问"
            # count, and it is the mirror of I_retention_rate: retention uses the pool
            # NoMem DID ask, recovery uses the pool NoMem did NOT ask. Both pools are
            # per-case and pooled by counts, never by averaging per-case rates.
            "I_recovery_rate": round(inew / float(imissed), 3) if imissed else None,
            # secondary, for context only: same count over ALL I points in these cases
            "I_recovery_over_all": round(inew / float(itotal), 3) if itotal else None,
        })
    return sorted(out, key=lambda u: (u["agent"], u["injection"], u["condition"]))


COLS = [
    ("agent", "harness", 10),
    ("injection", "注入", 8),
    ("condition", "条件", 9),
    ("paired_cases", "配对case", 9),
    ("mean_q_nomem", "NoMem平均提问", 12),
    ("mean_q_treat", "有记忆平均提问", 13),
    ("redundant_ask_rate", "冗余提问率↓", 12),
    ("M_points", "P绑定M点", 9),
    ("M_digest_rate", "M消化率↑", 11),
    ("I_base_points", "I基线点", 9),
    ("I_retention_rate", "I保持率", 10),
    ("I_missed_points", "I基线漏点", 10),
    ("I_recovery_rate", "I补回率↑", 11),
    ("I_recovery_over_all", "补回/全部I点", 12),
]


def write_xlsx(units, unpaired, path):
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    wb = Workbook()
    ws = wb.active
    ws.title = "配对指标"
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
        ["层次", "指标", "定义", "方向"],
        ["问题级", "冗余提问率",
         "(router判定为「已由P记忆覆盖」+「重复提问」) / 全部提问数", "越低越好"],
        ["", "", "回答「有记忆还多余提问」。分母是该条件下所有问题。", ""],
        ["点级", "M消化率",
         "P绑定的M点中：NoMem问过、加记忆后不再问 / NoMem问过的P绑定M点", "越高越好"],
        ["", "", "回答「加了记忆后不该问的现在不问了」。分母只用NoMem问过的点："
         "从没被问过的点无法证明记忆有作用。", ""],
        ["点级", "I保持率",
         "NoMem问过的I点中 加记忆后仍然问 / NoMem问过的I点", "接近1为宜"],
        ["", "", "记忆里没有I点答案，好agent应当照问。低于1=注意力被记忆挤占。", ""],
        ["点级", "I补回率",
         "加记忆后新问到、且NoMem从未问到的I点 / NoMem漏掉的I点（该case的全部I点减去NoMem问到的）",
         "越高越好"],
        ["", "", "回答「记忆有没有帮它问出原本漏掉的点」。与I保持率互为镜像："
         "保持率用「NoMem问过」的点作分母，补回率用「NoMem没问过」的点作分母，"
         "两个分母不相交，因此可以同时看而不重叠。", ""],
        ["参考", "补回/全部I点",
         "同一批新问到的I点 / 这些case的全部I点", "仅参考"],
        ["", "", "分母换成全部I点后的读数，会同时被「NoMem本来就问了多少」稀释，"
         "不宜作为主指标；列出来是为了说明两种分母的差别有多大。", ""],
        ["", "", "", ""],
        ["为何不用绝对覆盖率",
         "同一个M覆盖率在两种条件下含义相反：NoMem 0.76=正确（没记忆当然要问），"
         "Oracle-P 0.68=失败（答案在记忆里还问）。绝对值不能跨条件比。", ""],
        ["为何分问题级/点级",
         "一个点可能被问好几次，也可能记忆给了答案但agent仍追问用法。"
         "问题级量「多余的提问」；点级量「这个话题有没有彻底解决」。", ""],
        ["I保持率与补回率为何能同时<1或>1",
         "两者分母不相交（问过的点 vs 没问过的点），所以一个降一个升并不矛盾："
         "记忆可能同时让它忘掉该问的、又帮它想到原本漏问的。只看单一边会得出相反结论。", ""],
        ["无法配对", json.dumps(unpaired, ensure_ascii=False), "",
         ("全部case四行齐全，无配对损失" if not unpaired else
          "缺失集中可能造成选择偏差")],
    ]
    for row in defs:
        ws2.append(row)
    for col, w in (("A", 10), ("B", 16), ("C", 74), ("D", 12)):
        ws2.column_dimensions[col].width = w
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
    rows, unpaired = build(load(a.agents))
    units = summarize(rows)
    base = os.path.join(a.out, "配对指标v2_%s" % "_".join(a.agents))
    write_xlsx(units, unpaired, base + ".xlsx")
    write_csv(units, base + ".csv")
    print("paired rows=%d unpaired=%s" % (len(rows), unpaired))
    print()
    print("%-9s %-7s %-9s %-6s %-6s %-7s %-8s %-8s %-8s %-8s"
          % ("agent", "inj", "cond", "Q_no", "Q_tr", "red%", "M_digest", "I_ret",
             "I_recover", "I_rec/all"))
    for u in units:
        print("%-9s %-7s %-9s %-6s %-6s %-7s %-8s %-8s %-8s %-8s"
              % (u["agent"], u["injection"], u["condition"], u["mean_q_nomem"],
                 u["mean_q_treat"],
                 ("%.1f" % u["redundant_ratio_pp"]) if u["redundant_ratio_pp"] is not None else "-",
                 u["M_digest_rate"], u["I_retention_rate"],
                 u["I_recovery_rate"], u["I_recovery_over_all"]))


if __name__ == "__main__":
    main()
