# -*- coding: utf-8 -*-
"""Shared launch command for a harness-specific tac-memory MCP mount.

Only the Windows-sensitive launcher lives here. Keeping it outside the mount dispatcher
lets the OpenClaw profile builder and the generic Claude/Codex builders use the same
absolute Python path and bootstrap, without an import cycle through `mount.py`.
"""
import os
import sys

#: runner/memory lives in <repository>/code, and `runner` is imported from it.
CODE_ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                         "..", ".."))
REPO = os.path.dirname(CODE_ROOT)


def launcher(partition, k=5, token=None):
    """Return (argv, cwd, env) for a stdio MCP child that can start from any cwd."""
    bootstrap = (
        "import runpy,sys; sys.argv=['tac_mcp_server']; "
        "sys.path.insert(0, %r); "
        "runpy.run_module('runner.memory.tac_mcp_server', "
        "run_name='__main__')" % CODE_ROOT)
    env = {"PYTHONIOENCODING": "utf-8", "TAC_USER_ID": partition,
           "TAC_AGENT_ID": "omnimemeval", "TAC_SEARCH_MODE": "real", "TAC_K": str(k)}
    if token:
        env["TAC_MEMORY_TOKEN"] = token
    return [sys.executable, "-X", "utf8", "-c", bootstrap], REPO, env


def server_entry(partition, k=5, token=None):
    """OpenClaw `mcp.servers.<name>` shape for tac-memory."""
    argv, cwd, env = launcher(partition, k=k, token=token)
    return {"command": argv[0], "args": argv[1:], "cwd": cwd, "env": env,
            "connectionTimeoutMs": 30000, "requestTimeoutMs": 90000,
            "supportsParallelToolCalls": True,
            # Keep the discoverable catalogue to the cheap, deterministic read used by
            # the mount probe. Prefetch stays available to the MCP client only if an
            # operator explicitly removes this filter in a diagnostic copy.
            "toolFilter": {"include": ["memory_get"]}}
