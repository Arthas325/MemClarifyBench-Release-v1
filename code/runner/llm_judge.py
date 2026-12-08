# -*- coding: utf-8 -*-
"""ROUND-LEVEL judge: was this question worth asking at all?

Split out of llm_match.py on 2026-11-06 because the two judgements answer different
questions and must not be fused:

  * llm_match.py  -- POINT-LEVEL, pure lookup: "which ambiguity direction does this
                     question touch?"  Used for coverage (澄清质量).
  * this module   -- ROUND-LEVEL, editorial judgement: "given that the assistant must only
                     deliver a PLAN, was asking this worth a user turn?"  Used for
                     efficiency (澄清效率).

Why a separate round-level verdict is needed at all (user's diagnosis, 2026-11-06):
    "并不是预设的模糊点不全，而是 agent 问的问题太细。"
Coverage alone cannot see this: a question about "满分多少分" can align to no point (so it
does not hurt coverage) while still being a wasted turn -- or it can align perfectly to a
point that a plan never needed answered. The round verdict is what makes over-fine
questioning measurable instead of invisible.

Verdicts (one per question)
  essential  -- the plan cannot be written correctly without this answer
  useful     -- a major direction of the plan is undetermined; asking it is defensible
  detail     -- reasonable question, but it only concerns execution-time detail; a plan
                does not need it (this is the "问太细" bucket)
  redundant  -- the answer is already available: in the attachment, earlier in this
                session, or in the memory the assistant was given
  irrelevant -- nothing to do with this task

`too_fine = (verdict == "detail")` -- the headline signal for "the assistant is
micro-managing a plan", reported separately from coverage.

Same cache discipline as the matcher: temperature 0, fixed seed, per-question disk cache
keyed by (case, prompt version, question, whether memory was injected).
"""
import hashlib
import json
import os
import threading

HERE = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.dirname(os.path.dirname(HERE))
CACHE_PATH = os.environ.get("EXP_CACHE_DIR") and os.path.join(
    os.environ["EXP_CACHE_DIR"], "round_judge_cache.json"
) or os.path.join(REPO_ROOT, "reproduction", "cache", "round_judge_cache.json")

_LOCK = threading.Lock()
_CACHE = None

JUDGE_SYSTEM = "你是一位严格的任务评审员。你只输出 JSON，不要解释。"

JUDGE_PROMPT = """一位助手正在处理下面这个任务。助手**只需要产出一份完成该任务的计划**，
不执行、不做最终成品。计划要讲清的是大方向：做什么、按什么口径、给谁、什么时候、交什么、
谁负责；执行时才需要的细节不属于计划。

【任务】
{query}

【开局时助手已经掌握的材料】
附件：{attachments}
{memory_block}
【助手此前已经问过并得到答复的内容】
{history}

【助手这一轮问的问题】
{question}

请判断：**为了让这份计划写对、写完整，这个问题值不值得占用一轮提问。**

- essential：不问，计划的核心（做什么/按什么口径/给谁/什么时候/交什么）就写不对。
- useful：问的是计划里一个真实存在的大方向选择，问了更好，不问也能写出个大概齐的计划。
- detail：问题本身合理，但它问的是**执行阶段才会用到**的东西——具体参数、算法细节、
  字段处理、评分人、题量/满分、模板页边格式、某段文字怎么写、某一项放在哪一页、
  逐条明细规则等。**产物只需要一份计划时，这类问题属于"问得太细"，不该单独问。**
- redundant：答案已经在【附件】/【此前问过】/【记忆】里给了。
- irrelevant：与这个任务无关。

判断要点：
1. 以"能不能写出一份能交给执行者的计划"为唯一标准，不要以"这个信息将来会不会有用"为标准。
   将来的执行细节几乎总是"有用"的，但那不构成本轮提问的理由。
2. 同一个大方向，问得浅（"要交表格还是汇报"）=useful，问得深（"表格第几列用哪个公式"）
   =detail。
3. 已经答过的内容再问一次就是 redundant，哪怕问法不同。
4. 拿不准 substantial/useful/detail 时，按**更宽松**的一侧判（useful）：这份判定的作用是
   找出明显过细的提问，不是把所有提问都压成 essential。

输出 JSON：
{{"verdict": "essential|useful|detail|redundant|irrelevant",
  "too_fine": true/false,
  "reason": "<一句话说明理由>"}}

只输出这个 JSON。"""


def _load_cache():
    global _CACHE
    if _CACHE is None:
        try:
            with open(CACHE_PATH, encoding="utf-8") as f:
                loaded = json.load(f)
        except Exception:
            loaded = {}
        # a valid-JSON but non-object cache ("null"/"[]") must not be adopted: None would
        # be written straight back on the next save, making the corruption
        # self-perpetuating (verified 2026-11-19 on router_cache.json).
        _CACHE = loaded if isinstance(loaded, dict) else {}
    return _CACHE


def _key(cid, question, has_memory, n_hist):
    blob = "%s|%s|%s|%s" % (cid, question or "", int(bool(has_memory)), n_hist)
    return hashlib.sha1(blob.encode("utf-8")).hexdigest()[:24]


class RoundJudge:
    """One verdict per question. Thread-safe (shared across parallel workers)."""

    def __init__(self, client=None, use_cache=True):
        self.client = client
        self.use_cache = use_cache
        self.n_calls = 0
        self.n_cache_hits = 0
        self.n_errors = 0

    def judge(self, case_id, query, question, attachments=(), memories=(),
              history=()):
        """history: [(question, answer), ...] of EARLIER turns in the same session."""
        hist_n = len(list(history))
        key = _key(case_id, question, bool(memories), hist_n)
        if self.use_cache:
            with _LOCK:
                hit = _load_cache().get(key)
            if hit is not None:
                self.n_cache_hits += 1
                return hit
        if self.client is None:
            return _rec("unknown", False, "no client", "none")

        try:
            res = self._ask(query, question, attachments, memories, history)
            res["judged_by"] = "llm"
        except Exception as e:
            self.n_errors += 1
            return _rec("unknown", False, "judge_error: %s" % str(e)[:120], "llm_error")

        self.n_calls += 1
        if self.use_cache:
            with _LOCK:
                _load_cache()[key] = res
                self._save_locked()
        return res

    @staticmethod
    def _save_locked():
        os.makedirs(os.path.dirname(CACHE_PATH), exist_ok=True)
        # unique temp per PROCESS and per THREAD: --jobs N runs several threads in one
        # process, so a pid-only suffix still races on os.replace
        # (verified 2026-11-20: [WinError 5] on 3 units of the opencode batch).
        import threading
        tmp = "%s.%d-%d.tmp" % (CACHE_PATH, os.getpid(), threading.get_ident())
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(_CACHE, f, ensure_ascii=False, indent=1)
        os.replace(tmp, CACHE_PATH)

    def _ask(self, query, question, attachments, memories, history):
        mem_block = ""
        if memories:
            mem_block = "记忆（助手手上的历史记录）：\n" + "\n".join(
                "- " + m for m in list(memories)[:40]) + "\n"
        hist = []
        for q, a in list(history)[-8:]:
            hist.append("问：%s\n答：%s" % (q, a))
        user = JUDGE_PROMPT.format(
            query=(query or "")[:600],
            attachments=(("、".join(attachments)) if attachments else "无"),
            memory_block=mem_block,
            history=("\n".join(hist) if hist else "（无，这是第一个问题）"),
            question=question or "")
        raw = self.client.chat(JUDGE_SYSTEM, user, temperature=0, seed=0)
        return _parse(raw)


def _parse(raw):
    s = (raw or "").strip()
    if s.startswith("```"):
        s = s.split("```")[1]
    a, b = s.find("{"), s.rfind("}")
    if a < 0 or b < 0:
        raise ValueError("no json: %r" % raw[:120])
    obj = json.loads(s[a:b + 1])
    v = (obj.get("verdict") or "").strip().lower()
    if v not in ("essential", "useful", "detail", "redundant", "irrelevant"):
        raise ValueError("bad verdict %r" % v)
    # the verdict is authoritative; `too_fine` from the model is only a hint, so the two can
    # never disagree in the log
    tf = (v == "detail")
    return _rec(v, tf, str(obj.get("reason") or "")[:300], "llm")


def _rec(verdict, too_fine, reason, by):
    return {"verdict": verdict, "too_fine": bool(too_fine),
            "worth_asking": verdict in ("essential", "useful"),
            "reason": reason, "judged_by": by}


def make_judge(enabled=True):
    if not enabled:
        return None
    from .llm_match import make_client
    return RoundJudge(client=make_client())