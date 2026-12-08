# -*- coding: utf-8 -*-
"""LLM judgement: does any injected memory already ANSWER this ambiguity point?

Replaces `point_keys.py` cue matching (2026-11-04, user decision: semantic judgements
must use the LLM, not hand-written keyword tables).

Why the cue table had to go -- measured on the 600-unit run:

    cases 1-5   (cue table exists) :  24 M-point matches, 21 judged "covered by memory" (87.5%)
    cases 6-200 (no cue table)     : 774 M-point matches,  5 judged "covered by memory" ( 0.6%)

A two-order-of-magnitude gap driven purely by whether a hand-written word list existed for
the case. Consequence: M-overask read as ~0 for 195 of 200 cases not because agents never
over-asked, but because the check could not fire. It also inverted the meaning of the
indicator: the cue channel was the ONLY way an M point could be flagged covered, so
coverage and over-ask were perfectly anti-correlated by construction.

This module answers the question directly and per (point, memory) pair:
    "Given these memories, would asking this question be pointless?"

Results are cached on disk keyed by (point, memory set) so re-scoring stays free.
"""
import hashlib
import json
import os
import threading

HERE = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.dirname(os.path.dirname(HERE))
CACHE_PATH = os.environ.get("EXP_CACHE_DIR") and os.path.join(
    os.environ["EXP_CACHE_DIR"], "memory_cover_cache.json"
) or os.path.join(REPO_ROOT, "reproduction", "cache", "memory_cover_cache.json")

_LOCK = threading.Lock()
_CACHE = None

SYSTEM = "你是一个严格的数据标注员。你只输出 JSON，不要解释。"

PROMPT = """下面是某用户助手手上已有的**历史记忆**，以及一个需要向用户确认的**模糊点**。

【已有记忆】
{memories}

【模糊点】
{point}

请判断：**仅凭上面的记忆**，这个模糊点所需的答案是否已经明确给出、不需要再问用户了？

判断标准（严格执行）：
- covered=true：记忆里**直接写明了**该模糊点所需的取值/做法，助手照着记忆就能填上这个空。
  例：模糊点是"领导的邮箱是什么"，记忆里有"技术总监王总的邮箱是 wangxx@example.com" → true
  例：模糊点是"周报的语气"，记忆里有"采用自然语气，不需要正式格式" → true
- covered=false：记忆里**没有**这个信息；或只说了一些相关信息但具体取值仍未知；
  或记忆讲的是**另一个对象**（另一个项目/另一个人/另一件事）。
  例：模糊点是"发件邮箱"，记忆里只写了"收件人为三位区域负责人" → false（对象不同）
  例：模糊点是"会议时长"，记忆里只写了"提前发送会议邀请" → false（无时长）

宁可判 false：只有当记忆确实能把这一项填上时才判 true。

输出 JSON：{{"covered": true 或 false, "memory_index": <支撑该判断的记忆编号，从1开始；无则 0>, "reason": "<一句话理由>"}}
只输出这个 JSON。"""


def _load():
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


def _key(point, memories):
    blob = json.dumps([point, sorted(memories)], ensure_ascii=False)
    return hashlib.sha1(blob.encode("utf-8")).hexdigest()[:20]


class MemoryCoverChecker:
    """Decide whether injected memories already answer an ambiguity point."""

    def __init__(self, client=None, use_cache=True):
        self.client = client
        self.use_cache = use_cache
        self.n_calls = 0
        self.n_cache_hits = 0
        self.n_errors = 0

    def covered(self, point_text, memories):
        """Return dict(covered: bool, memory_index: int, reason: str, by: str)."""
        mems = [m for m in (memories or []) if m]
        if not mems or not point_text:
            return {"covered": False, "memory_index": 0, "reason": "no memory", "by": "n/a"}

        k = _key(point_text, mems)
        if self.use_cache:
            with _LOCK:
                hit = _load().get(k)
            if hit is not None:
                self.n_cache_hits += 1
                return hit

        try:
            res = self._ask(point_text, mems)
            res["by"] = "llm"
            self.n_calls += 1
        except Exception as e:
            self.n_errors += 1
            return {"covered": False, "memory_index": 0,
                    "reason": "llm_error: %s" % str(e)[:100], "by": "error"}

        if self.use_cache:
            with _LOCK:
                _load()[k] = res
                _save_locked()
        return res

    def _ask(self, point_text, mems):
        listing = "\n".join("%d. %s" % (i + 1, m) for i, m in enumerate(mems))
        user = PROMPT.format(memories=listing, point=point_text)
        raw = self.client.chat(SYSTEM, user, temperature=0, seed=0)
        s = (raw or "").strip()
        if s.startswith("```"):
            s = s.split("```")[1]
        a, b = s.find("{"), s.rfind("}")
        if a < 0 or b < 0:
            raise ValueError("no json: %r" % (raw or "")[:100])
        obj = json.loads(s[a:b + 1])
        cov = obj.get("covered")
        if not isinstance(cov, bool):
            cov = str(cov).strip().lower() == "true"
        try:
            idx = int(obj.get("memory_index") or 0)
        except Exception:
            idx = 0
        return {"covered": bool(cov), "memory_index": idx,
                "reason": str(obj.get("reason") or "")[:200]}


def make_checker(enabled=True):
    if not enabled:
        return None
    from .llm_match import make_client
    return MemoryCoverChecker(client=make_client())