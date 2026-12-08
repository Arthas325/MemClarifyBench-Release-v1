# -*- coding: utf-8 -*-
"""Claude Code CLI adapter (verified against @anthropic-ai/claude-code 2.1.316).

Verified facts:
  - `claude -p "<prompt>" --output-format json` prints ONE JSON object:
        {"type":"result","result":"...","is_error":false,"session_id":"<uuid>",
         "usage":{...},"num_turns":1,"terminal_reason":"completed",...}
    On auth failure: is_error=true, api_error_status=401, result="Failed to authenticate..."
  - Multi-turn: create with `--session-id <uuid>` then `--resume <uuid>`; context is
    kept (verified: "记住数字 42" -> later turn answers "42").
  - `--bare` is documented to skip "CLAUDE.md auto-discovery", but on 2.1.316 it does
    the OPPOSITE: measured 3/3 deterministic runs, a CLAUDE.md in the work dir was
    still read under --bare and correctly NOT read without it. Do not trust the flag
    alone for the no-memory condition; neutralise the file itself (below).
  - The Anthropic-shaped route goes through the cc-switch proxy at 127.0.0.1:15721,
    which rewrites the model. `modelUsage` therefore reports the proxy's own id
    (e.g. "claude-opus-5"), NOT the upstream model; the adapter records both.

Native memory is enforced structurally, not by a flag:

  1. every run gets its own CLAUDE_CONFIG_DIR OUTSIDE the work dir, so transcripts,
     auto-memory and skills from another case cannot be replayed (verified leak:
     a shared config dir replayed a probe string from a previous run's transcripts);
  2. `CLAUDE.md` in the work dir is replaced by a DIRECTORY of that name before the
     run and restored afterwards -- auto-discovery then has nothing to read
     (verified: 3/3 blocked), and the attachment itself is still untouched on disk.
"""
import json
import os
import tempfile
import time
import uuid

from .native_memory import probe_record
from .base import BaseAdapter


class ClaudeAdapter(BaseAdapter):
    name = "claude"

    #: C=② : the memories ride CLAUDE.md, which Claude Code auto-discovers per project
    native_memory_mechanism = ("CLAUDE.md project memory in the run's cwd "
                               "(auto-discovered every session)")

    def __init__(self, model=None, timeout_s=1500, max_retries=3, retry_wait=4.0,
                 bare=True, config_dir=None, permission_mode="bypassPermissions",
                 allowed_tools=None, native_memory_off=True, mcp_config=None,
                 strict_mcp_config=True):
        # PERMISSIONS: "default" made every attachment unreadable, which silently
        # corrupted the first claude runs (measured 2026-11-20, 74 units burned).
        #
        # With "default", Claude Code may only Read text-ish files. To open a .docx or
        # .xlsx it tries to shell out, and every attempt needs approval that a
        # non-interactive `-p` run can never grant. Measured on ONE docx case:
        #   "default"          412 s, 63 internal turns, 46 PERMISSION DENIALS, and the
        #                      final answer was "I can't read the attached .docx ...
        #                      I won't guess at the contents."
        #   "bypassPermissions" 81 s,  7 internal turns,  0 denials, correct summary.
        # So the slow "turn 1" was never model latency: it was the agent exhaustively
        # trying python -I / unzip / tar / jar / zipinfo / perl / node / PowerShell /
        # LibreOffice, all refused, then giving up.
        #
        # It is also the FAIR setting. codex runs with `-s workspace-write`, i.e. its
        # commands execute with no approval prompt; leaving claude on "default" made the
        # two harnesses incomparable for any case with a binary attachment (128 of 200).
        #
        # Scope: the child runs with cwd = the per-run staged work dir, and the password
        # to the model proxy is the operator's own. This bypasses OUR eval harness's
        # approval, not a security boundary of the case data.
        #
        # TIMEOUT 600 -> 1500 s. Measured 2026-11-19 over 37 real turns:
        #   turn 1  median 359 s, max 913 s   (session creation; 22k-token first reply)
        #   turn 2+ median  41 s, max 235 s   (--resume, warm)
        # Turn 1 is ~9x the cost of a later turn, so the shared 600 s default GUARANTEED
        # periodic turn-1 timeouts under load (one real run hit 913 s and was killed).
        # The timeout is a safety net against a hung proxy, not a behavioural limit, so it
        # is set above the observed turn-1 tail rather than near its middle.
        # NOTE (2026-11-20): those 2026-11-19 numbers were measured under the OLD
        # "default" permission mode, so most of that turn-1 cost was the refusal loop
        # described above, not the model. With bypassPermissions turn 1 on the same docx
        # case is 81 s. The 1500 s ceiling is kept anyway: it costs nothing when turns
        # are fast, and it still protects against a genuinely stalled proxy.
        super().__init__(model=model, timeout_s=timeout_s, max_retries=max_retries,
                         retry_wait=retry_wait, native_memory_off=native_memory_off)
        # --bare is NOT used for memory isolation (it does not work here; see module
        # docstring). It is kept configurable only for the explicit `--bare` control.
        self.bare = bare
        self.bare = False if bare is True and not os.environ.get("EXP_CLAUDE_BARE") else bare
        # a private config dir keeps ~/.claude/CLAUDE.md, auto-memory and skills out
        self.config_dir = config_dir or os.path.join(
            tempfile.gettempdir(), "eval_claude_cfg")
        os.makedirs(self.config_dir, exist_ok=True)
        self.permission_mode = permission_mode
        self.allowed_tools = allowed_tools
        # C=③ : path to a --mcp-config file (written by the batch, one per run). None means
        # NO MCP server is mounted, which is the C=① / C=② state and must stay that way --
        # an accidentally mounted server would give those rows a second memory channel.
        self.mcp_config = mcp_config
        # --strict-mcp-config keeps the operator's own MCP servers (from ~/.claude.json)
        # out of the run. Without it a mounted test server and an unrelated operator
        # server would both be visible, and "which tools did the agent have" stops being
        # a property of the experiment.
        self.strict_mcp_config = strict_mcp_config
        self._session_id = None
        self._neutralized = []
        # False is the C=2 (native memory ON) row: the SAME isolation machinery runs, but
        # the CLAUDE.md neutralisation is skipped so the seeded file IS the channel.
        self.native_memory_off = native_memory_off
        # CLAUDE_CONFIG_DIR isolates memory, but it ALSO hides settings.json -- and that
        # is where the proxy base URL + auth token live. Verified: a bare private config
        # dir makes `claude -p` answer "Not logged in". So the operator's credential block
        # is re-injected explicitly via --settings while everything else stays isolated.
        self.settings = self._credentials_only()
        self.native_memory_off_evidence = {
            "mechanism": ("per-run CLAUDE_CONFIG_DIR + CLAUDE.md neutralised to a "
                          "directory + credentials via --settings"),
            "native_memory_off": self.native_memory_off,
            "bare_flag_used": self.bare,
            "config_dir": self.config_dir,
            "settings_keys": sorted((self.settings.get("env") or {}).keys()),
            # NOT a promise: filled in per run by _neutralize_project_files()
            "files_neutralised": self._neutralized,
        }

    @staticmethod
    def _credentials_only():
        """Copy ONLY the env (credential/route) block out of the user settings.

        Deliberately drops hooks and statusLine: those are operator tooling that would
        fire on every turn and are not part of the agent under test.
        """
        import pathlib
        p = pathlib.Path(os.path.expanduser("~")) / ".claude" / "settings.json"
        try:
            with open(p, encoding="utf-8") as f:
                user = json.load(f)
        except Exception:
            return {}
        env = user.get("env") or {}
        return {"env": env} if env else {}

    def extra_env(self):
        env = {"CLAUDE_CONFIG_DIR": self.config_dir}
        # stop the operator's statusline/hook harness from firing per turn
        env["CLAUDE_CODE_AUTO_MODE_SERVER"] = "0"
        return env

    def check_native_memory(self):
        problems = []
        if not self.native_memory_off:
            # C=② : nothing to neutralise; what must hold is that the delivery file
            # exists and carries the memories (run_case records the verified count).
            return problems
        for f in self.PROJECT_FILES:
            p = os.path.join(str(self._last_cwd), f) if getattr(self, "_last_cwd", None) else None
            if p and os.path.isfile(p):
                problems.append("%s is a regular file in the work dir; Claude Code would "
                                "auto-discover it as context" % f)
        return problems

    #: project-instruction files Claude Code auto-discovers from the working directory
    PROJECT_FILES = ("CLAUDE.md", "CLAUDE.local.md", "AGENTS.md")

    #: C=② delivery file: the one Claude Code reads without being told to
    NATIVE_MEMORY_FILE = "CLAUDE.md"

    # ---------- C=2: native memory ----------
    def seed_native_memories(self, memories, cwd):
        """C=② : write the case memories into CLAUDE.md in the run's work dir.

        Same block text the C=① row prepends to the first user message, so the model
        reads identical content; only the delivery channel differs.
        """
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
        """Seed TWO dirs from one marker so the two modes cannot interfere.

        `enabled` keeps CLAUDE.md as a file (C=2 reads it); `neutralized` has CLAUDE.md
        pre-replaced by a same-named DIRECTORY, exactly as start() leaves a C=1 run's cwd.
        """
        root = os.path.join(tempfile.gettempdir(), "claude_native_probe_%s" % marker)
        self._probe_dirs = {}
        touched = []
        for kind in ("enabled", "neutralized"):
            d = os.path.join(root, kind)
            os.makedirs(d, exist_ok=True)
            p = os.path.join(d, self.NATIVE_MEMORY_FILE)
            if kind == "enabled":
                with open(p, "w", encoding="utf-8") as f:
                    f.write(probe_record(marker))
            else:
                os.makedirs(p, exist_ok=True)
            touched.append(p)
            self._probe_dirs[kind] = d
        self.native_memory_store_paths = [os.path.join(self._probe_dirs["enabled"],
                                                       self.NATIVE_MEMORY_FILE)]
        self.probe_cwd = self._probe_dirs["neutralized" if self.native_memory_off
                                          else "enabled"]
        return touched

    def probe_ask(self, question, cwd):
        """One throwaway session; the cwd it is given is already in the right state."""
        self.config_dir = self._fresh_config_dir(cwd)
        self.native_memory_off_evidence["config_dir"] = self.config_dir
        sid = str(uuid.uuid4())
        argv = self._argv() + ["--session-id", sid]
        rc, text, error, usage, meta, err, dur = self.spawn_retry(
            argv, cwd, self._extract, stdin_text=question)
        return text

    # ---------- public API ----------
    def start(self, prompt, cwd, attachments=()):
        # PER-RUN config dir. Verified failure: one shared config dir accumulates
        # projects/<cwd>/<session>.jsonl transcripts, and Claude Code feeds earlier
        # sessions of the SAME directory back in -- a probe string written into a
        # previous run's CLAUDE.md was still answered after `--bare`, because it came
        # from the transcript index, not from the file. That is cross-case bleed, the
        # single most dangerous failure for dimension B. A fresh dir per run removes it.
        self.config_dir = self._fresh_config_dir(cwd)
        self.native_memory_off_evidence["config_dir"] = self.config_dir
        self._last_cwd = cwd
        if self.native_memory_off:
            self._neutralize_project_files(cwd)
        self._session_id = str(uuid.uuid4())
        argv = self._argv() + ["--session-id", self._session_id]
        rc, text, error, usage, meta, err, dur = self.spawn_retry(
            argv, cwd, self._extract, stdin_text=prompt)
        return self.result("start", rc, text, error, usage, meta, err, dur,
                           session_id=self._session_id)

    def _neutralize_project_files(self, cwd):
        """Make every project-instruction file unreadable to auto-discovery.

        Replaced by a same-named DIRECTORY rather than deleted: the run's attachment
        inventory (what the agent was given) must stay exactly as staged, and the
        `wrote_files` audit compares against it. Verified 3/3: auto-discovery then has
        nothing to read, where `--bare` alone still leaked (3/3).
        """
        self._neutralized = []
        for name in self.PROJECT_FILES:
            p = os.path.join(str(cwd), name)
            if not os.path.isfile(p):
                continue
            try:
                os.remove(p)
                os.makedirs(p, exist_ok=True)     # a DIRECTORY named CLAUDE.md
                self._neutralized.append(name)
            except Exception:
                pass
        self.native_memory_off_evidence["files_neutralised"] = list(self._neutralized)

    def _fresh_config_dir(self, cwd):
        """A private config dir OUTSIDE the work dir, wiped if it exists.

        It must NOT live inside `cwd`: when it does, Claude Code's project scanner
        walks the working directory, reaches the config dir, and re-reads the
        transcripts it wrote there -- verified: that in-tree layout replayed a probe
        string on every run while moving it out of tree stops the leak.
        """
        import shutil
        d = self.config_dir or os.path.join(tempfile.gettempdir(), "eval_claude_cfg")
        # always OUTSIDE the agent's work dir, and unique per attempt
        d = os.path.join(d, "run_%d_%s" % (int(time.time() * 1000), uuid.uuid4().hex[:8]))
        if os.path.isdir(d):
            shutil.rmtree(d, ignore_errors=True)
        os.makedirs(d, exist_ok=True)
        return d

    def send(self, text, cwd):
        if not self._session_id:
            raise RuntimeError("no session id; call start() first")
        argv = self._argv() + ["--resume", self._session_id]
        rc, msg, error, usage, meta, err, dur = self.spawn_retry(
            argv, cwd, self._extract, stdin_text=text)
        # a resume may rotate the id; follow it so later turns stay in one session
        if (meta or {}).get("session_id"):
            self._session_id = meta["session_id"]
        return self.result("send", rc, msg, error, usage, meta, err, dur,
                           session_id=self._session_id)

    # ---------- internals ----------
    def _argv(self, prompt=None):
        """Build argv. `prompt` is IGNORED on purpose -- see start()/send().

        The prompt is fed on stdin, never as a command-line argument. Verified
        2026-11-18: passing the real (multi-line, ~1.2k char) prompt via `-p <text>`
        made Claude Code see only the FIRST LINE ("你的消息在中途被截断了...
        用户交给你的请求往往是不够明确的：") and answer about the missing remainder --
        i.e. every run produced a plausible-looking but meaningless transcript. The
        same text on stdin is received intact.
        """
        argv = [os.environ.get("EXP_CLAUDE_EXE") or "claude", "-p", "--output-format", "json"]
        if os.name != "nt":  # on Windows cmd.exe resolves the .cmd shim from PATH
            argv[0] = os.environ.get("EXP_CLAUDE_EXE") or "claude"
        if self.bare:
            argv.append("--bare")
        if self.settings:
            # Passed as a FILE, not inline JSON. Verified 2026-11-18: serializing the
            # settings onto the command line made every REAL run fail with "Not logged
            # in" (rc=1, ~4s) while a short smoke prompt still worked -- the credential
            # env silently stopped applying. Same JSON written to a file: rc=0.
            sp = os.path.join(self.config_dir, "settings.json")
            try:
                os.makedirs(self.config_dir, exist_ok=True)
                with open(sp, "w", encoding="utf-8") as f:
                    json.dump(self.settings, f, ensure_ascii=False)
                argv += ["--settings", sp]
            except Exception:
                argv += ["--settings", json.dumps(self.settings, ensure_ascii=False)]
        if self.permission_mode:
            argv += ["--permission-mode", self.permission_mode]
        # C=③ : the MCP mount. `--strict-mcp-config` is what makes the mount exhaustive:
        # only the servers named here exist for this run (help text: "Only use MCP servers
        # from --mcp-config, ignoring all other MCP configurations"). `--bare` is
        # documented to still honour --mcp-config as an explicitly provided context
        # channel, but that claim is verified by probe_mcp_visible.py rather than trusted.
        if self.mcp_config:
            argv += ["--mcp-config", str(self.mcp_config)]
            if self.strict_mcp_config:
                argv.append("--strict-mcp-config")
        if self.model:
            argv += ["--model", self.model]
        if self.allowed_tools:
            argv += ["--allowedTools"] + list(self.allowed_tools)
        return argv

    @staticmethod
    def _extract(stdout, stderr, rc):
        obj = None
        for line in (stdout or "").splitlines():
            line = line.strip()
            if line.startswith("{"):
                try:
                    cand = json.loads(line)
                except Exception:
                    continue
                if cand.get("type") == "result" or "result" in cand:
                    obj = cand
        if obj is None:
            # Claude Code writes some fatal startup errors as PLAIN TEXT on stdout
            # ("Not logged in · Please run /login"), not as stderr -- that is how 9
            # trial runs came back as empty replies with error=None. Surface it.
            plain = (stdout or "").strip()
            err = None
            if rc not in (0, "TIMEOUT", None):
                err = plain[:400] or ((stderr or "").strip()[-400:] or "exit %s" % rc)
            elif plain and not plain.startswith("{"):
                err = plain[:400]
            return "", err, {}, {}
        text = obj.get("result") or ""
        error = None
        if obj.get("is_error") or obj.get("api_error_status"):
            error = "api_error_status=%s: %s" % (obj.get("api_error_status"),
                                                 str(text)[:300])
        # A TIMEOUT that nonetheless left a `result` line is a kill mid-stream: the text
        # is a truncated, non-final answer, not something the agent chose to say. Treating
        # it as a real turn is how a 913 s timeout entered the data as a normal question
        # (verified 2026-11-19), so the turn is reported as a transport failure instead
        # and spawn_retry tries again.
        if rc == "TIMEOUT":
            error = error or "timeout: turn killed before the CLI finished"
        usage = obj.get("usage") or {}
        meta = {
            "session_id": obj.get("session_id"),
            "num_turns": obj.get("num_turns"),
            "terminal_reason": obj.get("terminal_reason"),
            # what the PROXY reported, not the upstream model id
            "model_usage": obj.get("modelUsage") or {},
            "cost_usd": obj.get("total_cost_usd"),
        }
        return text, error, usage, meta
