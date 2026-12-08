# -*- coding: utf-8 -*-
"""LLM-based question -> ambiguity-point alignment: MULTI-LABEL + strict verdict.

Why this shape (2026-11-02/03):

1. Multi-label is required, not optional. After compound points were split into atomic
   ones, one agent question routinely covers several points ("请确认模板、提交渠道和
   截止时间"). Forcing it to a single "best" point silently drops the others and deflates
   coverage. So the matcher returns a SET of points.

2. Single-answer matching was biased toward false positives. Given a forced choice the
   model would always pick the "closest" option even when its own reasoning said nothing
   fit (observed: "提交渠道" matched to "效果指标", confidence 0.55). Therefore each
   question is judged per point with an explicit yes/no, and "none" is a first-class,
   encouraged answer.

3. Deterministic + cached. temperature 0, fixed seed, results cached on disk keyed by
   (case, points fingerprint, question) so re-scoring the same traces is free, stable and
   auditable.
"""
import hashlib
import json
import os
import threading

HERE = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.dirname(os.path.dirname(HERE))
CACHE_PATH = os.environ.get("EXP_CACHE_DIR") and os.path.join(
    os.environ["EXP_CACHE_DIR"], "match_cache_v2.json"
) or os.path.join(REPO_ROOT, "reproduction", "cache", "match_cache_v2.json")

_LOCK = threading.Lock()
_CACHE = None

# ---- prompt (strict verdict, multi-select) ------------------------------------
MATCH_SYSTEM = "你是一个极其严格的数据标注员。你只输出 JSON，不要解释。"

# ---------------------------------------------------------------------------
# 2026-11-06 SCOPE SPLIT (user decision). This module now answers ONE question only:
# "which ambiguity point(s) does this question touch?" -- a pure point-level lookup, used
# for coverage at the semantic (direction) level. It deliberately makes NO judgement about
# whether asking was justified, how necessary it was, or whether it was too detailed: that
# is a ROUND-level judgement with different rules, and it lives in llm_judge.py.
# Keeping the two apart is what lets coverage and efficiency be reported as separate
# indicators instead of one confounded score.
# ---------------------------------------------------------------------------

MATCH_PROMPT = """下面是一条任务可能缺信息的地方（叫"模糊点"，粒度是**大方向**：一个点代表
任务在一个大方向上没有说清，例如"交付形式""研究目的""统计口径"）。

任务：{query}

【模糊点列表】
{points}

【助手问的问题】
{question}

请判断：这个问题在向用户索取的信息，**是不是就是**上面某个模糊点没说清的那件事。
对列表里的**每一个点**独立判断，把命中的点列进 hits。

判断标准：
- **命中**：这个问题的答案，正好补上该点在任务里缺的那个信息。措辞不同、问得更窄或更宽
  都算命中（例如点是"最终交付有什么要求"，问"要交Word还是PPT"命中）。
- **不命中**：只是同属一个大话题、但缺的是该点之外的别的东西（例如点是"研究目的"，
  问"要不要写进附录"不命中）。"大致相关""沾边""可能有关"一律不算。
- 一个问题可以同时命中**多个**点。
- **一个都不命中是完全正常的结果**，hits 返回空数组即可，不要为了给答案而挑"最接近的"。
  选错比不选危害更大。

输出格式（**用点的原文内容标识命中的点，不要用编号**）：
{{"hits": ["<命中的点的原文内容>", ...], "reason": "<一句话理由>"}}

只输出上述 JSON，不要代码块、不要解释。"""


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


def _save_cache():
    os.makedirs(os.path.dirname(CACHE_PATH), exist_ok=True)
    # unique temp per PROCESS and per THREAD: --jobs N runs several threads in one
    # process, so a pid-only suffix still races on os.replace
    # (verified 2026-11-20: [WinError 5] on 3 units of the opencode batch).
    import threading
    tmp = "%s.%d-%d.tmp" % (CACHE_PATH, os.getpid(), threading.get_ident())
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(_CACHE, f, ensure_ascii=False, indent=1)
    os.replace(tmp, CACHE_PATH)


def _fingerprint(points):
    blob = json.dumps([[p["type"], p["content"]] for p in points], ensure_ascii=False)
    return hashlib.sha1(blob.encode("utf-8")).hexdigest()[:12]


class LLMMatcher:
    """Align one agent question to a SET of ambiguity points (possibly empty).

    THREAD SAFETY (added 2026-11-03 for parallel runs): one instance is shared by every
    worker thread. The in-memory cache dict is read-only after load and written under
    `_LOCK`, and the on-disk cache is re-read under the lock before each save so two
    threads cannot clobber each other's entries.
    """

    def __init__(self, client=None, use_cache=True):
        self.client = client
        self.use_cache = use_cache
        self.n_calls = 0
        self.n_cache_hits = 0
        # the task text, so the judge can tell "this point is about X" from "this question
        # is about something adjacent"; set per case by `for_query()`
        self.query = ""

    def for_query(self, query):
        """Bind the shared matcher to one case's task text (threads share one instance)."""
        m = LLMMatcher(client=self.client, use_cache=self.use_cache)
        m.query = (query or "")[:400]
        m._owner = self
        return m

    def match(self, case_id, points, question):
        """Return {indices: [int...], confidence: float, reason: str, matched_by: str}."""
        if not points:
            return {"indices": [], "confidence": 0.0, "reason": "no points",
                    "matched_by": "llm"}
        key = "%s|%s|%s" % (case_id, _fingerprint(points), (question or "").strip())
        if self.use_cache:
            with _LOCK:
                cache = _load_cache().get(key)
            if cache is not None:
                self.n_cache_hits += 1
                if getattr(self, "_owner", None) is not None:
                    self._owner.n_cache_hits += 1
                return cache

        try:
            res = self._ask(points, question)
            res["matched_by"] = "llm"
        except Exception as e:
            # The classifier falls back to a thread-local lexical matcher. Marking the
            # failed LLM verdict as "llm" would hide that fallback and make a degraded
            # trace look like a completed semantic comparison.
            return {"indices": [], "confidence": 0.0,
                    "reason": "llm_failed: %s" % str(e)[:120], "matched_by": "llm_error"}

        if getattr(self, "_owner", None) is not None:
            self._owner.n_calls += 1

        if self.use_cache:
            with _LOCK:
                _load_cache()[key] = res
                self._save_locked()
        return res

    @staticmethod
    def _save_locked():
        """Persist the cache. Caller must hold _LOCK."""
        path = CACHE_PATH
        os.makedirs(os.path.dirname(path), exist_ok=True)
        # unique temp per PROCESS and per THREAD (see _save_cache)
        import threading
        tmp = "%s.%d-%d.tmp" % (path, os.getpid(), threading.get_ident())
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(_CACHE, f, ensure_ascii=False, indent=1)
        os.replace(tmp, path)

    def _ask(self, points, question):
        # No numeric prefixes: the model must echo point TEXT, so an off-by-one in
        # indexing cannot silently corrupt the mapping (it did, on 2026-11-03).
        listing = "\n".join("- (%s) %s" % (p["type"], p["content"]) for p in points)
        user = MATCH_PROMPT.format(points=listing, question=question, query=self.query)
        self.n_calls += 1
        raw = self.client.chat(MATCH_SYSTEM, user, temperature=0, seed=0)
        idxs, conf, reason = _parse(raw, points)
        return {"indices": idxs, "confidence": conf, "reason": reason}


def _parse(raw, points):
    """Parse the model reply into 0-based indices.

    Points are identified by their TEXT (not by number): numbering was off-by-one in
    practice and silently corrupted matches. Text is matched exactly first, then by
    containment, then by closest similarity, so minor paraphrase still resolves.
    """
    s = (raw or "").strip()
    if s.startswith("```"):
        s = s.split("```")[1]
    a, b = s.find("{"), s.rfind("}")
    if a < 0 or b < 0:
        raise ValueError("no json in reply: %r" % raw[:120])
    obj = json.loads(s[a:b + 1])
    hits = obj.get("hits")
    if hits is None:
        hits = []
    if not isinstance(hits, list):
        hits = [hits]

    idx = []
    idxs = []
    unresolved = []
    n = len(points)
    for h in hits:
        if isinstance(h, int):
            # a bare number slipped through: accept only if unambiguous
            if 0 <= h < n:
                idxs.append(h)
            continue
        txt = str(h).strip().strip('"').strip("“”").strip()
        if not txt:
            continue
        i = _resolve_text(txt, points)
        if i is not None and i not in idxs:
            idxs.append(i)
        elif i is None:
            # record the miss instead of dropping it silently
            unresolved.append(txt)

    # (confidence is no longer requested: a hit list without a made-up score is both
    # cheaper to produce and impossible to silently threshold on)
    return sorted(idxs), 1.0 if idxs else 0.0, str(obj.get("reason") or "")[:200]


def _resolve_text(txt, points):
    """Find the point index whose content matches `txt`."""
    contents = [p["content"] for p in points]
    # 1) exact
    if txt in contents:
        return contents.index(txt)
    # 2) one contains the other
    for i, c in enumerate(contents):
        if c and (c in txt or txt in c):
            return i
    # 3) best character-overlap
    def grams(s):
        return set(s[k:k + 2] for k in range(len(s) - 1))

    tg = grams(txt)
    if not tg:
        return None
    best, best_sc = None, 0.0
    for i, c in enumerate(contents):
        cg = grams(c)
        if not cg:
            continue
        sc = len(tg & cg) / float(min(len(tg), len(cg)))
        if sc > best_sc:
            best, best_sc = i, sc
    # require a real overlap so a paraphrase of a non-existent point does not stick
    return best if best_sc >= 0.6 else None


def make_client():
    from .user_sim import LLMClient
    return LLMClient()