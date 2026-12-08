# -*- coding: utf-8 -*-
"""Minimal stdio MCP server (JSON-RPC 2.0 over newline-delimited stdin/stdout).

WHY NOT THE `mcp` SDK: this machine's python has no `mcp` module
(`import mcp` -> ModuleNotFoundError), and the four harnesses each ship their own runtime.
Installing the SDK on every machine would be a new hard dependency on the experiment path
for ~120 lines of protocol. The stdio transport IS just JSON-RPC 2.0, one JSON object per
line, so a self-contained implementation is both smaller and more auditable here.

PROTOCOL SURFACE (deliberately the small one every MCP client speaks):
    initialize            -> server info + capabilities.tools
    notifications/initialized  (notification: no reply)
    tools/list            -> [{name, description, inputSchema}]
    tools/call            -> {content:[{type:'text', text:...}], isError: bool}
    ping                  -> {}
    shutdown / exit        (legacy) -> {}, then stop

STDOUT IS THE PROTOCOL CHANNEL. Anything diagnostic must go to stderr: one stray print()
corrupts the stream and the harness reports a dead server with no useful error. All logging
here goes through log(), which writes to stderr only.
"""
import json
import sys
import traceback

LOG_PREFIX = "[tac-mcp] "


def log(msg):
    """Diagnostics go to stderr, NEVER stdout (stdout is the JSON-RPC channel)."""
    try:
        sys.stderr.write(LOG_PREFIX + str(msg) + "\n")
        sys.stderr.flush()
    except Exception:
        pass


class ToolError(Exception):
    """Raised by a tool handler for a user-visible error; becomes isError: true."""


class Server:
    def __init__(self, name, version, tools, stdin=None, stdout=None):
        self.name = name
        self.version = version
        #: name -> {description, inputSchema, handler}
        self.tools = tools
        self.stdin = stdin or sys.stdin
        self.stdout = stdout or sys.stdout
        self._stopped = False

    # ---------- transport ----------
    def _write(self, obj):
        self.stdout.write(json.dumps(obj, ensure_ascii=False) + "\n")
        self.stdout.flush()

    def _reply(self, msg_id, result):
        self._write({"jsonrpc": "2.0", "id": msg_id, "result": result})

    def _error(self, msg_id, code, message, data=None):
        err = {"code": code, "message": message}
        if data is not None:
            err["data"] = data
        self._write({"jsonrpc": "2.0", "id": msg_id, "error": err})

    # ---------- methods ----------
    def handle(self, req):
        """Dispatch one decoded request. Returns True while the server should keep running."""
        method = req.get("method")
        msg_id = req.get("id")
        params = req.get("params") or {}
        is_notification = "id" not in req

        if method == "initialize":
            self._reply(msg_id, {
                "protocolVersion": (params or {}).get("protocolVersion") or "2024-11-05",
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": self.name, "version": self.version},
            })
            return True
        if method in ("notifications/initialized", "initialized"):
            return True
        if method == "ping":
            if not is_notification:
                self._reply(msg_id, {})
            return True
        if method == "tools/list":
            self._reply(msg_id, {"tools": [
                {"name": n, "description": t.get("description", ""),
                 "inputSchema": t.get("inputSchema") or {"type": "object", "properties": {}}}
                for n, t in self.tools.items()]})
            return True
        if method == "tools/call":
            name = params.get("name")
            args = params.get("arguments") or {}
            tool = self.tools.get(name)
            if tool is None:
                self._error(msg_id, -32602, "unknown tool: %r" % (name,))
                return True
            try:
                out = tool["handler"](args)
                text = out if isinstance(out, str) else json.dumps(out, ensure_ascii=False)
                self._reply(msg_id, {"content": [{"type": "text", "text": text}],
                                     "isError": False})
            except ToolError as e:
                # tool-level failure: HTTP-equivalent 200 + isError, text is the message
                self._reply(msg_id, {"content": [{"type": "text", "text": str(e)}],
                                     "isError": True})
            except Exception as e:  # noqa: BLE001
                log("tool %s raised: %s" % (name, traceback.format_exc()))
                self._reply(msg_id, {"content": [{"type": "text",
                                                  "text": "%s: %s" % (type(e).__name__, e)}],
                                     "isError": True})
            return True
        if method in ("shutdown", "exit"):
            if not is_notification:
                self._reply(msg_id, {})
            self._stopped = True
            return False
        if is_notification:
            # unknown notification: must stay silent (replying to a notification is a
            # protocol violation and some clients drop the connection on it)
            return True
        self._error(msg_id, -32601, "method not found: %r" % (method,))
        return True

    # ---------- loop ----------
    def serve_forever(self):
        log("ready: %d tool(s): %s" % (len(self.tools), ", ".join(self.tools)))
        for line in self.stdin:
            line = line.strip()
            if not line:
                continue
            try:
                req = json.loads(line)
            except Exception:
                self._error(None, -32700, "parse error")
                continue
            if isinstance(req, list):        # JSON-RPC batch (rare, but legal)
                for one in req:
                    if not self.handle(one):
                        return 0
                continue
            if not self.handle(req):
                return 0
        return 0
