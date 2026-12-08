# -*- coding: utf-8 -*-
"""Build an isolated CODEX_HOME that adds the tac-memory MCP mount for C=3.

WHY A SEPARATE HOME INSTEAD OF `-c` OVERRIDES (measured 2026-11-25)
The MCP mount is a nested table: `mcp_servers.<name>.args` MUST be a TOML array. Codex
0.166.0 parses `-c key=value` with a light "looks like JSON-ish" reader that returns it as
a STRING, so every one of these failed identically:

    -c 'mcp_servers.tac-memory.args=["-m", "..."]'
    -> Error loading config.toml: invalid type: string "[-m, ...]", expected a sequence

and there is no flag that injects a nested table. The supported surface is the config
file, so the mount goes into a dedicated CODEX_HOME and the run is started with
CODEX_HOME pointing at it.

WHAT IS COPIED AND WHY (nothing is invented)
    config.toml                  the operator's real config, minus native memory and minus
                                 every mcp_servers entry, plus exactly one tac-memory mount
    auth.json                    the proxy provider needs `requires_openai_auth`; without
                                 an auth file codex dies with "os error 2" before turn 1
    cc-switch-model-catalog.json referenced by `model_catalog_json`; without it the model
                                 falls back to placeholder metadata
    models.json                  same reason as the catalog

Every path is REWRITTEN to absolute form inside the copy (the catalog is referenced as a
bare relative filename, which resolves against CODEX_HOME -- a home without it, or a
marketplace `source` pointing at the real home's `.tmp`, reproduces "os error 2").

ISOLATION, NOT SHARING: sessions, memories, history and plugins from the operator's real
home are NOT copied. That is the point -- a C=3 run must not inherit a second memory
channel, and the same argument the claude adapter makes for a private CLAUDE_CONFIG_DIR
applies here.

Usage:
    from runner.memory.codex_home import build
    home = build(partition="u_2_oracle-p-c3", k=5, token=TOKEN)
"""
import json
import os
import shutil

REPO = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", ".."))


def _real_home():
    return os.environ.get("CODEX_HOME") or os.path.join(os.path.expanduser("~"), ".codex")


def _read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def _strip_mcp_servers(toml):
    """Drop every `[mcp_servers.*]` table, INCLUDING its sub-tables.

    A kept `[mcp_servers.cua_repl]` with `enabled = false` would be harmless, but a kept
    one that is enabled would be a second tool surface in the run -- and "which tools the
    agent had" must stay a property of the experiment.
    """
    keep, skipping = [], False
    for line in toml.splitlines():
        s = line.strip()
        if s.startswith("[") and s.endswith("]"):
            skipping = s[1:-1].startswith("mcp_servers")
        if not skipping:
            keep.append(line)
    return "\n".join(keep).rstrip() + "\n"


def _force_native_memory_off(toml):
    """Flip the three memory switches in-place, preserving every other setting."""
    out = []
    for line in toml.splitlines():
        s = line.strip()
        if s.startswith("memories ="):
            line = "memories = false"
        elif s.startswith("generate_memories ="):
            line = "generate_memories = false"
        elif s.startswith("use_memories ="):
            line = "use_memories = false"
        out.append(line)
    return "\n".join(out).rstrip() + "\n"


def _absolutize(toml, home):
    """Point the catalog/marketplace paths at the copy, absolutely."""
    out = []
    for line in toml.splitlines():
        s = line.strip()
        if s.startswith("model_catalog_json"):
            line = 'model_catalog_json = %s' % json.dumps(
                os.path.join(home, "cc-switch-model-catalog.json"))
        out.append(line)
    return "\n".join(out) + "\n"


def _mcp_table(partition, k, token, repo=REPO):
    env = {"PYTHONIOENCODING": "utf-8", "TAC_USER_ID": partition,
           "TAC_AGENT_ID": "omnimemeval", "TAC_SEARCH_MODE": "real", "TAC_K": str(k)}
    if token:
        env["TAC_MEMORY_TOKEN"] = token
    lines = [
        "",
        "[mcp_servers.tac-memory]",
        'command = "python"',
        'args = ["-m", "runner.memory.tac_mcp_server"]',
        # the server is launched as a module: without a pinned cwd the import only
        # resolves if codex happens to start inside the repo, and a batch runs in a
        # per-case work dir (same failure the claude mount had, measured 2026-11-24)
        "cwd = %s" % json.dumps(
            os.path.join(repo, "code") if os.path.isfile(
                os.path.join(repo, "code", "runner", "__init__.py")) else repo,
            ensure_ascii=False),
        "",
        "[mcp_servers.tac-memory.env]",
    ]
    for kk, vv in env.items():
        lines.append("%s = %s" % (kk, json.dumps(vv, ensure_ascii=False)))
    return "\n".join(lines) + "\n"


def build(home, partition, k=5, token=None, repo=REPO, native_memory_off=True):
    """Create (or refresh) `home` with exactly one tac-memory mount. Returns the path."""
    real = _real_home()
    os.makedirs(home, exist_ok=True)
    cfg = _read(os.path.join(real, "config.toml"))
    cfg = _strip_mcp_servers(cfg)
    if native_memory_off:
        cfg = _force_native_memory_off(cfg)
    cfg = _absolutize(cfg, home)
    cfg += _mcp_table(partition, k, token, repo=repo)
    # written WITHOUT BOM: a BOM in config.toml makes the parser reject line 1
    with open(os.path.join(home, "config.toml"), "w", encoding="utf-8", newline="\n") as f:
        f.write(cfg)
    for name in ("auth.json", "cc-switch-model-catalog.json", "models.json"):
        src = os.path.join(real, name)
        if os.path.isfile(src):
            shutil.copyfile(src, os.path.join(home, name))
    return home


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--home", required=True)
    ap.add_argument("--partition", required=True)
    ap.add_argument("--k", type=int, default=5)
    a = ap.parse_args()
    p = build(a.home, a.partition, k=a.k,
              token=os.environ.get("TAC_MEMORY_TOKEN"))
    print(p)
