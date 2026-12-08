# -*- coding: utf-8 -*-
"""Per-run opencode config for C=3: an isolated profile with exactly one MCP mount.

WHY THIS FILE (measured 2026-11-25, opencode 1.18.31)
opencode has no `--mcp-config`. The mount must come from `mcp` in the config, and
`OPENCODE_CONFIG` is an additive layer on top of the operator's
`~/.config/opencode/opencode.json` (the log shows both being loaded). So:

  * the operator's providers stay exactly as they are -- no route is duplicated here;
  * the mount is written per run, and the operator's own config is never mutated (no
    second MCP server can slip into a C=1/C=2 row, and no leftover mount can survive);
  * a batch run carries its own partition + token, so no process-wide env is needed.

THE FAILURES THIS FILE ENCODES
1. `cwd` IS MANDATORY. Without it the local server is spawned in opencode's own cwd, so
   `python -m runner.memory.tac_mcp_server` cannot resolve the package and
   dies at import. opencode then reports only "MCP error -32000: Connection closed" --
   which reads as a protocol problem, not as "your module path is wrong". Measured: with
   `cwd` set the same command reports `connected`, without it `failed`.
2. `command` is an ARRAY (argv), not a string + args list.
3. The config file must be written WITHOUT a BOM; a BOM breaks JSON parsing elsewhere in
   this pipeline and produced a silently un-updated probe config.
4. `environment` (not `env`) carries the token. The child does not inherit the operator
   shell, and the partition is part of the treatment -- it must be explicit.

Usage:
    from runner.memory.opencode_config import build
    path = build("/tmp/run_1.json", partition="u_2_oracle-p-c3", k=5, token=TOKEN)
"""
import json
import os

REPO = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                    "..", "..", ".."))  # repository/package root
CODE = os.path.dirname(os.path.abspath(__file__))
CODE = os.path.abspath(os.path.join(CODE, "..", ".."))
SERVER_KEY = "tac-memory"


def build(path, partition, k=5, token=None, repo=REPO, server_key=SERVER_KEY):
    """Write `path` and return it (absolute).

    Only `mcp` is declared. Providers/models are inherited from the operator config that
    opencode loads underneath, so the model id used by the C=3 row is byte-identical to
    the one used by the C=1/C=2 rows.
    """
    env = {"PYTHONIOENCODING": "utf-8", "TAC_USER_ID": partition,
           "TAC_AGENT_ID": "omnimemeval", "TAC_SEARCH_MODE": "real", "TAC_K": str(k)}
    if token:
        env["TAC_MEMORY_TOKEN"] = token
    cfg = {"$schema": "https://opencode.ai/config.json",
           "mcp": {server_key: {
               "type": "local",
               "command": ["python", "-m", "runner.memory.tac_mcp_server"],
               # see failure 1: without this every run silently loses the mount
               "cwd": os.path.join(repo, "code") if os.path.isfile(
                   os.path.join(repo, "code", "runner", "__init__.py")) else repo,
               "enabled": True,
               "environment": env,
           }}}
    d = os.path.dirname(os.path.abspath(path))
    if d:
        os.makedirs(d, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as f:   # no BOM
        json.dump(cfg, f, ensure_ascii=False, indent=1)
    return os.path.abspath(path)


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--partition", required=True)
    ap.add_argument("--k", type=int, default=5)
    a = ap.parse_args()
    print(build(a.out, a.partition, k=a.k, token=os.environ.get("TAC_MEMORY_TOKEN")))
