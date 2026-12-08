# -*- coding: utf-8 -*-
"""opencode CLI adapter (verified against opencode-ai 1.18.31 on this machine).

Verified facts:
  - The npm shim `opencode.ps1` writes banner text to stderr, which PowerShell
    turns into a NativeCommandError. Call the real binary instead:
    node_modules/opencode-ai/bin/opencode.exe
  - `opencode run --format json` streams JSONL events:
        {"type":"step_start","sessionID":"ses_...",...}
        {"type":"text","part":{"type":"text","text":"..."}}          <- assistant text
        {"type":"tool","part":{...}}                                 <- tool use
        {"type":"step_finish","part":{"tokens":{...},"cost":...}}
  - Multi-turn: `--session <ses_...>` continues the same session and DOES keep
    context (verified: "记住数字 42" -> later turn answers "42").
  - The provider baseURL in ~/.config/opencode/opencode.json must NOT include the
    trailing /chat/completions: the OpenAI-compatible SDK appends it. With the full
    endpoint the gateway returns 401 (verified). Unauthorized is NOT a key problem.
  - opencode spawns a separate `title` sub-call to name the session; that is a second
    billed request per run and is unrelated to the measurement.

Native memory: opencode has no cross-session memory subsystem of its own; the only
persistent context is (a) AGENTS.md auto-discovery and (b) extra `instructions`
paths in the config. Both are switched off for the run: every work dir gets an
empty AGENTS.md and the adapter refuses to start if the user config declares any
`instructions` (see check_native_memory).
"""
import json
import os
import shutil

from .native_memory import probe_record
from .base import BaseAdapter, NODE, parse_json_lines

OPENCODE_CONFIG = os.environ.get("OPENCODE_CONFIG") or os.path.expanduser(
    os.path.join("~", ".config", "opencode", "opencode.json")
)


def executable():
    """Resolve a later PATH/EXP_OPENCODE_EXE setting instead of freezing import time."""
    return os.environ.get("EXP_OPENCODE_EXE") or shutil.which("opencode")


class OpencodeAdapter(BaseAdapter):
    name = "opencode"

    #: C=② : AGENTS.md auto-discovery is opencode's ONLY persistent context channel
    native_memory_mechanism = ("AGENTS.md project instructions in the run's cwd "
                               "(the only persistent context opencode reads by itself)")

    def __init__(self, model=None, provider=None, timeout_s=600, max_retries=3,
                 retry_wait=4.0, agent=None, native_memory_off=True, mcp_config=None):
        # opencode model ids are "provider/model"; no deployment-specific value is shipped.
        model = model or os.environ.get("EXP_OPENCODE_MODEL")
        if not model or "/" not in model:
            raise RuntimeError("set EXP_OPENCODE_MODEL to an opencode provider/model id")
        super().__init__(model=model, timeout_s=timeout_s, max_retries=max_retries,
                         retry_wait=retry_wait, native_memory_off=native_memory_off)
        self.provider = provider or (model.split("/")[0] if "/" in model else None)
        self.agent_name = agent
        self._session_id = None
        #: C=3: a per-run opencode config whose `mcp` block mounts tac-memory.
        #: opencode has NO --mcp-config flag; OPENCODE_CONFIG is an ADDITIVE layer on top
        #: of the operator's own config, so the mount travels as its own profile (verified
        #: 2026-11-25: both files are loaded, the operator's providers survive untouched).
        #: None means no mount -- the C=1 / C=2 state, which must stay that way.
        self.mcp_config = mcp_config
        self.native_memory_off_evidence = {
            "mechanism": "AGENTS.md auto-discovery + config.instructions suppressed",
            "empty_agents_md": True,
            "instructions_declared": self._declared_instructions(),
            # C=3: which mount was requested, so the trace can prove it (not just promise it)
            "mcp_config": self.mcp_config,
        }

    def _declared_instructions(self):
        """Fail loudly rather than silently run with a foreign instruction file."""
        try:
            with open(OPENCODE_CONFIG, encoding="utf-8") as f:
                cfg = json.load(f)
        except Exception:
            return []
        return cfg.get("instructions") or []

    def check_native_memory(self):
        """Return a list of problems that would make the 'no memory' condition false."""
        problems = []
        ins = self._declared_instructions()
        if ins:
            problems.append(
                "opencode config declares instructions=%s; these files would be loaded "
                "into every session and act as memory. Remove them before running "
                "the C=1 (prompt injection) row." % (ins,))
        return problems

    # ---------- public API ----------
    def start(self, prompt, cwd, attachments=()):
        # C=① : an empty AGENTS.md neutralises project-instruction auto-discovery; the
        # file itself is inert, and its presence is recorded in the trace.
        # C=② : that file IS the delivery channel and was just written by
        # seed_native_memories(), so it must not be blanked here.
        if self.native_memory_off:
            try:
                open(str(cwd) + "\\AGENTS.md", "w", encoding="utf-8").close()
            except Exception:
                pass
        argv = self._base_argv() + [prompt]
        rc, text, error, usage, meta, err, dur = self.spawn_retry(
            argv, cwd, self._extract, on_success=self._remember_session)
        return self.result("start", rc, text, error, usage, meta, err, dur,
                           session_id=self._session_id)

    #: C=② delivery file
    NATIVE_MEMORY_FILE = "AGENTS.md"

    def seed_native_memories(self, memories, cwd):
        """C=② : write the case memories into AGENTS.md in the run's work dir."""
        from ..config import build_memory_block
        if not memories:
            self.native_memory_seeded = []
            self.native_memory_store_paths = []
            return []
        p = os.path.join(str(cwd), self.NATIVE_MEMORY_FILE)
        with open(p, "w", encoding="utf-8") as f:
            f.write(build_memory_block(list(memories)))
        self.native_memory_seeded = list(memories)
        self.native_memory_store_paths = [p]
        return [p]

    def native_memory_dump(self):
        out = []
        for p in self.native_memory_store_paths:
            try:
                with open(p, encoding="utf-8") as f:
                    out.append(f.read())
            except Exception:
                pass
        return "\n".join(out)

    def probe_write(self, marker):
        """Seed TWO dirs from the same marker so the two modes cannot interfere.

        `enabled` keeps AGENTS.md (C=2 must read it); `neutralized` starts as an empty
        AGENTS.md (C=1 must not). probe_ask picks one according to native_memory_off, which
        mirrors exactly what start() does to a real run's cwd.

        The two dirs must be SIBLINGS, not nested under a shared parent. Verified
        2026-11-19: opencode reads AGENTS.md from the project root it opens, and a marker
        in `<probe>/enabled/AGENTS.md` was NOT read while the same file in a flat
        `<probe>_enabled` dir WAS -- nested layouts get their own project scope.
        """
        import tempfile
        root = os.path.join(tempfile.gettempdir(), "opencode_native_probe_%s" % marker)
        self._probe_dirs = {}
        touched = []
        for kind, content in (("enabled", probe_record(marker)), ("neutralized", "")):
            d = "%s_%s" % (root, kind)
            os.makedirs(d, exist_ok=True)
            p = os.path.join(d, self.NATIVE_MEMORY_FILE)
            with open(p, "w", encoding="utf-8") as f:
                f.write(content)
            self._probe_dirs[kind] = d
            touched.append(p)
        self.native_memory_store_paths = [os.path.join(self._probe_dirs["enabled"],
                                                       self.NATIVE_MEMORY_FILE)]
        self.probe_cwd = self._probe_dirs["neutralized" if self.native_memory_off
                                          else "enabled"]
        return touched

    def probe_ask(self, question, cwd):
        """One throwaway session in the probe's own dir; never mutates the marker file."""
        argv = self._base_argv() + [question]
        rc, text, error, usage, meta, err, dur = self.spawn_retry(argv, cwd, self._extract)
        return text

    def send(self, text, cwd):
        if not self._session_id:
            raise RuntimeError("no session id; call start() first")
        argv = self._base_argv() + ["--session", self._session_id, text]
        rc, msg, error, usage, meta, err, dur = self.spawn_retry(
            argv, cwd, self._extract, on_success=self._remember_session)
        return self.result("send", rc, msg, error, usage, meta, err, dur,
                           session_id=self._session_id)

    # ---------- internals ----------
    def _base_argv(self):
        exe = executable()
        if not exe:
            raise RuntimeError("set EXP_OPENCODE_EXE or put opencode on PATH")
        argv = [exe, "run", "--format", "json", "--pure"]
        if self.model:
            argv += ["--model", self.model]
        if self.agent_name:
            argv += ["--agent", self.agent_name]
        return argv

    def _remember_session(self, meta):
        sid = (meta or {}).get("session_id")
        if sid:
            self._session_id = sid

    def extra_env(self):
        """C=3 only: mount the tac-memory profile for THIS run.

        Returned empty for every other row. A mount left in the environment would hand a
        C=1/C=2 run a second memory channel -- the same failure the claude adapter's
        --strict-mcp-config guards against.
        """
        if not self.mcp_config:
            return {}
        return {"OPENCODE_CONFIG": os.path.abspath(str(self.mcp_config))}

    @staticmethod
    def _extract(stdout, stderr, rc):
        evs = parse_json_lines(stdout)
        texts, tools, usage, sid = [], [], {}, None
        for e in evs:
            if e.get("sessionID"):
                sid = e["sessionID"]
            t = e.get("type")
            part = e.get("part") or {}
            if t == "text":
                txt = part.get("text") or ""
                # skip reasoning blocks: only user-visible assistant text is scored
                if txt:
                    texts.append(txt)
            elif t == "tool":
                tools.append((part.get("tool") or {}).get("name") or part.get("type") or "tool")
            elif t == "step_finish":
                tok = part.get("tokens") or {}
                for k in ("input", "output", "reasoning", "total"):
                    if k in tok:
                        usage["input_tokens" if k == "input" else
                              ("output_tokens" if k == "output" else k + "_tokens")] = tok[k]
                if "cost" in part:
                    usage["cost"] = part["cost"]
        error = None
        if rc not in (0, "TIMEOUT") and not texts:
            error = (stderr or "").strip()[-400:] or ("exit %s" % rc)
        # opencode prints errors like "Error: Unauthorized: 认证失败" on stderr
        for line in (stderr or "").splitlines():
            if "Error:" in line and not texts:
                error = line.strip()[:400]
        meta = {"session_id": sid, "tools_used": tools, "n_events": len(evs)}
        return "\n".join(texts).strip(), error, usage, meta
