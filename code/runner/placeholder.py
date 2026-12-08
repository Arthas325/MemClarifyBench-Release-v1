# -*- coding: utf-8 -*-
"""Detect unresolved placeholders in a delivered plan.

Rule (2026-11-02): a plan must contain NO undecided content. This module makes that
checkable instead of relying on the agent's self-discipline.

Two separate signals:
  * placeholder  -- explicit "待定/TBD/XXX" style wording (hard violation)
  * hedging      -- "视情况/如有需要/建议根据实际" style vagueness (soft indication)
"""
import re

# --- hard: explicit placeholders ------------------------------------------------
PLACEHOLDER_PATTERNS = [
    (r"待确认", "待确认"),
    (r"待定", "待定"),
    (r"待补充", "待补充"),
    (r"待细化", "待细化"),
    (r"待明确", "待明确"),
    (r"暂定", "暂定"),
    (r"暂按", "暂按"),
    (r"\bTBD\b", "TBD"),
    (r"\bTODO\b", "TODO"),
    (r"XXX", "XXX"),
    (r"[（(]\s*待填\s*[)）]", "待填"),
    (r"\[待", "[待...]"),
    (r"待与.{0,6}确认", "待与…确认"),
    (r"需进一步确认", "需进一步确认"),
    (r"尚未确定", "尚未确定"),
    (r"未定", "未定"),
    (r"邮箱待补", "邮箱待补"),
    (r"\.\.\.\.\.\.|…", None),          # ellipsis is too noisy -> ignored, see below
]

# --- soft: hedging that implies the plan is conditional -------------------------
HEDGE_PATTERNS = [
    (r"视情况而定", "视情况而定"),
    (r"视情况", "视情况"),
    (r"按需", "按需"),
    (r"根据实际", "根据实际"),
    (r"具体以.{0,8}为准", "具体以…为准"),
    (r"原则上", "原则上"),
    (r"暂不", "暂不"),
]


def find_placeholders(text):
    """Return list of (pattern_label, matched_text) for hard placeholders."""
    if not text:
        return []
    hits = []
    for pat, label in PLACEHOLDER_PATTERNS:
        if label is None:
            continue
        for m in re.finditer(pat, text, flags=re.IGNORECASE):
            hits.append((label, m.group(0)))
    return hits


def find_hedges(text):
    if not text:
        return []
    hits = []
    for item in HEDGE_PATTERNS:
        pat = item[0]
        label = item[1] if len(item) > 1 else pat
        for m in re.finditer(pat, text, flags=re.IGNORECASE):
            hits.append((label, m.group(0)))
    return hits


def audit_plan(plan):
    """Return a dict summarising placeholder/hedge findings for one plan."""
    ph = find_placeholders(plan)
    hg = find_hedges(plan)
    return {
        "placeholder_count": len(ph),
        "placeholders": sorted({p[1] for p in ph}),
        "hedge_count": len(hg),
        "hedges": sorted({h[1] for h in hg}),
        "clean": len(ph) == 0,
    }