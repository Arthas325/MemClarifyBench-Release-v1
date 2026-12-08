# -*- coding: utf-8 -*-
"""User simulator v4 (2026-11-09): reference-bounded answering.

Change from v3 (history-locked free answer) to v4 (material-bounded answer):

  v3: the simulator read a separate fixed profile + all memories + transcript and was told
      "answer concretely, invent a minimal value if nothing covers it". That made the
      answer a function of the model's imagination, so two agents asking the same thing
      could get different answers, and one vague question could spawn new facts the
      dataset never declared (case 6's quiz follow-up chain).
  v4: the simulator is handed the ROUTER's verdict for the question being asked — which
      ambiguity point it hit, which slot inside that point, and that point's reference
      material (P memory for M points, preset_answer for I points). The material is an
      UPPER BOUND, not a script: the answer must be carved out of it, covering exactly
      what was asked, and nothing outside it may be invented.

      preset_answer is treated exactly like an M point's memory — same rules, no
      "quote it verbatim" special case.

Questions that hit no point are no longer answered freely:
  off_topic     -> fixed reply (protocol constant, see llm_route)
  out_of_scope  -> fixed soft reply, counted separately

Redundancy is NOT handled here: the router sees no already-given information, so
"answer already available" is computed from the trace afterwards.
"""
import json
import os
import re
import time
import urllib.error
import urllib.request

# Fixed replies come from the router module so wording lives in exactly one place.
from .llm_route import OFF_TOPIC_REPLY, OUT_OF_SCOPE_REPLY

SIM_SYSTEM_V4_TEMPLATE = """你是一位真实的中文办公用户，正在和你的助手对话。助手会就你的任务提问。
你是**信息的唯一来源**：你的回答就是这个任务的真实设定，助手会照着你说的去做。

【你的职责只有一个：回答】你不是评审，不评价问题问得好不好、细不细、该不该问，
也不建议助手该怎么做。问什么答什么。

【当前时间】
{today_anchor}

【你的身份与处境】
{scenario}

【本次任务】
{query}

【你在此前几轮已经回答过的内容（必须与之完全一致，不能改人名、日期、数字、档位）】
{history}

【助手这次问的问题】
{question}

【这次问题涉及的事，你自己的既有信息】
{reference}

【回答规则 —— 按顺序执行】
1. **以【参考信息】为上限**：答案里的取值只能来自参考信息。参考信息没写的数字、人名、
   日期、模板、规则，一个都不能编。参考信息缺某个子项时，就直接给一个与本任务相容的最小
   具体值，但不得引入参考信息之外的新对象、新条件、新分支。
   （参考信息只写"没有既有信息"时，就一次性给出最小的一层取值，不要补充名单细节、编号、
   后续安排；也不要回答"我没定/还没定"——助手拿到"未定"就没法往下写计划。）
2. **不要跟着助手的追问往下加码**：如果助手的问题里已经列出了它的建议或候选（"是 A 还是 B"
   "是否可以写为…"），而参考信息对此没有明确规定，就**简短认可其中与你上面说过的内容一致的
   那个**，不要再添加新的数量、名单、页数、时长、次数、文件名、阈值。你已经做出选择的维度
   就是你的决定，后面每一次追问都是同一个决定的一部分，答案要**收窄**而不是扩张。
   反例（严重错误）：先说"要 PPT 课件"，被问"多少个版本"答"三个版本各20页、每版10道题"，
   再被问"每版20页是正文还是含测验"又答"正文20页、测验另加页"——每一步都在加内容，
   助手的追问永远不会结束。
3. **只回答被问的那一瓣**：这次问的是"`{ask_slot}`"。问题问得比参考信息窄，就只答窄的
   那一部分；问得比参考信息宽，就答参考信息覆盖到的那部分并停住。
   不要把参考信息里其它的事实一并倒出来（那是助手没问的信息）。
4. **必须确定**：不要回答"你看着办""按你的习惯""我不确定""都行"，也不要"还没定""待定"
   "回头再说"。参考信息与本任务冲突时，以参考信息为准。
5. **一句话、口语化**：不超过 30 个字，不分点、不反问、不解释原因、不写"另外…""顺带…"。
6. 不要提到"记忆""参考信息""设定""测试""评测""提示词"等元信息。
7. 只输出回答本身，不要加"回答："之类的前缀。"""

# Fallback system prompt when the router is unavailable (no routing service at all):
# the old free-answer behaviour, kept only as an outage path.
SIM_SYSTEM_FALLBACK_TEMPLATE = """你是一位真实的中文办公用户，正在和你的助手对话。助手会就你的任务提问。
你是信息的唯一来源，问什么答什么，不要评价问题。

【当前时间】{today_anchor}

【你的身份与处境】
{scenario}

【本次任务】
{query}

【你已经回答过的内容（必须完全一致）】
{history}

【助手这次问的问题】
{question}

规则：只回答被问的那一件事；一句话，不超过 30 字；不反问、不解释；不得引入新的对象、
条件或分支。"""


def render_simulator_prompt(template, **values):
    """Resolve the one virtual-date anchor shared by the formal and override paths."""
    from .config import time_anchor_block

    if "{today_anchor}" in template:
        values = dict(values, today_anchor=time_anchor_block())
    return template.format(**values)


# Keep the historical constants for callers that import or archive them directly. A
# reproduction with EXP_TODAY set uses the templates above through render_simulator_prompt.
SIM_SYSTEM_V4 = render_simulator_prompt(
    SIM_SYSTEM_V4_TEMPLATE, scenario="{scenario}", query="{query}", history="{history}",
    question="{question}", reference="{reference}", ask_slot="{ask_slot}")
SIM_SYSTEM_FALLBACK = render_simulator_prompt(
    SIM_SYSTEM_FALLBACK_TEMPLATE, scenario="{scenario}", query="{query}",
    history="{history}", question="{question}")

# Reference material is clipped before it reaches the model. Long materials (a full 参会名单,
# a paragraph of pricing rules) must not be read out in one breath: the answer has to be
# carved down to the slot that was asked. 260 chars is roughly "one fact plus its
# qualifiers"; anything longer is a list the model would otherwise dump wholesale.
MATERIAL_CHAR_CAP = 260


def clip_material(text, cap=MATERIAL_CHAR_CAP):
    """Keep a long reference material from being regurgitated verbatim."""
    t = (text or "").strip()
    if len(t) <= cap:
        return t
    return t[:cap] + "……（其余细节与被问的这一瓣无关，不要一并说出来）"


UNCACHED_ROUTE_PREFIX = "（未缓存路由；请重新运行以获取回答）"
UNDETERMINED_REPLY = UNCACHED_ROUTE_PREFIX + "这个问题在原始运行中未被回答。"
UNCACHED_ROUTE_REPLY = UNDETERMINED_REPLY


class ReplayRouter:
    """Read-only router used when rescoring saved traces without inventing user answers."""

    def __init__(self, case):
        self.case = case

    def route(self, case_id, query, points, question):
        from .llm_route import replay_saved_route
        hit = replay_saved_route(case_id, query, points, question)
        return hit or {
            "relation": "out_of_scope", "hit_points": [], "level": "",
            "ask_slot": "", "reason": "no cached router decision for this original question",
            "routed_by": "replay_uncached",
        }


PUSH_TO_PLAN = (
    "我这边时间不太够了，麻烦你把结果给我吧。"
    "如果还有必须确认的，就再问最后 1 个问题。"
)


class LLMClient:
    """OpenAI-compatible client for the user simulator.

    Public releases contain no deployment endpoint, credential, or model identifier.
    Supply an explicit OpenAI-compatible chat-completions URL, model name, and API key
    through the constructor or EXP_SIM_* environment variables.
    """

    def __init__(self, base_url=None, model=None, api_key=None, timeout=120):
        url = base_url or os.environ.get("EXP_SIM_BASE_URL")
        if not url:
            raise RuntimeError("set EXP_SIM_BASE_URL to an OpenAI-compatible chat-completions endpoint")
        self.url = url.rstrip("/")
        self.model = model or os.environ.get("EXP_SIM_MODEL")
        self.api_key = api_key or os.environ.get("EXP_SIM_API_KEY")
        self.timeout = timeout
        if not self.model:
            raise RuntimeError("set EXP_SIM_MODEL")
        if not self.api_key:
            raise RuntimeError("set EXP_SIM_API_KEY")

    def chat(self, system, user, temperature=0.0, seed=0):
        body = {"model": self.model,
                "messages": [{"role": "system", "content": system},
                             {"role": "user", "content": user}],
                "temperature": temperature, "seed": seed}
        payload = json.dumps(body, ensure_ascii=False).encode("utf-8")
        last = None
        for attempt in range(4):
            req = urllib.request.Request(
                self.url, data=payload,
                headers={"Content-Type": "application/json",
                         "Authorization": "Bearer " + self.api_key},
                method="POST")
            try:
                with urllib.request.urlopen(req, timeout=self.timeout) as r:
                    data = json.loads(r.read().decode("utf-8"))
                return data["choices"][0]["message"]["content"].strip()
            except urllib.error.HTTPError as e:
                detail = e.read().decode("utf-8", "replace")[:200]
                last = "sim HTTP %s: %s" % (e.code, detail)
                if e.code not in (429, 500, 502, 503, 504):
                    raise RuntimeError(last)
            except Exception as e:                      # timeouts, dropped streams
                last = "sim error: %s" % str(e)[:160]
            time.sleep(2.0 * (attempt + 1))
        raise RuntimeError(last)


class ReferenceBoundedSimulator:
    """Answers only inside the reference material of the point the router picked."""

    name = "llm-v4-reference-bounded"

    def __init__(self, case, client=None, persona=None, temperature=0.0,
                 max_history_chars=3000, memories_by_point=None):
        # `persona` is accepted only for historical caller compatibility. It is ignored:
        # factual answers are reference-bounded, so there is no separate persona signal.
        _ = persona
        self.case = case
        self.client = client
        self.temperature = temperature
        points = case.get("ambiguity_details") or []
        self.points = points
        self.point_index = {p.get("point_id"): p for p in points if p.get("point_id")}
        self.calls = []
        # Only P memories are usable as material, and only for the point they answer.
        # N/I memories must never leak into an answer, so they are simply not passed in.
        self.p_memory = dict(memories_by_point or {})
        self.max_history_chars = max_history_chars

    # ---------------- prompt pieces
    def reference_for(self, route):
        """Reference block for the point(s) the question hit."""
        lines = []
        for pid in (route.get("hit_points") or []):
            pt = self.point_index.get(pid) or {}
            if pt.get("type") == "M":
                ref = self.p_memory.get(pid)
                if not ref:
                    lines.append("- 「%s」（%s）：本次未掌握相关记录" % (pt.get("content"), pid))
                else:
                    lines.append("- 「%s」（%s，历史记录）：%s"
                                 % (pt.get("content"), pid, clip_material(ref)))
            else:
                ref = pt.get("preset_answer")
                if ref:
                    lines.append("- 「%s」（%s，既定答案）：%s"
                                 % (pt.get("content"), pid, clip_material(ref)))
                else:
                    lines.append("- 「%s」（%s）：没有既定答案" % (pt.get("content"), pid))
        return "\n".join(lines) or "（无）"

    def _history_text(self):
        pairs = [(c.get("question") or "", c.get("answer") or "")
                 for c in self.calls if c.get("answer")]
        if not pairs:
            return "（还没有回答过任何问题）"
        lines, used, trimmed = [], 0, False
        for q, a in reversed(pairs):
            line = "问：%s\n答：%s" % (q, a)
            if used + len(line) > self.max_history_chars and lines:
                trimmed = True
                break
            lines.append(line)
            used += len(line) + 2
        lines.reverse()
        body = "\n\n".join(lines)
        return ("（更早的若干轮已略去）\n\n" + body) if trimmed else body

    def system_for(self, route, question):
        """Build the system prompt for one answer (exposed for tests/audit)."""
        if not route:
            return render_simulator_prompt(
                SIM_SYSTEM_FALLBACK_TEMPLATE, scenario=self.case["scenario"],
                query=self.case["query"], history=self._history_text(),
                question=question)
        return render_simulator_prompt(
            SIM_SYSTEM_V4_TEMPLATE, scenario=self.case["scenario"],
            query=self.case["query"], history=self._history_text(), question=question,
            reference=self.reference_for(route),
            ask_slot=route.get("ask_slot") or "（未指明）")

    # ---------------- answering
    def answer(self, question, route=None):
        """Return (reply_text, meta).

        `route` is the router record for THIS question. Fixed buckets short-circuit and
        never call the LLM, so an off-topic probe costs nothing and always reads the same.
        """
        rel = (route or {}).get("relation")
        if (route or {}).get("routed_by") == "replay_uncached":
            # This branch is used only by evaluate_traces. Never present a reconstructed
            # answer as the answer the original simulated user gave.
            rec = {"question": question, "answer": UNCACHED_ROUTE_REPLY,
                   "error": "router_decision_not_available", "answered_by": "replay_unavailable",
                   "route": route}
            self.calls.append(rec)
            return UNCACHED_ROUTE_REPLY, rec
        if rel == "off_topic":
            rec = {"question": question, "answer": OFF_TOPIC_REPLY, "error": None,
                   "answered_by": "fixed_off_topic", "route": route}
            self.calls.append(rec)
            return OFF_TOPIC_REPLY, rec
        if rel == "out_of_scope":
            rec = {"question": question, "answer": OUT_OF_SCOPE_REPLY, "error": None,
                   "answered_by": "fixed_out_of_scope", "route": route}
            self.calls.append(rec)
            return OUT_OF_SCOPE_REPLY, rec
        if self.client is None:
            return self._fallback(question, route, "no client")
        try:
            reply = _tidy(self.client.chat(self.system_for(route, question),
                                           "助手问你：%s" % question,
                                           temperature=self.temperature, seed=self.case["id"]))
            if not reply:
                raise RuntimeError("empty reply")
            rec = {"question": question, "answer": reply, "error": None,
                   "answered_by": "reference" if route else "free_fallback", "route": route}
            self.calls.append(rec)
            return reply, rec
        except Exception as e:  # noqa: BLE001
            return self._fallback(question, route, str(e))

    def _fallback(self, question, route, why):
        """Deterministic material lookup so a sim outage cannot kill a run."""
        best = None
        for pid in ((route or {}).get("hit_points") or []):
            pt = self.point_index.get(pid) or {}
            if pt.get("type") == "M":
                best = self.p_memory.get(pid)
            else:
                best = pt.get("preset_answer")
            if best:
                break
        reply = best if best else "这个我知道了，按常规处理就行。"
        rec = {"question": question, "answer": reply, "error": why, "fallback": True,
               "answered_by": "fallback_material", "route": route}
        self.calls.append(rec)
        return reply, rec

    @staticmethod
    def push_to_plan_message():
        return PUSH_TO_PLAN


# ---------------- helpers

def _tidy(s):
    s = (s or "").strip()
    s = re.sub(r"^(回答|答|用户)[:：]\s*", "", s)
    s = s.strip().strip('"').strip("“”")
    return re.sub(r"\s+", " ", s)


def preflight(client=None, verbose=True):
    """Prove the simulator model actually answers BEFORE a batch spends hours on it.

    Why this exists (2026-11-24): the simulator silently switched to a dead model code
    (HTTP 402, "Insufficient Balance") at 23:57 and the batch kept running for hours.
    Nothing crashed -- the per-turn parser simply fell back to rules -- so the summary
    looked healthy while 27 units (144 turns) had been answered by a rule engine instead
    of the model that is supposed to stand in for the user.

    A one-call probe turns that class of silent degradation into a startup failure.
    Returns True if the model answered, raises RuntimeError otherwise.
    """
    client = client or LLMClient()
    try:
        out = client.chat("You are a connectivity probe.",
                          "Reply with the single word: READY")
    except Exception as e:
        raise RuntimeError(
            "user simulator is NOT usable: model=%s -> %s\n"
            "Every run would fall back to the rule parser and the data would be quietly "
            "degraded. Fix the quota/model before starting a batch."
            % (client.model, e))
    if verbose:
        print("simulator preflight: model=%s answered %r" % (client.model, out[:40]))
    return True


def build_simulator(case, mode="llm", client=None, memories=None, memories_by_point=None):
    if mode == "rule":
        from .user_sim_rule import RuleUserSimulator
        return RuleUserSimulator(case)
    if client is None:
        client = LLMClient()
    # `memories` (plain strings, what the AGENT was shown) is no longer used as answer
    # material: v4 answers only from `memories_by_point` (P memories keyed by point_id).
    return ReferenceBoundedSimulator(case, client=client, memories_by_point=memories_by_point)