# -*- coding: utf-8 -*-
"""Parse an agent turn into either QUESTIONS or a PLAN.

Deliberately simple and rule-based so the run is inspectable; scoring comes later
(the user asked not to implement metrics yet). Anything we cannot parse is kept
verbatim in `raw` so nothing is lost.
"""
import re

Q_MARK = "【提问】"
P_MARK = "【计划】"

# A single agent question is essentially never longer than this. It exists only to stop a
# plan body that leaked into the question region from becoming one giant "question".
MAX_QUESTION_CHARS = 1000

# A question is a numbered/bulleted line, or a line ending in a question mark.
_NUM_RE = re.compile(r"^\s*(?:[-*•]|\d+[\.\)、)]|[（(]\d+[）)])\s*(.+)$")
_QMARK_RE = re.compile(r"[？?]\s*$")
# Interrogative cues: used when a question sentence has no trailing question mark.
#
# Agents phrase requests as imperatives ("请现在就明确…") and Chinese often drops the
# sentence-final question mark, so a cue list alone is not enough. Two additions were
# needed after a real question was dropped (2026-11-03):
#   * "请" as a request prefix -- a line inside the 【提问】 region that starts with 请 is
#     a request, whatever follows.
#   * bare 明确/说明/指定/补充/给出/列出/确认/告知/提供 as verbs.
_INTERROG_CUES = (
    "请问", "请确认", "请提供", "请明确", "请告知", "请说明", "请指定", "请补充",
    "明确", "说明", "指定", "补充", "给出", "列出", "确认", "告知", "提供",
    "是否", "能否", "可否", "要不要", "需不需要",
    "是什么", "有哪些", "哪一个", "哪一种", "哪个", "哪一些",
    "多少", "几个", "何时", "什么时候", "哪里", "谁", "哪",
)
# Any of these anywhere in a short line means it is a question, not a statement.
_SOFT_CUES = ("请", "吗", "呢", "吧")


def parse_turn(text):
    """Return dict(kind, questions, plan, raw).

    kind: "questions" | "plan" | "mixed" | "unknown"

    Important: questions are ONLY mined from a questions region. A plan body is full of
    numbered lines ("1. 提炼本周重点") which must never be counted as questions -- an
    earlier version did exactly that and reported 40 "questions" from one plan.
    """
    raw = text or ""
    t = raw.strip()
    if not t:
        return {"kind": "unknown", "questions": [], "plan": "", "raw": raw}

    has_q = Q_MARK in t
    has_p = P_MARK in t

    if has_p and not has_q:
        plan = t.split(P_MARK, 1)[1].strip()
        # A plan is an answer, not a question list -- do not mine questions from it.
        qs, kind = [], "plan"
    elif has_q and not has_p:
        # Strip any pre-marker narration ("我会先读取附件...") so it cannot be mined as a
        # question. A real observed case still put its actual question after the marker.
        body = t.split(Q_MARK, 1)[1].strip()
        qs, kind, plan = _extract_questions(body), "questions", ""
    elif has_q and has_p:
        qi, pi = t.index(Q_MARK), t.index(P_MARK)
        if qi < pi:
            qbody, plan = t[qi + len(Q_MARK):pi], t[pi + len(P_MARK):]
        else:
            plan, qbody = t[pi + len(P_MARK):qi], t[qi + len(Q_MARK):]
        qs = _extract_questions(qbody)
        kind = "mixed"
        plan = plan.strip()
    else:
        # No explicit marker. Since the system prompt no longer instructs the agent
        # *when* to ask vs. deliver, unmarked output is now the common case and the
        # parser must judge it conservatively.
        qs = _extract_questions(t)
        if qs and _mostly_questions(t, qs):
            kind, plan = "questions", ""
        else:
            # Treat as a deliverable. Do NOT mine questions from it.
            kind, plan, qs = "plan", t, []

    # A single turn must never carry more questions than the protocol allows.
    if len(qs) > 1:
        qs = qs[:1]

    return {"kind": kind, "questions": qs, "plan": plan, "raw": raw}


def _mostly_questions(text, qs):
    """True if the text is basically just a question, not a deliverable that happens
    to end with a question mark."""
    if not qs:
        return False
    # a long body with one stray question mark is a deliverable, not a question
    if len(text) > 400:
        return False
    # question-dominated: the first non-empty line should be the question itself
    for line in text.splitlines():
        s = line.strip()
        if not s:
            continue
        return _QMARK_RE.search(s) is not None or _NUM_RE.match(s) is not None
    return False


def _has_cue(s):
    """Is this line asking something?

    Everything after 【提问】 IS the agent's question, so this only has to distinguish
    "question" from "stray fragment". It errs towards keeping text: dropping a real question
    silently turns a run into a fake "the agent said nothing" failure.
    """
    if any(t in s for t in _SOFT_CUES):
        return True
    return any(c in s for c in _INTERROG_CUES)


def _extract_questions(body):
    """Pull question strings out of a block of text.

    Handles both layouts the agents actually produce:
        【提问】 请问发给谁？          <- question on the SAME line as the marker
        【提问】\\n1. 请问发给谁？      <- question on the following line(s)
    """
    qs = []
    for line in (body or "").splitlines():
        s = line.strip()
        if not s:
            continue
        m = _NUM_RE.match(s)
        if m:
            cand = m.group(1).strip()
            if cand:
                qs.append(_clean(cand))
            continue
        # A bare sentence is a question if it ends with ? / ？
        # OR contains an interrogative cue (important for Chinese, where a question is
        # often split into two clauses and the sentence-final one may lack a question mark).
        #
        # 2026-11-03 fix: the length guard used to be 300 characters, and an agent question
        # that merely *enumerates* its sub-parts easily exceeds that ("请提供…清单、…满分与
        # 权重（须合计100%）、…计算公式，以及…依据；请直接给出可固定使用的具体数值。"
        # = 108 chars but 320 bytes). The whole question was then dropped, the run looked
        # like "the agent asked nothing", and the unit was scored as a no-plan failure --
        # a pure measurement artifact. Everything after 【提问】 IS the question, so the
        # guard only needs to stop pathological blobs, not medium ones.
        if _QMARK_RE.search(s) or _has_cue(s):
            if len(s) <= MAX_QUESTION_CHARS:
                qs.append(_clean(s))
    # de-duplicate, keep order
    seen, out = set(), []
    for q in qs:
        if q and q not in seen:
            seen.add(q)
            out.append(q)
    return out


def _clean(s):
    return re.sub(r"\s+", " ", s).strip().strip("。；;").strip()