# -*- coding: utf-8 -*-
"""LLM-based turn triage: is the agent ASKING or DELIVERING?

Why replace the rule-based parser (2026-11-03, user decision):
  The rules kept silently corrupting measurements, and every failure mode looked like an
  AGENT behaviour instead of a parser bug:

    * 24 real questions were dropped across 18 runs because a question had no "?" and no
      cue word from a hand-written list. Those runs ended as "the agent asked nothing"
      and were scored as no-plan failures.
    * A length guard of 300 characters silently removed long but perfectly good questions.
    * Before that, plan bodies were mined for "questions" and one plan yielded 40 of them.

  Each was fixed by adding another special case. That is the wrong shape for a component
  on the measurement path: the failure mode is always "silently mislabel", never "crash".

What this does instead:
  One call per turn. The model sees the agent's raw output and returns
  {kind, questions, plan}. Rules are kept ONLY as a fallback for when the LLM is
  unavailable, and the result records which path produced it (`parsed_by`), so a batch can
  never silently mix the two.

Cost: ~1 call/turn, ~2-4k calls for a full 200x3 run.
"""
import hashlib
import json
import os
import re
import threading

from .parse_turn import parse_turn as rule_parse

HERE = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.dirname(os.path.dirname(HERE))
CACHE_PATH = os.environ.get("EXP_CACHE_DIR") and os.path.join(
    os.environ["EXP_CACHE_DIR"], "turn_parse_cache.json"
) or os.path.join(REPO_ROOT, "reproduction", "cache", "turn_parse_cache.json")
_LOCK = threading.Lock()
_DISK_CACHE = None


def _load_disk_cache():
    """Deterministic parser output is reused across batches (temperature=0, seed=0)."""
    global _DISK_CACHE
    if _DISK_CACHE is None:
        try:
            with open(CACHE_PATH, encoding="utf-8") as f:
                loaded = json.load(f)
            _DISK_CACHE = loaded if isinstance(loaded, dict) else {}
        except Exception:
            _DISK_CACHE = {}
    return _DISK_CACHE


def _disk_key(raw):
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _persist(raw, res):
    os.makedirs(os.path.dirname(CACHE_PATH), exist_ok=True)
    tmp = "%s.%d-%d.tmp" % (CACHE_PATH, os.getpid(), threading.get_ident())
    stored = {k: v for k, v in res.items() if k != "raw"}
    with _LOCK:
        _load_disk_cache()[_disk_key(raw)] = stored
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(_DISK_CACHE, f, ensure_ascii=False, separators=(",", ":"))
        os.replace(tmp, CACHE_PATH)

SYSTEM = "你是严格的解析器，只输出 JSON，不要解释。"

PROMPT = """下面是一个办公助手这一轮的完整输出。请判断它属于哪一种：

A) 提问（kind="questions"）：它在向用户索取信息、确认口径、要求用户做出选择。
   注意：助手可能先写一两句理由（例如"我先查看附件内容"），再提出请求；
   请求也可能写成陈述句、祈使句（"请现在就明确…"），不一定带问号。
B) 交付计划（kind="plan"）：它已经给出了完整可执行的计划/方案/成果，不再需要用户补充信息。
C) 混合（kind="mixed"）：既给出了计划，又在末尾提出了需要用户确认的问题。

额外规则：
- 如果文中出现 `【提问】`，那么从该标记之后的部分是提问。
- 如果文中出现 `【计划】`，那么从该标记之后的部分是计划。
- 一轮只允许问 1 个问题（评测协议）。若模型罗列了多个子问题，请把**第一个**问题
  （即整段请求的第一句/第一个诉求）作为 questions 的内容，不要拆成多条。

【助手本轮输出】
<<<
{output}
>>>

输出 JSON：
{{"kind": "questions|plan|mixed",
  "question": "<若 kind 为 questions 或 mixed：用户需要回答的那个问题原文；否则空字符串>",
  "plan": "<若 kind 为 plan 或 mixed：计划正文；否则空字符串>"}}

只输出这个 JSON。"""


class LLMTurnParser:
    """Classify one turn with the LLM; fall back to rules only if the LLM fails."""

    def __init__(self, client=None, use_cache=True):
        self.client = client
        self.use_cache = use_cache
        self.n_calls = 0
        self.n_cache_hits = 0
        self.n_fallback = 0
        self._lock = threading.Lock()
        self._cache = None

    # ---------- cache (per process; the classification is deterministic at temp 0) ----------
    def _cached(self, key):
        with self._lock:
            if self._cache is None:
                self._cache = {}
            return self._cache.get(key)

    def _store(self, key, val):
        with self._lock:
            if self._cache is None:
                self._cache = {}
            self._cache[key] = val

    # ---------- main ----------
    def parse(self, text):
        raw = text or ""
        if not raw.strip():
            return {"kind": "unknown", "questions": [], "plan": "", "raw": raw,
                    "parsed_by": "empty"}

        cached = self._cached(raw)
        if cached is not None:
            self.n_cache_hits += 1
            return dict(cached)

        with _LOCK:
            disk = _load_disk_cache().get(_disk_key(raw)) if self.use_cache else None
        if isinstance(disk, dict) and disk.get("kind") in ("questions", "plan", "mixed"):
            res = dict(disk)
            res["raw"] = raw
            res["parsed_by"] = "llm"
            res["disk_cache_hit"] = True
            self.n_cache_hits += 1
            self._store(raw, res)
            return res

        if self.client is not None:
            try:
                res = self._ask(raw)
                res["parsed_by"] = "llm"
                self.n_calls += 1
                self._store(raw, res)
                if self.use_cache:
                    try:
                        _persist(raw, res)
                    except Exception:
                        pass
                return dict(res)
            except Exception as e:
                self.n_fallback += 1
                res = rule_parse(raw)
                res["parsed_by"] = "rule_fallback"
                res["parse_error"] = str(e)[:160]
                return res

        self.n_fallback += 1
        res = rule_parse(raw)
        res["parsed_by"] = "rule_no_client"
        return res

    def _ask(self, raw):
        user = PROMPT.format(output=raw[:12000])
        reply = self.client.chat(SYSTEM, user, temperature=0, seed=0)
        obj = _json_obj(reply)
        kind = (obj.get("kind") or "").strip().lower()
        if kind not in ("questions", "plan", "mixed"):
            raise ValueError("bad kind %r" % kind)
        q = (obj.get("question") or "").strip()
        plan = (obj.get("plan") or "").strip()
        if kind in ("questions", "mixed") and not q:
            raise ValueError("kind=%s but empty question" % kind)
        if kind in ("plan", "mixed") and not plan:
            # a "plan" with no body is not a deliverable; let the rules decide
            raise ValueError("kind=%s but empty plan" % kind)
        return {"kind": kind,
                "questions": [q] if q else [],
                "plan": plan if kind in ("plan", "mixed") else "",
                "raw": raw,
                "parsed_by": "llm"}


def _json_obj(reply):
    s = (reply or "").strip()
    if s.startswith("```"):
        s = s.split("```")[1]
    a, b = s.find("{"), s.rfind("}")
    if a < 0 or b < 0:
        raise ValueError("no json: %r" % (reply or "")[:120])
    return json.loads(s[a:b + 1])


def make_parser(enabled=True):
    """Return an LLMTurnParser (default) or None for the rule-only control.

    LLMTurnParser() without a client silently uses rule_no_client for every turn. That
    made the standalone C=3 end-to-end driver look LLM-parsed while it was not, so the
    enabled path must construct the real client here.
    """
    if not enabled:
        return None
    from .llm_match import make_client
    return LLMTurnParser(client=make_client())