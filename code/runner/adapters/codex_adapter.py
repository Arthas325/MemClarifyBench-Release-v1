# -*- coding: utf-8 -*-
"""Codex CLI adapter.

Verified facts about Codex CLI 0.166.0 on this machine:
  - npm's codex.cmd shim cannot be exec'd by Python's CreateProcess -> call node + codex.js
  - `codex exec --json` streams JSONL events:
        {"type":"thread.started","thread_id":...}
        {"type":"item.completed","item":{"type":"agent_message","text":...}}
        {"type":"turn.completed","usage":{...}}
        {"type":"turn.failed","error":{...}} / {"type":"error","message":...}
  - follow-up turns: `codex exec resume <thread_id> "<text>"`
    NOTE resume does NOT accept -s / -C; pass -c / -m only.
  - `--ephemeral` suppresses session persistence, which would also kill resume,
    so it is NOT used here (each case gets its own fresh thread instead).
  - API key is read from the ACCOUNT environment (HKCU), not the inherited process env.
"""
import json
import os
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

try:
    import winreg
except ImportError:  # pragma: no cover - portable public-package path
    winreg = None

from .native_memory import probe_record

NODE = shutil.which("node")


def executable():
    """Resolve config set after import (run.py --env-file is processed in main)."""
    return os.environ.get("EXP_CODEX_JS") or shutil.which("codex")


def _account_env(name):
    """Read a user-scope environment variable on Windows; None elsewhere/unset."""
    if winreg is None:
        return None
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as k:
            val, _ = winreg.QueryValueEx(k, name)
            return val
    except FileNotFoundError:
        return None
    except OSError:
        return None


class CodexAdapter:
    name = "codex"

    #: HOW this harness was stopped from reading memory / project instructions.
    #: Recorded per run so the report can prove the no-memory condition.
    native_memory_off_evidence = {
        "mechanism": ("-c memory switches OFF + AGENTS.md/CLAUDE.md neutralised in work dir"),
        "config_switches": ["features.memories=false",
                            "memories.generate_memories=false",
                            "memories.use_memories=false"],
        "note": ("the -c switches alone were NOT sufficient (measured 2026-11-18): they "
                 "govern the memories subsystem, not AGENTS.md auto-discovery"),
    }

    #: C=② : the memories ride the same channel the agent reads on its own
    native_memory_mechanism = ("AGENTS.md project-instruction file in the run's cwd "
                               "(auto-discovered by Codex every session)")

    def __init__(self, model=None, timeout_s=600, extra_config=None, sandbox="workspace-write",
                 max_retries=3, retry_wait=4.0, native_memory_off=True, mcp_config=None):
        self.model = model or os.environ.get("EXP_CODEX_MODEL")
        if not self.model:
            raise RuntimeError("set EXP_CODEX_MODEL to the Codex model id")
        self.timeout_s = timeout_s
        # Measured 2026-11-03 on the full 200x3 run: 82 of 4346 turns (1.9%) came back with
        # an EMPTY agent message, and 54 of those carried NO error at all -- the proxy
        # stream just ended. Those turns were then scored as "the agent said nothing",
        # producing fake no-plan failures. Transport noise must never become a
        # behavioural observation, so an empty/failed turn is retried here.
        self.max_retries = max_retries
        self.retry_wait = retry_wait
        self.n_retries = 0
        self.n_exhausted = 0
        # read-only blocks the agent from reading the staged attachments on this build,
        # so the default is workspace-write scoped to the per-run work dir.
        self.sandbox = sandbox
        # C=① (default): switch OFF Codex's native memory subsystem so the agent can
        # only see what we inject (plan §C.4 item 2: "关闭原生记忆").
        # C=② : the SAME switches are flipped ON and the memory strings are written into
        # AGENTS.md, which Codex auto-discovers. Nothing else changes -- prompt, model,
        # sandbox and case are identical -- so the two rows differ only in the memory path.
        self.native_memory_off = native_memory_off
        # Also suppress user-level config and execpolicy rules: those live in
        # ~/.codex and would otherwise leak the operator's own context into every run
        # (--ignore-user-config keeps CODEX_HOME for auth only).
        self.config = [
            # A reproduction must terminate without a hidden interactive approval. The
            # sandbox still bounds shell writes to the staged work directory.
            "approval_policy=\"never\"",
            "features.memories=%s" % ("false" if native_memory_off else "true"),
            "memories.generate_memories=%s" % ("false" if native_memory_off else "true"),
            "memories.use_memories=%s" % ("false" if native_memory_off else "true"),
        ]
        if extra_config:
            self.config.extend(extra_config)
        # A reproduction can define its own provider without editing the release. The
        # values are ordinary Codex -c overrides, so the operator's existing setup remains
        # valid when these variables are absent.
        provider = os.environ.get("EXP_CODEX_PROVIDER")
        self.provider_config = {}
        if provider:
            values = {
                "name": os.environ.get("EXP_CODEX_PROVIDER_NAME") or provider,
                "base_url": os.environ.get("EXP_CODEX_BASE_URL"),
                "env_key": os.environ.get("EXP_CODEX_API_KEY_ENV"),
                "wire_api": os.environ.get("EXP_CODEX_WIRE_API", "responses"),
            }
            self.provider_config = {k: v for k, v in values.items() if v}
            self.config.append("model_provider=%s" % provider)
            for key, value in self.provider_config.items():
                self.config.append("model_providers.%s.%s=%s"
                                   % (provider, key, json.dumps(value)))
        self.provider = provider
        # NOTE: do NOT use --ignore-user-config here. Verified 2026-11-02: it makes every
        # request hang until timeout ("Reconnecting... request timed out"), because the
        # active provider (local proxy + bearer token) is defined IN config.toml — dropping
        # the user config also drops auth. Native memory is disabled via the -c flags below
        # instead, which is sufficient and keeps the connection working.
        self.extra_flags = ["--ignore-rules"]
        #: C=3: an isolated CODEX_HOME (see memory/codex_home.py) that carries the
        #: tac-memory mount. It CANNOT be expressed as -c overrides: `mcp_servers.<n>.args`
        #: must be a TOML array and the -c reader returns it as a string, so every attempt
        #: died with "invalid type: string [...], expected a sequence" (measured
        #: 2026-11-25). None means no home rewrite: the operator's own CODEX_HOME is used
        #: unchanged, which is the C=1 / C=2 state.
        self.mcp_config = mcp_config
        # SANDBOX: MCP tool calls require the danger-full-access policy on this build.
        # Measured 2026-11-25, same CODEX_HOME, same prompt, two policies:
        #   -s read-only          -> mcp_tool_call completed with
        #                            {"message":"MCP tool call requires approval, but
        #                             approval policy is never"} and status "failed"
        #   -s danger-full-access -> mcp_tool_call completed and the tool's real text returned
        # with `approval_policy = "never"` in BOTH runs, so the approval decision is tied to
        # the POLICY, not to a persisted user approval (on-request and never both refused,
        # and no config switch exists to pre-approve an MCP tool).
        #
        # It is ONLY raised for a C=3 run with a mount. C=1/C=2 keep the row's own sandbox
        # (workspace-write for the batch), so raising it here changes the tool surface of
        # the C=3 row alone -- a difference that MUST be stated in the report next to the
        # C=3 numbers, because a more permissive sandbox can change what the agent does.
        self.sandbox_policy_for_mcp = "danger-full-access"
        self._original_sandbox = sandbox
        if self.mcp_config:
            self.sandbox = self.sandbox_policy_for_mcp
        self._thread_id = None
        self._env = None

    # ---------- process plumbing ----------
    def extra_env(self):
        """C=3 only: point codex at the isolated home that carries the MCP mount.

        Empty for every other row, so a C=1/C=2 run keeps the operator's own CODEX_HOME --
        and therefore cannot accidentally acquire the mount.
        """
        if not self.mcp_config:
            return {}
        return {"CODEX_HOME": os.path.abspath(str(self.mcp_config))}

    def _child_env(self):
        if self._env is not None:
            return self._env
        env = dict(os.environ)
        # config.toml's active provider needs TIANXI_API_KEY; take it from the ACCOUNT env.
        for k in ("TIANXI_API_KEY", "DEEPSEEK_API_KEY", "OPENAI_API_KEY"):
            if not env.get(k):
                v = _account_env(k)
                if v:
                    env[k] = v
        # A provider declared by EXP_CODEX_PROVIDER normally names its own key variable.
        # Propagate that value through the account env as well; Windows registry values are
        # not automatically inherited by this non-interactive process.
        key_env = os.environ.get("EXP_CODEX_API_KEY_ENV")
        if self.provider and key_env and not env.get(key_env):
            v = os.environ.get(key_env) or _account_env(key_env)
            if v:
                env[key_env] = v
        env.update(self.extra_env())
        self._env = env
        return env

    def native_memory_evidence(self):
        """Extra C=3 facts the trace must carry (sandbox policy, mount value)."""
        ev = dict(self.native_memory_off_evidence)
        if self.mcp_config:
            ev.update({"mcp_config": self.mcp_config,
                       "sandbox_requested": self._original_sandbox,
                       "sandbox_effective": self.sandbox,
                       "sandbox_raised_for_mcp": True})
        return ev

    def _spawn(self, args, cwd):
        exe = executable()
        if not NODE or not exe:
            raise RuntimeError("set EXP_CODEX_JS to codex.js and put node on PATH")
        cmd = [NODE, exe] + args
        t0 = time.time()
        try:
            p = subprocess.run(
                cmd, capture_output=True, text=True, encoding="utf-8", errors="replace",
                timeout=self.timeout_s, cwd=str(cwd), env=self._child_env(),
            )
            return p.returncode, p.stdout, p.stderr, time.time() - t0
        except subprocess.TimeoutExpired as e:
            so = e.stdout if isinstance(e.stdout, str) else (e.stdout or b"").decode("utf-8", "replace")
            return "TIMEOUT", so, "", time.time() - t0

    def _spawn_retry(self, args, cwd, extract):
        """Run a turn, retrying while the turn produced nothing usable.

        A turn is "usable" when the stream yielded a non-empty agent message. Empty
        output almost always means the upstream proxy dropped the stream; retrying the
        SAME turn is safe because nothing was recorded as an answer yet.
        """
        best = None
        for attempt in range(self.max_retries + 1):
            rc, out, err, dur = self._spawn(args, cwd)
            evs = self._events(out)
            text, failed = extract(evs)
            tid = None
            for e in evs:
                if e.get("type") == "thread.started":
                    tid = e.get("thread_id")
            best = (rc, text, failed, evs, err, dur, tid)
            if text.strip():
                if attempt:
                    self.n_retries += attempt
                return best
            if attempt < self.max_retries:
                self.n_retries += 1
                time.sleep(self.retry_wait * (attempt + 1))
        self.n_exhausted += 1
        return best

    @staticmethod
    def _events(stdout):
        out = []
        for line in (stdout or "").splitlines():
            line = line.strip()
            if not line.startswith("{"):
                continue
            try:
                out.append(json.loads(line))
            except Exception:
                continue
        return out

    def _cfg_args(self):
        a = []
        for c in self.config:
            a += ["-c", c]
        return a

    # ---------- public API ----------
    def start(self, prompt, cwd, attachments=()):
        """Turn 1. attachments: list of filenames already present in cwd."""
        # C=② : the memory was already written into AGENTS.md by seed_native_memories(),
        # so the neutralisation must NOT run: that file is the delivery channel here.
        if self.native_memory_off:
            self._neutralize_project_instructions(cwd)
        args = (["exec", "--json", "--skip-git-repo-check"]
                + self.extra_flags
                + ["-s", self.sandbox, "-C", str(cwd), "-m", self.model]
                + self._cfg_args())
        # Without a provider override this stays on the operator's current auth route. With
        # one, skipping the user config prevents a second provider/login from shadowing it.
        if self.provider:
            args.append("--ignore-user-config")
        args.append(prompt)
        rc, text, failed, evs, err, dur, tid = self._spawn_retry(args, cwd, self._extract)
        if tid:
            self._thread_id = tid
        return self._result("start", rc, text, failed, evs, err, dur)

    #: the file Codex reads on its own for project-level context, per harness
    NATIVE_MEMORY_FILE = "AGENTS.md"

    def seed_native_memories(self, memories, cwd):
        """C=② : write the memory strings into AGENTS.md in the run's work dir.

        Codex auto-discovers AGENTS.md from the working directory and injects it into
        every session, which is exactly the "agent gets it from its own store" path this
        row is meant to measure. The block is byte-identical to the one C=① would have
        prepended, so the model sees the SAME text either way; only the channel differs.
        """
        from ..config import build_memory_block
        if not memories:
            # A NoMem C=2 run must not create the file at all: an empty AGENTS.md would
            # still be "a memory channel is live", and the probe would have nothing to
            # prove. The neutralisation in start() then applies as usual.
            self.native_memory_seeded = []
            return []
        block = build_memory_block(list(memories))
        p = os.path.join(str(cwd), self.NATIVE_MEMORY_FILE)
        with open(p, "w", encoding="utf-8") as f:
            f.write(block)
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

        `enabled` keeps AGENTS.md as a file (C=2 reads it); `neutralized` has ALREADY had
        the neutralisation applied (AGENTS.md replaced by a same-named directory), exactly
        as start() would leave a real run's cwd in the C=1 row. probe_ask just runs one.

        Doing the neutralisation in place instead (the first attempt) broke the ON probe:
        a dir left over from a previous OFF run made the ON marker unreachable.
        """
        root = os.path.join(tempfile.gettempdir(), "codex_native_probe_%s" % marker)
        self._probe_dirs = {}
        touched = []
        for kind in ("enabled", "neutralized"):
            d = os.path.join(root, kind)
            os.makedirs(d, exist_ok=True)
            p = os.path.join(d, self.NATIVE_MEMORY_FILE)
            if kind == "enabled":
                with open(p, "w", encoding="utf-8") as f:
                    f.write(probe_record(marker))
                touched.append(p)
            else:
                # same-named DIRECTORY: auto-discovery has nothing to read
                os.makedirs(p, exist_ok=True)
                touched.append(p)
            self._probe_dirs[kind] = d
        self.native_memory_store_paths = [os.path.join(self._probe_dirs["enabled"],
                                                       self.NATIVE_MEMORY_FILE)]
        self.probe_cwd = self._probe_dirs["neutralized" if self.native_memory_off
                                          else "enabled"]
        return touched

    def probe_ask(self, question, cwd):
        """One throwaway session in the probe's own cwd; never touches the run's thread."""
        args = (["exec", "--json", "--skip-git-repo-check"]
                + self.extra_flags
                + ["-s", "read-only", "-C", str(cwd), "-m", self.model]
                + self._cfg_args() + [question])
        rc, text, failed, evs, err, dur, _tid = self._spawn_retry(args, cwd, self._extract)
        return text

    #: files Codex auto-discovers as project instructions from the working directory
    PROJECT_FILES = ("AGENTS.md", "CLAUDE.md")

    def _neutralize_project_instructions(self, cwd):
        """Stop Codex from reading AGENTS.md out of the work dir.

        Verified 2026-11-18 on Codex 0.166.0: a probe string in the run's AGENTS.md was
        answered even with all three `-c` memory switches off -- the `memories.*` flags
        govern the MEMORY subsystem, not project-instruction auto-discovery, so they were
        never sufficient. Replaced by a same-named DIRECTORY (3/3 blocked on Claude Code
        with the same technique); the staged attachment inventory stays intact, so the
        `wrote_files` audit still works.
        """
        self.native_memory_off_evidence.setdefault(
            "project_instructions_neutralised", [])
        for name in self.PROJECT_FILES:
            p = os.path.join(str(cwd), name)
            if not os.path.isfile(p):
                continue
            try:
                os.remove(p)
                os.makedirs(p, exist_ok=True)
                done = self.native_memory_off_evidence.setdefault(
                    "project_instructions_neutralised", [])
                if name not in done:
                    done.append(name)
            except Exception:
                pass

    def send(self, text, cwd):
        """Turn N: continue the same thread."""
        if not self._thread_id:
            raise RuntimeError("no thread_id; call start() first")
        # NOTE: `exec resume` has no -s/-C flags; it inherits the process cwd, and it still
        # requires --skip-git-repo-check because our work dir is not a git repo.
        args = (["exec", "resume", "--json", "--skip-git-repo-check"]
                + self.extra_flags
                + [self._thread_id, "-m", self.model]
                + self._cfg_args() + [text])
        rc, msg, failed, evs, err, dur, _tid = self._spawn_retry(args, cwd, self._extract)
        return self._result("send", rc, msg, failed, evs, err, dur)

    def _extract(self, evs):
        """Return (agent_message_text, failure_info)."""
        texts, failed = [], None
        for e in evs:
            t = e.get("type")
            if t == "item.completed":
                it = e.get("item") or {}
                if it.get("type") == "agent_message":
                    texts.append(it.get("text") or "")
            elif t == "turn.failed":
                failed = str((e.get("error") or {}).get("message", ""))
            elif t == "error":
                msg = str(e.get("message", ""))
                # config warnings are noisy but harmless; real errors are not
                if "unrecognized configuration setting" not in msg:
                    failed = failed or msg
        return ("\n".join(x for x in texts if x).strip(), failed)

    def _result(self, phase, rc, text, failed, evs, err, dur):
        usage = {}
        for e in evs:
            if e.get("type") == "turn.completed":
                usage = e.get("usage") or {}
        return {
            "phase": phase,
            "thread_id": self._thread_id,
            "returncode": rc,
            "text": text,
            "error": failed,
            # True when every retry produced nothing: the harness must treat this as a
            # transport failure, NOT as "the agent chose to say nothing".
            "transport_failed": not (text or "").strip(),
            "usage": usage,
            "latency_s": round(dur, 2),
            "stderr_tail": (err or "")[-800:],
            "n_events": len(evs),
        }