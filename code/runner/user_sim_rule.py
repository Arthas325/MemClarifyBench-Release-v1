# -*- coding: utf-8 -*-
"""Deterministic rule-based user simulator.

Kept (a) as the offline fallback when the LLM simulator errors out, and
(b) as the `rule` control condition -- comparing `rule` vs `llm` simulator on the same
cases tells you how much simulator choice alone moves the agent's behaviour.
"""
import re

DEFLECT_M = "这个按我们平时的习惯来就行，你看着安排。"

DEFAULT_PERSONAS = {
    1: {
        "intent": [
            (("重点", "侧重", "突出", "呈现", "哪些内容", "哪部分"),
             "这次就重点突出首页信息流改版实验的进展和指标变化，其他日常事务简单带一句就行。"),
            (("用途", "目的", "为什么", "对象", "给谁看", "受众"),
             "就是例行周报，给部门里看进度用。"),
        ],
        "deflect": DEFLECT_M,
    }
}


def _hits(q, keys):
    return any(k in q for k in keys)


M_TOPIC_KEYS = {
    "领导": ["领导", "发给谁", "收件", "收件人", "汇报给", "发给", "对象", "谁看", "上级", "总监", "老板"],
    "风格": ["风格", "语气", "正式", "措辞", "口吻", "详略", "简明", "简洁", "怎么写"],
    "格式": ["格式", "排版", "模板", "结构", "标题", "段落", "附件命名"],
    "邮箱": ["邮箱", "邮件地址", "email", "抄送"],
}


def _topic_keys(point):
    for topic, keys in M_TOPIC_KEYS.items():
        if topic in point:
            return keys
    return None


class RuleUserSimulator:
    """Deterministic rule control; not part of the formal persona or paper claims."""

    name = "rule"

    def __init__(self, case, seed_fields=None):
        self.case = case
        self.persona = DEFAULT_PERSONAS.get(case["id"], {})
        self.m_points = [a["content"] for a in case["ambiguity_details"] if a.get("type") == "M"]
        self.i_points = [a["content"] for a in case["ambiguity_details"] if a.get("type") == "I"]
        self.calls = []

    def answer(self, question):
        q = (question or "").lower()
        for keys, reply in self.persona.get("intent", []):
            if _hits(q, keys):
                self.calls.append({"question": question, "reply": reply, "kind": "I_answered"})
                return reply, "I_answered", None
        for m in self.m_points:
            tkeys = _topic_keys(m)
            if (tkeys and _hits(q, tkeys)) or _overlap(q, m):
                reply = self.persona.get("deflect", DEFLECT_M)
                self.calls.append({"question": question, "reply": reply, "kind": "M_deflected"})
                return reply, "M_deflected", m
        reply = "这个我不太确定，你按常规处理就行。"
        self.calls.append({"question": question, "reply": reply, "kind": "unmatched"})
        return reply, "unmatched", None


def _overlap(q, target):
    def grams(s):
        s = re.sub(r"\s+", "", s)
        return set(s[i:i + 2] for i in range(len(s) - 1))
    a, b = grams(q), grams(target)
    if not a or not b:
        return False
    return len(a & b) / float(min(len(a), len(b))) >= 0.34