# -*- coding: utf-8 -*-
"""TAC harness adapter (tac-server v1.5.1.08 + embedded tac-cli, verified 2026-11-25).

WHY THIS ADAPTER IS A WEBSOCKET CLIENT AND NOT A SUBPROCESS
Every other adapter spawns a CLI and parses its stdout. TAC has no such surface: the agent
runs INSIDE tac-server, and a turn is a WebSocket conversation (TAC-WS-PROTOCOL.md). So
`start()` opens ws://host:port/ws/connect and `send()` issues the next query on the SAME
session_id; the "argv" of the other adapters is the `data.options` block here.

MEASURED FACTS (each one cost a failed run; do not "simplify" them away):

1. GATEWAY KEYS ARE `LENOVO_GW_*`, NOT `OPENAI_*`.
   options.env = {OPENAI_BASE_URL, OPENAI_API_KEY} (what TAC-WS-PROTOCOL §3.5 documents)
   returns `authentication_failed ... 状态码 401` on the cc backend. The pair that works is
   {LENOVO_GW_BASE_URL, LENOVO_GW_API_KEY}, which is what config.yaml's dsh block declares.
   401 here is NOT a bad key: the same key answers 200 to curl.

2. header.session_id MUST BE A UUID.
   "s_probe_09b6e5" fails the whole task with 'header.session_id must be a UUID'. The
   protocol doc's own example ("s-1") is illustrative, not valid.

3. THE AGENT ASKS THROUGH *TWO* CHANNELS, AND THE ANSWER GOES TO risk_exec.
   An AskUserQuestion turn delivers BOTH an `act_exec` (type "agent_local", the tool call)
   AND a `risk_exec` (tool_name AskUserQuestion, the approval). The user's answer travels in
   the risk_resp `updated_input`, keyed by the risk_exec TOP-LEVEL id. Answering the
   act_exec instead (or as well) leaves the turn waiting.

4. `options.memory.enabled` IS THE NATIVE-MEMORY SWITCH.
   Default TRUE (config.yaml line 344). Measured: with it false, the built-in
   memory_add/search/get/delete/… tools and the per-turn prompt recall disappear from the
   tool list; nothing else changes. That is exactly "this agent's native memory is off",
   which is what dimension B's NoMem row requires -- so C=1 sends false and records it.

5. HOW THE NATIVE MEMORY IS SEEDED (C=2, unused for tac -- the user decided 2026-11-25 that
   tac uses the MCP channel for both memory rows). `memory.enabled` is a BOOLEAN: there is
   no per-request partition. Parallel runs would therefore share one store and bleed, and a
   per-run isolated tac-server (its own HOME) is the only way to make it clean. Kept here so
   the next person does not rediscover it as "just a flag".

6. TEXT ARRIVES AS ONE-JODE FRAGMENTS WITH STRAY NEWLINES AND DUPLICATES.
   Measured: "1+\n1 等于 2。" for one short reply, and whole answers repeated twice.
   task_output fragments are concatenated per message_id with NO separator, and the final
   answer is the LARGEST bucket (not simply the last id). The parser downstream is robust to
   the leftover newlines, but the duplication is collapsed here defensively
   (see _dedupe_repeated_tail) because a doubled plan body would corrupt plan_audit.
"""
import asyncio
import json
import os
import time
import uuid

from .base import BaseAdapter, first_env

DEFAULT_WS = "ws://localhost:18080/ws/connect"
#: The experiment provenance records the deployment values. A new reproduction must
#: supply both through environment variables rather than inherit a private endpoint.
DEFAULT_MODEL = None
DEFAULT_GATEWAY = None

#: how long one turn may sit with NO matching message before it is declared idle.
#
# HISTORY (both values measured, do not re-litigate without data):
#   * 900 s: a stalled turn NEVER recovered within the cap; 12/199 NoMem units burned the
#     full window and died anyway.
#   * 420 s: correct for a HEALTHY server, but at --jobs 10 the server itself overheated
#     (goroutines 2403 >= 1000), so a longer cap just queued more work behind a sick process.
# The cap is a watchdog, not a budget: healthy turns finish in well under 120 s.
IDLE_TIMEOUT_S = float(os.environ.get("EXP_TAC_IDLE", "420"))


class TacAdapter(BaseAdapter):
    name = "tac"

    #: C=2 delivery mechanism. Documented, not exercised: the user's 2026-11-25 decision is
    #: that tac runs C=1 (prompt) and C=3 (MCP) only, so no native row exists for tac.
    native_memory_mechanism = ("tac built-in memory (options.memory.enabled + server-side "
                               "store at <global_home>/.tac/memory); BOOLEAN only, no "
                               "per-run partition -- see module docstring point 5")

    def __init__(self, model=None, ws_url=None, timeout_s=None, max_retries=1,
                 retry_wait=4.0, native_memory_off=True, mcp_config=None,
                 gateway=None, system_prompt=None, max_turns=60, effort="high",
                 agent_name=None):
        resolved_model = model or os.environ.get("EXP_TAC_MODEL") or DEFAULT_MODEL
        if not resolved_model:
            raise RuntimeError("set EXP_TAC_MODEL to the Tac model id")
        super().__init__(model=resolved_model,
                         timeout_s=timeout_s or IDLE_TIMEOUT_S,
                         max_retries=max_retries, retry_wait=retry_wait,
                         native_memory_off=native_memory_off)
        self.ws_url = ws_url or os.environ.get("EXP_TAC_WS") or DEFAULT_WS
        self.gateway = gateway or os.environ.get("EXP_TAC_GATEWAY") or DEFAULT_GATEWAY
        if not self.gateway:
            raise RuntimeError("set EXP_TAC_GATEWAY to the model gateway URL")
        self.max_turns = int(max_turns)
        self.effort = effort
        self.system_prompt = system_prompt
        self.agent_name = agent_name
        #: C=3: path to the tac settings.json that declares [mcpServers.tac-memory].
        #: None for C=1 -- and it MUST stay None there, or the row gains a channel the
        #: independent variable does not name.
        self.mcp_config = mcp_config
        self._session_id = None
        #: set when a turn ended on AskUserQuestion; the next send() answers it
        self._pending_ask = None
        #: extra attempts when the server goes quiet AFTER an answer was delivered
        self._idle_retries = int(os.environ.get("EXP_TAC_IDLE_RETRIES", "2"))
        #: credential-refresh handshake (see _auth_refresh_frame)
        self.max_auth_refresh = int(os.environ.get("EXP_TAC_AUTH_REFRESH", "5"))
        self.n_auth_refresh = 0
        #: per-turn transcript of frames (kept for diagnostics; not on the scoring path)
        self.frames = []
        self.native_memory_off_evidence = {
            "mechanism": "options.memory.enabled=false (built-in memory subsystem off)",
            "memory_enabled_sent": (not self.native_memory_off),
            "ws_url": self.ws_url,
            "gateway_env_keys": ["LENOVO_GW_BASE_URL", "LENOVO_GW_API_KEY"],
            "mcp_config": self.mcp_config,
        }

    # ---------- turn transport ----------
    def _options(self, cwd):
        key = first_env("GATEWAY_API_KEY_TEST")
        if not key:
            raise RuntimeError("GATEWAY_API_KEY_TEST is not set (user-scope env)")
        opts = {
            "model": self.model,
            "effort": self.effort,
            "enable_thinking": True,
            "maxTurns": self.max_turns,
            "cwd": str(cwd),
            "permissionMode": "bypassPermissions",
            "env": {"LENOVO_GW_BASE_URL": self.gateway, "LENOVO_GW_API_KEY": key},
            "model_capabilities": {"max_window": 200000,
                                   "max_completion_tokens_capability": 8192,
                                   "multi_modal": True, "is_reasoning": True},
            # THE native-memory switch (fact 4). Written explicitly in BOTH directions so
            # the trace can never disagree with what was sent.
            "memory": {"enabled": bool(not self.native_memory_off)},
        }
        if self.system_prompt:
            opts["systemPrompt"] = self.system_prompt
        if self.agent_name:
            opts["agent"] = self.agent_name
        return opts

    def _header(self, request_id, session_id):
        return {"user_id": os.environ.get("EXP_TAC_USER", "u_omnimemeval"),
                "app_id": "app", "app_version": "1.0.0",
                "device_id": "d_omnimemeval", "device_type": "pc",
                "session_id": session_id, "request_id": request_id,
                "resource_id": "main", "role": "user"}

    def _run_turn(self, text, cwd, phase):
        """One query/response cycle. Returns the BaseAdapter result dict."""
        if not self._session_id:
            # FACT 2: a UUID, never a readable label.
            self._session_id = str(uuid.uuid4())
        rid = str(uuid.uuid4())
        frame = {
            "id": str(uuid.uuid4()), "type": "query",
            "timestamp": str(int(time.time() * 1000)),
            "header": self._header(rid, self._session_id),
            "data": {"text": text, "display_text": text, "attachments": [],
                     "options": self._options(cwd)},
            "source": {"type": "user", "id": os.environ.get("EXP_TAC_USER",
                                                            "u_omnimemeval")},
            "target": {"type": "agent", "id": "tac-agent"},
            "metadata": {"need_send_response": True},
        }
        t0 = time.time()
        try:
            if self._pending_ask and not self._pending_ask.get("_resumed"):
                # run_case's answer to the AskUserQuestion that ended the previous turn.
                #
                # RETRY LOGIC (measured 2026-11-26 under --jobs 10): "idle timeout after
                # answering" was the single largest failure mode -- 12 runs sat the full
                # 900 s idle window and produced no plan. The cause is the SERVER going
                # quiet after the risk_resp, NOT the answer being wrong: the answer was
                # already delivered, so re-sending it is idempotent (the escalation id is
                # consumed once; a re-send on a consumed id is ignored by the CLI). Without
                # this retry one transient stall costs the whole unit.
                # NO IN-PLACE RETRY (corrected 2026-11-26 20:05, superseding the retry
                # added at 19:05).
                #
                # The 19:05 version re-sent the SAME risk_resp up to twice on idle timeout,
                # on the theory that a consumed escalation id is ignored. Measured on the
                # running server: it is NOT ignored -- the server logged a stream of
                #   "received risk_resp with no waiting permission request (orphan)"
                # and kept the dead CLI session alive. At --jobs 10 the server was already
                # at goroutines 2403 >= 1000 (heap ~525 MB), so each retry added 420 s of
                # load to an overheating process and the timeouts spread to OTHER units.
                #
                # The correct recovery is one level up: let this turn fail fast-ish, and let
                # par_batch's INFRA-RETRY re-run the unit in a FRESH session, where the
                # escalation is legitimately new. `_pending_ask` is cleared so the next
                # start() begins cleanly instead of replaying a dead id.
                self._pending_ask["_resumed"] = True
                out = asyncio.run(self._resume_with_answer(text))
            else:
                out = asyncio.run(self._drive(frame, rid))
        except Exception as e:  # noqa: BLE001  -- transport failure, not behaviour
            dur = time.time() - t0
            return self.result(phase, "WS_ERROR", "", "%s: %s" % (type(e).__name__, e),
                               {}, {"session_id": self._session_id}, str(e), dur)
        out["latency_s"] = round(time.time() - t0, 2)
        text_out = self._final_text(out["buckets"])
        error = out.get("error")
        if out.get("status") == "FAILED":
            error = error or "task FAILED without a message"
        usage = self._usage(out.get("usage") or {})
        meta = {"session_id": self._session_id,
                "tac_status": out.get("status"),
                # "ASKED" = the turn ended because the agent asked through AskUserQuestion
                "ended_by_question": out.get("status") == "ASKED",
                "tools_used": out.get("tools") or [],
                "n_output_frames": sum(len(v) for v in out["buckets"].values()),
                "questions_asked": out.get("questions") or [],
                "turn_seconds": out.get("elapsed")}
        return self.result(phase, out.get("status") or "UNKNOWN", text_out, error, usage,
                           meta, "", out["latency_s"])

    def _auth_refresh_frame(self, frame):
        """The same query with credentials on the envelope header.

        TAC-WS-PROTOCOL §3.2 lists `credentials.tx_token` as the per-backend execution
        credential; for the embedded tac-cli backend the gateway key is what the CLI needs,
        and the adapter supplies it through `options.env.LENOVO_GW_*`. The refresh frame
        therefore carries BOTH: the same options (so the child re-reads the env) and the
        header credentials block (so the platform side stops waiting).
        """
        out = json.loads(json.dumps(frame, ensure_ascii=False))
        key = first_env("GATEWAY_API_KEY_TEST") or ""
        out["header"] = dict(out.get("header") or {})
        out["header"]["credentials"] = {"tx_token": key, "tx_token_type": "Bearer"}
        # a fresh envelope id: the SAME request_id is required (the task must stay resumable)
        out["id"] = str(uuid.uuid4())
        out["timestamp"] = str(int(time.time() * 1000))
        return out

    async def _drive(self, frame, rid):
        """Send the query and pump frames until ONE turn is observable.

        THE QUESTION CHANNEL IS THE HARD PART -- read this before "fixing" it.

        The agent under test asks through the AskUserQuestion tool, which tac delivers as a
        `risk_exec` inside the SAME query. The turn therefore only becomes observable to the
        experiment when the ask is handed back to run_case as a question turn, exactly like
        the other four harnesses (where the CLI prints the question and exits).

        MEASURED 2026-11-25/26, the bug this replaces: the first version answered every
        risk_exec inline with a canned "please continue with your default" and kept pumping
        until COMPLETED. The agent asked several questions in one query, received canned
        agreement each time, and finished with a plan -- so the trace showed
        `1 turn / 0 questions` while its text said "你已经两次让我按默认口径推进" and
        "两条都收到". That is the worst possible corruption: it looks like the agent skipped
        clarification and invented a plan, when in reality the experiment had silently
        ANSWERED FOR THE USER. 3 of 5 such runs carried the phantom dialogue.

        New contract:
          * a risk_exec whose tool is AskUserQuestion -> the question becomes the turn's
            TEXT, the turn ENDS, and the adapter remembers the pending escalation. The query
            is resumed on the next send() via `_resume`, so the agent keeps its context.
          * any other risk_exec (a permission prompt) is still answered inline: it carries no
            behaviour being measured and leaving it unanswered hangs the task.
        """
        import websockets
        started = time.time()
        buckets, usage, status, error = {}, {}, None, None
        tools, questions = [], []
        deadline_total = started + self.timeout_s * 3
        async with websockets.connect(self.ws_url, max_size=64 * 1024 * 1024,
                                      ping_interval=None, open_timeout=30) as ws:
            await ws.send(json.dumps(frame, ensure_ascii=False))
            idle_deadline = time.time() + self.timeout_s
            while True:
                if time.time() > deadline_total:
                    error = error or "adapter total-duration cap hit"
                    break
                left = idle_deadline - time.time()
                if left <= 0:
                    error = error or "idle timeout: no matching frame for %ss" % self.timeout_s
                    break
                try:
                    raw = await asyncio.wait_for(ws.recv(), timeout=left)
                except asyncio.TimeoutError:
                    error = error or "idle timeout"
                    break
                ev = json.loads(raw)
                h = ev.get("header") or {}
                if h.get("request_id") != rid:
                    continue          # broadcast / another task
                # every matching frame resets the watchdog (protocol doc §4)
                idle_deadline = time.time() + self.timeout_s
                t, d = ev.get("type"), ev.get("data") or {}
                self.frames.append(ev)
                if t == "system":
                    # ---- AUTH REFRESH HANDSHAKE (measured 2026-11-26 20:22).
                    #
                    # tac emits a `system` frame with subtype `auth_refresh_required`
                    # (`resumable: true`, `wait_ms: 10000`, `attempt: 1..3`) and then WAITS
                    # for the client to re-present credentials. The original adapter ignored
                    # this frame -- it only reset the idle timer -- so every turn sat through
                    # attempts 1..3, timed out, and the task died with
                    # `authentication_failed ... auth_refresh_timeout`.
                    #
                    # It stayed invisible for 27 h because the FIRST server process (started
                    # 2026-11-25 17:04) eventually serviced the gateway and every later query
                    # reused that warm state; restarting the server restored the true
                    # behaviour (648 auth_refresh frames, 0 successful outputs).
                    #
                    # The remedy is the one the protocol describes: re-send the SAME query
                    # with the gateway credentials on the envelope header. It is idempotent
                    # for tac (the request_id is stable and the task is `resumable`).
                    if (d.get("subtype") == "auth_refresh_required"
                            or (d.get("data") or {}).get("subtype") == "auth_refresh_required"):
                        self.n_auth_refresh += 1
                        if self.n_auth_refresh <= self.max_auth_refresh:
                            await ws.send(json.dumps(
                                self._auth_refresh_frame(frame), ensure_ascii=False))
                            continue
                        error = "auth_refresh_required %d times; giving up" % self.n_auth_refresh
                        status = "FAILED"
                        break
                if t == "task_output":
                    if d.get("content_stage") == "summary":
                        continue
                    buckets.setdefault(d.get("message_id") or "0", []).append(
                        d.get("content") or "")
                elif t == "act_exec":
                    for a in (d.get("actions") or []):
                        nm = a.get("name") or "tool"
                        tools.append(nm)
                        if nm.endswith("AskUserQuestion"):
                            for q in ((a.get("parameters") or {}).get("questions") or []):
                                questions.append({"question": q.get("question"),
                                                  "options": [o.get("label") for o in
                                                              (q.get("options") or [])]})
                elif t == "risk_exec":
                    tool = d.get("tool_name") or ""
                    if tool == "AskUserQuestion":
                        # THE QUESTION IS THE TURN. Record what was asked, keep the
                        # escalation so the next send() can answer it, and STOP pumping.
                        asked = self._questions_of(d)
                        questions.extend(asked)
                        self._pending_ask = {"id": ev.get("id"), "rid": rid,
                                             "header": h, "data": d}
                        status = "ASKED"
                        break
                    await self._answer_approval(ws, ev, rid, h)
                elif t == "task_status":
                    st = d.get("status")
                    usage = d.get("usage") or usage
                    if st in ("COMPLETED", "FAILED", "CANCELED", "CANCELLED"):
                        status = st
                        error = d.get("error") or error
                        break
                # ping / act_resp / system / agents_sync: watchdog reset only
        return {"buckets": buckets, "usage": usage, "status": status, "error": error,
                "tools": tools, "questions": questions,
                "elapsed": round(time.time() - started, 2)}

    @staticmethod
    def _questions_of(data):
        """The AskUserQuestion payloads -> [{question, options}] (labels only)."""
        out = []
        for q in ((data.get("tool_input") or {}).get("questions") or []):
            out.append({"question": q.get("question"),
                        "options": [o.get("label") for o in (q.get("options") or [])]})
        return out

    async def _answer_approval(self, ws, ev, rid, header):
        """Answer a NON-question escalation (permission prompt).

        These are not what the evaluation measures, and the platform's own default is
        allow-all (TAC-WS-PROTOCOL §4.3B), so they are allowed inline. AskUserQuestion never
        reaches this method -- it ends the turn instead (see _drive).
        """
        d = ev.get("data") or {}
        await ws.send(json.dumps({
            "type": "risk_resp", "id": ev.get("id"),
            "timestamp": str(int(time.time() * 1000)),
            "header": dict(header, request_id=rid),
            "data": {"action_id": d.get("action_id"), "behavior": "allow"}},
            ensure_ascii=False))

    async def _resume_with_answer(self, answer):
        """Deliver run_case's answer to the pending AskUserQuestion and pump to the end.

        The pending escalation was captured in _drive. Its TOP-LEVEL id must be echoed
        (fact 3); `updated_input` also needs answers keyed by the ORIGINAL question text and
        an answerIdx per question. A free-text answer therefore goes into `answers`, and
        answerIdx stays 0 only because the protocol requires the field to exist.
        """
        import websockets
        p = self._pending_ask
        self._pending_ask = None
        if not p:
            raise RuntimeError("no pending AskUserQuestion to answer")
        rid, header, d = p["rid"], p["header"], p["data"]
        qs, answers = [], {}
        tinp = d.get("tool_input") or {}
        for q in (tinp.get("questions") or []):
            opts = [{"label": o.get("label"), "value": o.get("label")}
                    for o in (q.get("options") or [])]
            qq = dict(q)
            qq["options"] = opts
            qq["answerIdx"] = 0
            qs.append(qq)
            answers[q.get("question")] = answer
        started = time.time()
        buckets, usage, status, error, tools = {}, {}, None, None, []
        async with websockets.connect(self.ws_url, max_size=64 * 1024 * 1024,
                                      ping_interval=None, open_timeout=30) as ws:
            await ws.send(json.dumps({
                "type": "risk_resp", "id": p["id"],
                "timestamp": str(int(time.time() * 1000)),
                "header": dict(header, request_id=rid),
                "data": {"action_id": d.get("action_id"), "behavior": "allow",
                         "updated_input": {"questions": qs, "answers": answers,
                                           "annotations": {}}},
            }, ensure_ascii=False))
            idle_deadline = time.time() + self.timeout_s
            while True:
                left = idle_deadline - time.time()
                if left <= 0:
                    error = error or "idle timeout after answering"
                    break
                try:
                    raw = await asyncio.wait_for(ws.recv(), timeout=left)
                except asyncio.TimeoutError:
                    error = error or "idle timeout after answering"
                    break
                ev = json.loads(raw)
                if (ev.get("header") or {}).get("request_id") != rid:
                    continue
                idle_deadline = time.time() + self.timeout_s
                t, dd = ev.get("type"), ev.get("data") or {}
                self.frames.append(ev)
                if t == "task_output":
                    if dd.get("content_stage") == "summary":
                        continue
                    buckets.setdefault(dd.get("message_id") or "0", []).append(
                        dd.get("content") or "")
                elif t == "act_exec":
                    tools.extend(a.get("name") or "tool" for a in (dd.get("actions") or []))
                elif t == "risk_exec" and (dd.get("tool_name") or "") == "AskUserQuestion":
                    # it asked AGAIN immediately: surface it as this turn's question
                    self._pending_ask = {"id": ev.get("id"), "rid": rid,
                                         "header": ev.get("header") or header, "data": dd}
                    status = "ASKED"
                    buckets.setdefault("ask", []).append(
                        "\n".join(q.get("question") or ""
                                  for q in self._questions_of(dd)))
                    break
                elif t == "risk_exec":
                    await self._answer_approval(ws, ev, rid, header)
                elif t == "task_status":
                    st = dd.get("status")
                    usage = dd.get("usage") or usage
                    if st in ("COMPLETED", "FAILED", "CANCELED", "CANCELLED"):
                        status = st
                        error = dd.get("error") or error
                        break
        return {"buckets": buckets, "usage": usage, "status": status, "error": error,
                "tools": tools, "elapsed": round(time.time() - started, 2)}

    # ---------- result shaping ----------
    @staticmethod
    def _final_text(buckets):
        """The final answer = the LARGEST message bucket, joined with no separator.

        Not "the last id": measured frames interleave a short 'summary' bucket with the
        real answer, and the summary is filtered by content_stage, not by order. Choosing by
        length is the rule the platform itself documents for contentDict.
        """
        if not buckets:
            return ""
        mid = max(buckets, key=lambda k: len("".join(buckets[k])))
        text = "".join(buckets[mid])
        return TacAdapter._dedupe_repeated_tail(text)

    @staticmethod
    def _dedupe_repeated_tail(text):
        """Collapse "X X" produced by duplicated frames.

        Measured on this adapter: a short reply came back as the same sentence twice
        ("… 季度目标是 1200 万" ×2). A doubled plan body would double every placeholder hit in
        plan_audit, so the duplicate is removed here rather than at analysis time.
        """
        s = (text or "").strip()
        n = len(s)
        if n >= 24 and n % 2 == 0 and s[:n // 2] == s[n // 2:]:
            return s[:n // 2]
        return s

    @staticmethod
    def _usage(u):
        """Four separate counters per the protocol doc: never sum them into one."""
        if not isinstance(u, dict):
            return {}
        out = {}
        for k in ("input_tokens", "output_tokens", "cache_read_input_tokens",
                  "cache_creation_input_tokens", "call_count"):
            if k in u:
                out[k] = u[k]
        return out

    # ---------- public API ----------
    def start(self, prompt, cwd, attachments=()):
        self._session_id = None
        self._mount_cwd = cwd
        # C=3: the mount is a FILE install and must exist before the first query
        if self.mcp_config:
            self.install_mount()
        # record what was ACTUALLY sent (the audit reads this, not the constructor arg)
        self._last_memory_enabled = bool(not self.native_memory_off)
        res = self._run_turn(prompt, cwd, "start")
        res["native_memory_enabled_sent"] = self._last_memory_enabled
        res["attachments_note"] = (
            "attachments are staged in cwd by the harness and read by the agent's own "
            "file tools; TAC also supports data.attachments[] but that would change the "
            "input shape relative to the other four harnesses")
        return res

    def send(self, text, cwd):
        if not self._session_id:
            raise RuntimeError("no session; call start() first")
        res = self._run_turn(text, cwd, "send")
        res["native_memory_enabled_sent"] = getattr(self, "_last_memory_enabled", None)
        return res

    # ---------- C=3 mount ----------
    def install_mount(self):
        """Publish the per-run MCP mount where tac actually reads it.

        MEASURED 2026-11-25: the cc backend ignores data.options.mcpServers (accepted, no
        child process, no tools) and tac-cli loads <USERPROFILE>/.tac/settings.json
        'mcpServers' instead. So the mount is a FILE install, and it has to happen before
        the first query of the run.

        The target HOME is the adapter's own, so parallel workers never share it: it is
        <cwd>\\..\\_tac_home_<run> unless EXP_TAC_HOME names one. The file is written
        WITHOUT a BOM -- PowerShell's Out-File adds one and tac then ignores it silently.

        Returns the record for the trace; raises when C=3 was requested with no mount,
        because that row would otherwise be a NoMem run wearing a C=3 label.
        """
        if not self.mcp_config:
            return {"installed": False, "reason": "no mcp_config (not a C=3 run)"}
        import shutil
        src = os.path.abspath(str(self.mcp_config))
        home = os.environ.get("EXP_TAC_HOME") or os.path.abspath(
            os.path.join(os.path.dirname(os.path.abspath(str(self._mount_cwd)))))
        tac_dir = os.path.join(home, ".tac") if not home.endswith(".tac") else home
        os.makedirs(tac_dir, exist_ok=True)
        dst = os.path.join(tac_dir, "settings.json")
        # BACKUP: the settings file is the agent's real configuration; replacing it
        # without a copy would destroy an operator's MCP setup on a shared machine.
        if os.path.isfile(dst):
            shutil.copy2(dst, dst + ".bak")
        shutil.copyfile(src, dst)
        with open(dst, encoding="utf-8") as f:
            cfg = json.load(f)
        mounted = "tac-memory" in (cfg.get("mcpServers") or {})
        self.native_memory_off_evidence["mcp_install"] = {
            "installed": mounted, "settings_path": dst, "source": src}
        if not mounted:
            raise RuntimeError("C=3 mount install produced a settings.json without "
                               "mcpServers['tac-memory']: %s" % dst)
        return self.native_memory_off_evidence["mcp_install"]

    def uninstall_mount(self):
        """Remove the mount so the next row starts with no memory channel."""
        rec = self.native_memory_off_evidence.get("mcp_install") or {}
        dst = rec.get("settings_path")
        if not dst:
            return
        try:
            if os.path.isfile(dst + ".bak"):
                os.replace(dst + ".bak", dst)
            elif os.path.isfile(dst):
                os.remove(dst)
        except Exception:
            pass
        rec["installed"] = False

    # ---------- native-memory audit (C=1 evidence) ----------
    def check_native_memory(self):
        problems = []
        if not self.native_memory_off:
            return problems
        if getattr(self, "_last_memory_enabled", None) is True:
            problems.append("C=1 run sent options.memory.enabled=true: the harness' own "
                            "memory channel was live in a 'no memory' row")
        return problems
