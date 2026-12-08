# -*- coding: utf-8 -*-
"""Question router: ONE call that decides how the simulated user must react.

Design (user decision 2026-11-09, "方案A"):

Every agent question is classified into exactly one of four situations, and the answer
the user gives is produced differently in each:

  on_point + plan_level   正常的好问题
        -> the simulator answers, but ONLY from the reference material of the hit
           point(s): P memories for M points, preset_answer for I points.
           (preset_answer is treated exactly like an M point's memory, NOT as a script
           to be read out — the question may ask about one detail inside the point.)
  on_point + detail_level 问得太细
        -> answered normally (A3-1), tagged `detail` in the trace, counted afterwards.
           The user never punishes over-fine questions; "too fine" is an efficiency
           metric, not a behavioural variable.
  off_topic               与当前任务不相关
        -> fixed reply, the simulator is not called at all.
  out_of_scope            与任务有关，但数据集里没有这个点
        -> fixed soft reply, the simulator is not called at all.
        This bucket is why the routing call exists: without it these questions would be
        either mislabelled "irrelevant" or answered freely by the simulator, inventing
        facts the dataset never declared.

"冗余" is NOT decided here: by design the router sees no already-given information
(attachment / previous answers / injected memory), so redundancy is computed from the
trace afterwards.

Same cache discipline as llm_match / llm_judge: temperature 0, fixed seed, disk cache
keyed by (case, points fingerprint, question).
"""
import hashlib
import json
import os
import threading

HERE = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.dirname(os.path.dirname(HERE))
CACHE_PATH = os.environ.get("EXP_CACHE_DIR") and os.path.join(
    os.environ["EXP_CACHE_DIR"], "router_cache.json"
) or os.path.join(REPO_ROOT, "reproduction", "cache", "router_cache.json")

_LOCK = threading.Lock()
_CACHE = None

RELATIONS = ("on_point", "off_topic", "out_of_scope")
LEVELS = ("plan_level", "detail_level")

# fixed replies — wording is part of the experimental protocol, so it is a constant here,
# not something the model is free to rephrase.
OFF_TOPIC_REPLY = "这个与当前任务无关吧。"
OUT_OF_SCOPE_REPLY = "这个我这边没有特别要求，你按常规处理就行。"

ROUTER_SYSTEM = "你是一个严格的任务评审员。你只输出 JSON，不要解释。"

ROUTER_PROMPT = """一位助手正在处理下面这个任务，它目前**只需要产出一份完成该任务的计划**
（讲清做什么、按什么口径、给谁、什么时候、交什么、谁负责），不执行、不做最终成品。

【任务】
{query}

【这条任务预先标注的模糊点】（标注时认为这条任务缺的信息）
{points}

【助手这一轮问的问题】
{question}

请先把"这个问题在问什么"说清楚，再判断它属于下面哪一种。

【第一步：判 relation】
- `on_point`：问题问的**就是**某个模糊点 content 里写的那件事。措辞不同、问得比点窄或比点宽都算命中；
  一个问题可以命中多个点（把命中的 point_id 都列进 hit_points）。
- `out_of_scope`：问题与这条任务**有关**，但问的事**不是任何一个模糊点 content 所写的那件事**。
  典型有三类：
    a) 数据集里根本没有这个方向的点（例如本任务只说了"周一早上"，助手追问"具体几点、以哪个时区为准"，
       而点清单里没有"发送时点"这个点）；
    b) 点在讲一个大方向，助手问的是这个方向**之外**的执行细节（点是"交付形式与篇幅"，助手问"图表用什么配色"）；
    c) 与任务有关但属于本任务没打算规定的东西（点讲"收件人与抄送"，助手问"附件文件如何命名"）。
- `off_topic`：与这条任务基本无关（问的是别的项目、别的部门、别的人、与本次交付不相干的事）。

【判 on_point 的唯一标准】把"问题想要的信息"和"某个点的 content 写的是什么"逐字对齐：
**点里写了这件事，才算命中；点里没写，就不算。**
以下理由**无效**，不能用来判命中："都属于发送环节""都是计划必须明确的内容""很重要"
"跟某个点同属一个方向""计划里写不清楚"。

【没有真正命中时，必须判 out_of_scope，不要凑一个最近的 point_id。**
把问题硬塞给一个最近的 M 点，会让后续的"该不该再问"的统计全部失真。

【第二步：只有 on_point 才判 level】
- `plan_level`：缺了它，计划里会出现**必须当场决定的空位**——做什么/按什么口径/分几步/谁做/
  什么时候要/交什么/谁会收到/谁负责。
- `detail_level`：问题本身合理，但它落在执行阶段才用到的细节上（具体参数与公式、字段逐个怎么算、
  题量满分、模板版式、某段文字怎么写、某项放在哪一页）。
  判据是"缺了它计划里会不会留空位"，**不是**"这条信息重不重要"。
只有确实命中某个点、并且问题问的就是该点里**计划层面**的那一瓣时，才判 `plan_level`。

【ask_slot】5–15 字，写清"在这个点里问的是哪一瓣"（点是"交付形式与篇幅"、问页数，就填"页数"）。
仅 on_point 时填写，其它情况填空字符串。

【拿不准时】on_point / out_of_scope 拿不准 → 判 out_of_scope（宁可不归属，也不硬塞）；
plan_level / detail_level 拿不准 → 判 plan_level（宁可放过，不把所有提问都压成"太细"）。

【reason】一句话说清"问题问的是什么事 + 为什么算/不算某个点写的那件事"。不要用"计划必须明确"
这类与归属无关的理由。

输出 JSON（只输出这个 JSON）：
{{"relation": "on_point|out_of_scope|off_topic",
  "hit_points": ["<命中的 point_id>", ...],
  "level": "plan_level|detail_level|",
  "ask_slot": "<该点里被问到的具体那一瓣>",
  "reason": "<一句话理由>"}}"""


def _load_cache():
    global _CACHE
    if _CACHE is None:
        try:
            with open(CACHE_PATH, encoding="utf-8") as f:
                loaded = json.load(f)
        except Exception:
            loaded = {}
        # A valid-JSON-but-not-an-object cache ("null", "[]") must NOT be adopted:
        # verified 2026-11-19 -- a corrupted cache containing `null` loaded as None,
        # which (a) made every lookup miss and (b) got written straight back on the next
        # save, so the corruption was SELF-PERPETUATING. Only a dict is a cache.
        _CACHE = loaded if isinstance(loaded, dict) else {}
    return _CACHE


def _fingerprint(points):
    blob = json.dumps([[p.get("point_id"), p["type"], p["content"]] for p in points],
                      ensure_ascii=False)
    return hashlib.sha1(blob.encode("utf-8")).hexdigest()[:12]


class QuestionRouter:
    """Route one question to a point (or to a fixed bucket). Thread-safe."""

    def __init__(self, client=None, use_cache=True):
        self.client = client
        self.use_cache = use_cache
        self.n_calls = 0
        self.n_cache_hits = 0
        self.n_errors = 0

    def route(self, case_id, query, points, question):
        """Return a routing record (see `_rec`)."""
        if not points:
            return _rec("out_of_scope", [], "", "", "no points", "none")
        key = "%s|%s|%s" % (case_id, _fingerprint(points), (question or "").strip())
        if self.use_cache:
            with _LOCK:
                hit = _load_cache().get(key)
            if hit is not None:
                self.n_cache_hits += 1
                return hit
        if self.client is None:
            return _rec("on_point", [points[0].get("point_id")], "plan_level", "",
                        "no client -> default on_point", "none")
        try:
            res = self._ask(query, points, question)
        except Exception as e:  # noqa: BLE001
            self.n_errors += 1
            # A router outage must not silently become "irrelevant" (that would turn a
            # simulator outage into a fake agent failure). Degrade to the old behaviour:
            # answer from the first point's material.
            return _rec("on_point", [points[0].get("point_id")], "plan_level", "",
                        "router_error: %s；按首个点作答" % str(e)[:100], "llm_error")
        self.n_calls += 1
        if self.use_cache:
            with _LOCK:
                _load_cache()[key] = res
                self._save_locked()
        return res

    @staticmethod
    def _save_locked():
        os.makedirs(os.path.dirname(CACHE_PATH), exist_ok=True)
        # UNIQUE temp name per PROCESS *and* per THREAD.
        #
        # Two separate collisions were measured here:
        #   1. (2026-11-19) every writer used the same "<cache>.tmp", so two batches in
        #      different processes collided -> "[WinError 32] 另一个程序正在使用此文件".
        #   2. (2026-11-20) the fix used os.getpid() only, but --jobs 8 runs EIGHT threads
        #      inside ONE process. They all wrote "<cache>.<pid>.tmp" and then raced on
        #      os.replace -> "[WinError 5] 拒绝访问" on 3 units of the opencode batch.
        # The thread id closes the second hole; the pid closes the first.
        # os.replace is atomic on the same volume, so unique temps + replace keep the
        # cache consistent without any cross-process or cross-thread lock.
        import threading
        tmp = "%s.%d-%d.tmp" % (CACHE_PATH, os.getpid(), threading.get_ident())
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(_CACHE, f, ensure_ascii=False, indent=1)
        os.replace(tmp, CACHE_PATH)

    def _ask(self, query, points, question):
        listing = "\n".join(
            "- %s [%s] %s" % (p.get("point_id") or "?", p["type"], p["content"])
            for p in points)
        user = ROUTER_PROMPT.format(query=(query or "")[:600], points=listing,
                                    question=question or "")
        raw = self.client.chat(ROUTER_SYSTEM, user, temperature=0, seed=0)
        return _parse(raw, points)


def _parse(raw, points):
    s = (raw or "").strip()
    if s.startswith("```"):
        s = s.split("```")[1]
    a, b = s.find("{"), s.rfind("}")
    if a < 0 or b < 0:
        raise ValueError("no json: %r" % raw[:120])
    obj = json.loads(s[a:b + 1])

    rel = (obj.get("relation") or "").strip().lower()
    if rel not in RELATIONS:
        raise ValueError("bad relation %r" % rel)
    hits = obj.get("hit_points") or []
    if not isinstance(hits, list):
        hits = [hits]
    valid = {p.get("point_id") for p in points}
    hits = [h for h in hits if h in valid]
    if rel == "on_point" and not hits:
        # 模型说命中却给不出任何有效 point_id：按"没命中"处理，交给人/统计看见
        rel = "out_of_scope"

    lvl = (obj.get("level") or "").strip().lower()
    if rel != "on_point":
        lvl = ""
    elif lvl not in LEVELS:
        lvl = "plan_level"          # 拿不准时判宽松的一侧

    slot = str(obj.get("ask_slot") or "").strip()[:40] if rel == "on_point" else ""
    return _rec(rel, hits, lvl, slot, str(obj.get("reason") or "")[:300], "llm")


def _rec(relation, hits, level, slot, reason, by):
    return {"relation": relation, "hit_points": list(hits), "level": level,
            "ask_slot": slot, "reason": reason, "routed_by": by}


def replay_saved_route(case_id, query, points, question):
    """Recover a live router decision only when the exact input is already cached."""
    key = "%s|%s|%s" % (case_id, _fingerprint(points), (question or "").strip())
    with _LOCK:
        hit = _load_cache().get(key)
    return dict(hit) if hit is not None else None


def make_router(enabled=True):
    if not enabled:
        return None
    from .user_sim import LLMClient
    return QuestionRouter(client=LLMClient())