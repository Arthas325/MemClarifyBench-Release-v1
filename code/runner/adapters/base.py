# -*- coding: utf-8 -*-
"""Shared plumbing for every harness adapter.

Design rules (copied from codex_adapter.py, which has the only working link today):

1. TRANSPORT NOISE IS NOT BEHAVIOUR. An empty turn is almost always the proxy
   dropping the stream. It is retried; if every retry is empty the turn is marked
   `transport_failed` so a batch can count it instead of scoring it as "the agent
   chose to say nothing". Measured on Codex full runs: 1.9% empty turns.

2. KEY FROM THE ACCOUNT ENVIRONMENT. Keys live in HKCU\\Environment, which
   pwsh/python child processes usually cannot see. Read them from the registry.

3. A CHILD PROCESS IS NOT A SHELL. npm puts a .cmd/.ps1 shim on PATH; Python's
   CreateProcess cannot exec a .cmd, and pwsh shims turn stderr into exceptions.
   Every adapter therefore calls the real executable / entry script directly.

4. NATIVE MEMORY IS OFF BY DEFAULT. Dimension B's "no memory" IS "this agent's
   native memory is disabled" (user, 2026-11-18). Every subclass must pass an
   explicit switch; `native_memory_off_evidence` records what was done so the
   report can prove it rather than promise it.

5. THE INJECTION MODE DECIDES WHICH OF THE TWO MEMORY PATHS IS LIVE.
   C=① (prompt) requires native memory OFF; C=② (native) requires it ON and used
   instead of a prompt block. Both directions must be PROVEN per run, not assumed --
   see adapters/native_memory.py for why a silent C=2 is indistinguishable from C=2-NoMem.

   The C=2 contract every subclass implements:
       seed_native_memories(memories, cwd) -> store paths (None if unsupported)
       native_memory_dump() -> text of everything the harness would recall
       probe_write(marker) / probe_ask(question, cwd) -> for the isolation probe
   An adapter that cannot honour the requested mode must fail loudly, not fall back.
"""
import json
import os
import shutil
import subprocess
import time

try:  # Windows retained for the original experiment; other platforms use process env.
    import winreg
except ImportError:  # pragma: no cover - exercised on Linux/macOS
    winreg = None

NODE = shutil.which("node")


def account_env(name):
    """Read a user-scope environment variable on Windows; None elsewhere/unset."""
    if winreg is None:
        return None
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as k:
            val, _ = winreg.QueryValueEx(k, name)
            return val
    except OSError:
        return None


def first_env(*names):
    """First non-empty value among process env then ACCOUNT env (account wins)."""
    for n in names:
        v = account_env(n)
        if v:
            return v
    for n in names:
        v = os.environ.get(n)
        if v:
            return v
    return None


class BaseAdapter:
    """Retry / timeout / result-shape shared by all harnesses."""

    name = "base"
    #: human-readable record of HOW native memory was switched off (goes into the trace).
    #: A mutable class default is shared by every adapter in a thread pool. It is None here
    #: and each adapter assigns its own dict in __init__.
    native_memory_off_evidence = None
    #: C=2: how the memory strings are delivered by the harness' own mechanism
    native_memory_mechanism = None
    #: C=2: True once the preload has been verified for the current run
    native_memory_verified = False

    def __init__(self, model=None, timeout_s=600, max_retries=3, retry_wait=4.0,
                 native_memory_off=True):
        self.model = model
        self.timeout_s = timeout_s
        self.max_retries = max_retries
        self.retry_wait = retry_wait
        self.n_retries = 0
        self.n_exhausted = 0
        #: per-instance evidence. Never inherit the mutable class-level record into workers.
        if not isinstance(getattr(self, "native_memory_off_evidence", None), dict):
            self.native_memory_off_evidence = {}
        #: C=① keeps this True; C=② passes False. Adapters branch on it when seeding.
        self.native_memory_off = native_memory_off
        self._env = None
        #: filled by seed_native_memories(): what we handed the native store
        self.native_memory_seeded = []
        self.native_memory_store_paths = []

    # ---------- process plumbing ----------
    def child_env(self):
        if self._env is not None:
            return self._env
        env = dict(os.environ)
        for k in ("TIANXI_API_KEY", "DEEPSEEK_API_KEY", "OPENAI_API_KEY"):
            if not env.get(k):
                v = account_env(k)
                if v:
                    env[k] = v
        env.update(self.extra_env())
        self._env = env
        return env

    def extra_env(self):
        """Harness-specific environment (override)."""
        return {}

    def spawn(self, argv, cwd, stdin_text=None, timeout_s=None):
        """Run argv; return (returncode, stdout, stderr, seconds).

        cwd is REQUIRED to exist: the agent must only ever see its own per-run
        work dir, never the repository. `timeout_s` exists for control-plane probes
        that are bounded by their own product deadline; it must not truncate a model turn.
        """
        t0 = time.time()
        try:
            p = subprocess.run(
                argv, capture_output=True, text=True, encoding="utf-8", errors="replace",
                timeout=timeout_s or self.timeout_s, cwd=str(cwd), env=self.child_env(),
                input=stdin_text,
                # Child CLIs must be killable as one tree. Without the process group, a
                # timed-out OpenClaw CLI can leave its Node daemon holding a session and
                # the next turn waits behind work whose parent is already gone (measured
                # 2026-11-26 on the TAC row). The flag is Windows-only; other adapters
                # ignore this shared plumbing change.
                creationflags=getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0),
            )
            return p.returncode, p.stdout, p.stderr, time.time() - t0
        except subprocess.TimeoutExpired as e:
            so = e.stdout if isinstance(e.stdout, str) else (e.stdout or b"").decode("utf-8", "replace")
            return "TIMEOUT", so, "", time.time() - t0
        except FileNotFoundError as e:
            return "NOTFOUND", "", str(e), time.time() - t0

    def spawn_retry(self, argv, cwd, extract, on_success=None, stdin_text=None):
        """Run a turn, retrying while it yields nothing usable.

        `extract(stdout, stderr, rc)` -> (text, error, usage, meta)
        `stdin_text` is fed to stdin on every attempt (some CLIs only accept a
        multi-line prompt there, not as a command-line argument).
        """
        best = None
        for attempt in range(self.max_retries + 1):
            rc, out, err, dur = self.spawn(argv, cwd, stdin_text=stdin_text)
            text, error, usage, meta = extract(out, err, rc)
            best = (rc, text, error, usage, meta, err, dur)
            if (text or "").strip():
                if attempt:
                    self.n_retries += attempt
                if on_success:
                    on_success(meta)
                return best
            if attempt < self.max_retries:
                self.n_retries += 1
                time.sleep(self.retry_wait * (attempt + 1))
        self.n_exhausted += 1
        return best

    # ---------- result ----------
    def result(self, phase, rc, text, error, usage, meta, err, dur, **extra):
        out = {
            "phase": phase,
            "returncode": rc,
            "text": text or "",
            "error": error,
            # True when every retry produced nothing: transport failure, NOT a behaviour
            "transport_failed": not (text or "").strip(),
            "usage": usage or {},
            "latency_s": round(dur, 2),
            "stderr_tail": (err or "")[-800:],
            "native_memory_off": dict(self.native_memory_off_evidence),
            # dimension C, per turn: which path actually carried the memory
            "injection_path": "native" if not self.native_memory_off else "prompt",
        }
        out.update(meta or {})
        out.update(extra)
        return out

    # ---------- interface ----------
    def start(self, prompt, cwd, attachments=()):
        raise NotImplementedError

    def send(self, text, cwd):
        raise NotImplementedError

    # ---------- C=2 native-memory contract (optional per adapter) ----------
    def seed_native_memories(self, memories, cwd):
        """Load `memories` into THIS harness' own memory store. Returns paths touched.

        Return None when the adapter has no native memory mechanism at all -- that is a
        legitimate answer (opencode), and the batch records it as "C=2 unavailable for
        this harness" instead of pretending the row exists.
        """
        return None

    def native_memory_dump(self):
        """Everything the harness would hand the model on its own. Text, verbatim."""
        return ""

    def probe_write(self, marker):
        raise NotImplementedError("adapter %s has no native memory to probe" % self.name)

    def probe_ask(self, question, cwd):
        raise NotImplementedError("adapter %s has no native memory to probe" % self.name)


def parse_json_lines(stdout):
    """Every line that is a JSON object -> list of dicts (order preserved)."""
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
