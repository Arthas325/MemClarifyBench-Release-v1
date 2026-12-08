# -*- coding: utf-8 -*-
"""Thin HTTP client for tac-memory (dimension C=3, "our memory mechanism").

WHY A CLIENT AND NOT A LIBRARY:

tac-memory exposes ONE tool endpoint (`POST /api/v1/tools/call`) whose body selects the
operation with `name`. It is a memory SERVICE, not an injection channel: nothing in the API
returns "a memory block ready to splice into a prompt". That assembly is done here (and in
tac_mcp_server.render_injection), which is why this row is a thin adapter and not a second
retrieval implementation.

THREE INTERFACE FACTS THE CALLER MUST NOT FORGET (they are all silent-failure traps):

1. The business payload is a JSON STRING inside `content[0].text` -- it needs a SECOND
   json.loads. Reading `resp["count"]` directly yields a KeyError that looks like an API
   change but is just one missing layer.
2. Tool-level failures come back as HTTP 200 with `isError: true`, and in that case
   `content[0].text` is a plain error sentence, NOT JSON. Checking only the HTTP status
   turns "query 不能为空" into a crash inside json.loads.
3. `strategy == "cloud_no_l1"` means the cloud retrieval plane is not wired in and the
   service fail-open returned EMPTY. That is a degraded service, NOT "this user has no
   memory". Treating it as an empty result would silently turn a broken C=3 row into a
   NoMem row -- exactly the failure mode native_memory.py was written to prevent.

AUTH: the bearer token is read from the USER-SCOPE environment variable TAC_MEMORY_TOKEN.
It is never stored in code, config.json, trace files or evidence files (adapter/base.py
documents why user-scope env is read by hand: child processes usually cannot see it).
"""
import json
import os
import time
import urllib.error
import urllib.request

try:  # Windows-only account-environment bridge used in the original study.
    import winreg
except ImportError:  # pragma: no cover - portable public-package path
    winreg = None

DEFAULT_BASE = None
DEFAULT_AGENT_ID = "omnimemeval"
TOKEN_ENV = "TAC_MEMORY_TOKEN"

#: `strategy` values that mean "the retrieval plane did not answer" rather than "no match"
DEGRADED_STRATEGIES = ("cloud_no_l1",)
#: `strategy` value for a genuine 0-hit result
EMPTY_STRATEGY = "skipped"


class TacError(RuntimeError):
    """Transport, auth or tool-level failure. Never silently downgraded to "empty"."""

    def __init__(self, message, status=None, payload=None):
        RuntimeError.__init__(self, message)
        self.status = status
        self.payload = payload


def account_env(name):
    """User-scope (account) environment variable; None when unset.

    Same reason as adapters/base.py: keys set with `setx`/registry live in HKCU\\Environment
    and a process started before that change (or from a different parent) cannot see them.
    """
    if winreg is None:
        return None
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as k:
            val, _ = winreg.QueryValueEx(k, name)
            return val
    except OSError:
        return None


def _handoff_token():
    # The owning driver writes a private temp file so child harnesses inherit the same
    # token even when the user-scope registry value is not visible to a new process.
    path = os.environ.get("EXP_TAC_TOKEN_FILE")
    if not path:
        return None
    try:
        with open(path, encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        return None


def get_token():
    """Bearer token: environment, account registry, then the driver handoff file."""
    tok = (os.environ.get(TOKEN_ENV) or account_env(TOKEN_ENV)
           or _handoff_token() or "").strip()
    if not tok:
        raise TacError(
            "no tac-memory token: set the USER-scope env var %s "
            "([Environment]::SetEnvironmentVariable('%s','<token>','User')), then open a "
            "new shell. The token is deliberately not stored in code or config."
            % (TOKEN_ENV, TOKEN_ENV))
    return tok


def mask(token):
    """Never print a token. Used by every log/evidence writer in this package."""
    if not token:
        return ""
    return token[:6] + "***" + token[-4:] if len(token) > 12 else "***"


def probe_token(rng=None):
    """A random marker that only succeeds if it was really stored.

    Same idea as adapters/native_memory.py:probe_token -- not a word and not a sentence, so
    a model can only echo it back if it was genuinely written and retrieved.
    """
    import random
    import string
    rng = rng or random
    return "".join(rng.choice(string.ascii_uppercase + string.digits) for _ in range(8))


def user_id_for(case_id, condition):
    """One partition per experimental unit.

    A separate partition per condition is not cosmetic: `memory_add` de-duplicates, so if
    Oracle-P and AllMem shared a partition the second condition's write would be silently
    SKIPped/MERGEd against the first one's content and the two rows would no longer differ
    in what the agent could retrieve. NoMem (when it is ever run) gets its OWN empty
    partition rather than reusing Oracle-P's: a reused partition is how a leak hides.
    """
    return "u_%s_%s" % (str(case_id), str(condition).strip().lower().replace(" ", "-"))


class TacClient:
    """One client per (user partition); cheap, stateless between calls."""

    def __init__(self, user_id, base_url=None, agent_id=None, token=None, timeout_s=60):
        if not user_id:
            raise TacError("user_id is required: it is the memory partition key")
        service = base_url or os.environ.get("TAC_MEMORY_BASE") or DEFAULT_BASE
        if not service:
            raise TacError("set TAC_MEMORY_BASE to the tac-memory service root")
        self.base_url = service.rstrip("/")
        self.agent_id = agent_id or os.environ.get("TAC_MEMORY_AGENT_ID") or DEFAULT_AGENT_ID
        self.user_id = user_id
        self.timeout_s = timeout_s
        # resolved lazily so constructing a client offline (self-test) does not need a token
        self._token = token
        #: every call made, for the trace. Counters only -- no token, no auth header.
        self.calls = []

    # ---------- plumbing ----------
    @property
    def token(self):
        if self._token is None:
            self._token = get_token()
        return self._token

    def _headers(self):
        return {
            "Authorization": "Bearer " + self.token,
            "X-User-Id": self.user_id,
            "X-Agent-Id": self.agent_id,
            "Content-Type": "application/json",
        }

    def _post(self, path, body):
        url = self.base_url + path
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(url, data=data, headers=self._headers(), method="POST")
        t0 = time.time()
        try:
            with urllib.request.urlopen(req, timeout=self.timeout_s) as r:
                raw = r.read().decode("utf-8", "replace")
                status = r.status
        except urllib.error.HTTPError as e:
            body_text = e.read().decode("utf-8", "replace") if e.fp else ""
            self.calls.append({"path": path, "status": e.code,
                               "latency_ms": round((time.time() - t0) * 1000), "error": True})
            raise TacError("HTTP %d from %s: %s" % (e.code, path, body_text[:300]),
                           status=e.code, payload=body_text)
        except Exception as e:  # noqa: BLE001  (DNS, TLS, proxy drop)
            self.calls.append({"path": path, "status": None,
                               "latency_ms": round((time.time() - t0) * 1000), "error": True})
            raise TacError("transport to %s failed: %s: %s" % (url, type(e).__name__, e))
        self.calls.append({"path": path, "status": status,
                           "latency_ms": round((time.time() - t0) * 1000)})
        return status, raw

    def call_tool(self, name, arguments):
        """POST /api/v1/tools/call and unwrap the two-layer response.

        Returns the business dict (with `success`). Raises TacError on HTTP 4xx/5xx, on
        `isError: true`, and on a payload that is not JSON -- each with a distinct message
        so a batch report can tell an auth failure from a bad argument from an outage.
        """
        status, raw = self._post("/api/v1/tools/call",
                                 {"mcpServerName": "memory", "name": name,
                                  "arguments": arguments or {}})
        try:
            outer = json.loads(raw)
        except Exception:
            raise TacError("non-JSON body from %s (HTTP %s): %s"
                           % (name, status, raw[:300]), status=status, payload=raw)
        # FACT 2: tool failures are HTTP 200 + isError, and text is NOT JSON.
        if outer.get("isError"):
            text = ""
            try:
                text = outer["content"][0]["text"]
            except Exception:
                text = outer.get("error") or ""
            raise TacError("tac-memory %s failed: %s" % (name, text), status=status,
                           payload=outer)
        try:
            text = outer["content"][0]["text"]
        except Exception:
            raise TacError("unexpected envelope from %s: %s" % (name, str(outer)[:300]),
                           status=status, payload=outer)
        # FACT 1: the business payload is a JSON STRING inside content[0].text.
        try:
            return json.loads(text)
        except Exception:
            raise TacError("%s returned non-JSON content[0].text: %s"
                           % (name, text[:300]), status=status, payload=outer)

    # ---------- tools ----------
    def add(self, text, type_=None, expires_at=None):
        """Write one memory.

        `type_` is left None by construction (decision 2026-11-23): the dataset's P/N/I
        labels are EXPERIMENT labels, and tac-memory's 8-value type enum has a different
        meaning. Passing a mapping between them would add an experimental-side tag channel
        that C=1 does not have. The service default (`note`) is accepted as-is.
        """
        args = {"text": text}
        if type_:
            args["type"] = type_
        if expires_at:
            args["expires_at"] = expires_at
        return self.call_tool("memory_add", args)

    def search(self, query, limit=5):
        """Search one partition. Returns the raw business dict (has `results`)."""
        return self.call_tool("memory_search", {"query": query, "limit": int(limit)})

    def get(self, query=None, id_=None):
        args = {}
        if id_:
            args["id"] = id_
        if query:
            args["query"] = query
        return self.call_tool("memory_get", args)

    def delete(self, id_=None, query=None):
        if bool(id_) == bool(query):
            raise TacError("memory_delete needs exactly one of id / query")
        return self.call_tool("memory_delete",
                              {"id": id_} if id_ else {"query": query})


# ---------------------------------------------------------------------------
# result classification -- the part that keeps "broken" from looking like "empty"
# ---------------------------------------------------------------------------

def classify_search(res):
    """Fold a memory_search business payload into {status, contents, n, strategy}.

    status:
        ok        -- retrieved something
        empty     -- genuinely 0 matches (strategy=skipped)
        degraded  -- the retrieval plane did not answer (strategy=cloud_no_l1); the caller
                     must NOT count this as "the user has no relevant memory"
    """
    strat = (res or {}).get("strategy") or ""
    results = (res or {}).get("results") or []
    contents = []
    for r in results:
        # only `content` is ever injected (red line: no type / id / score / scene)
        c = (r or {}).get("content")
        if isinstance(c, str) and c.strip():
            contents.append(c)
    if strat in DEGRADED_STRATEGIES:
        status = "degraded"
    elif contents:
        status = "ok"
    else:
        status = "empty"
    return {
        "status": status,
        "strategy": strat,
        "n": len(contents),
        "count_reported": (res or {}).get("count"),
        "contents": contents,
        "records": [{"id": r.get("id"), "content": r.get("content"),
                     "score": r.get("score")} for r in results if isinstance(r, dict)],
    }
