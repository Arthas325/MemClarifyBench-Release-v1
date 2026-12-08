# -*- coding: utf-8 -*-
"""Prepare an OpenClaw batch profile for the C=3 (tac-memory) mount.

OpenClaw keeps outbound MCP definitions under `mcp.servers` in the selected profile's
`openclaw.json`. Unlike Claude's `--mcp-config`, there is no per-invocation config-file
argument on the Gateway agent path, so route B does this in two phases:

1. BEFORE the warm Gateway starts, declare one `tac-memory` stdio server in the batch
   profile. The child starts once and is reused by later turns.
2. BEFORE each unit's first turn, switch only `TAC_USER_ID` in that server's environment
   to the unit's memory partition. The trace then proves that the mounted tool existed;
   route B separately proves which memory block reached the model.

Strict isolation: every C=3 batch gets its own named profile. The operator's
`~/.openclaw` is never edited, and no profile left by a C=1/C=2 row is reused.
"""
import json
import os

from .mount_helpers import server_entry

SERVER_NAME = "tac-memory"


def state_root():
    # The experiment writes its OpenClaw state INSIDE the workspace. The user's home is
    # outside this session's writable boundary, so a profile there fails with WinError 5
    # even though the parent directory exists (measured 2026-11-26). An explicit override
    # remains available for operators who deliberately run from another disk.
    # Do NOT consult OPENCLAW_STATE_DIR as a root: it denotes the final state directory
    # (the location of openclaw.json), not a parent containing `openclaw-<profile>`.
    if os.environ.get("EXP_OPENCLAW_STATE_ROOT"):
        return os.environ["EXP_OPENCLAW_STATE_ROOT"]
    # File is experiments/runner/memory/openclaw_config.py: three levels up is
    # `experiments`, whose sibling is the workspace's `_tac_tmp`.
    experiments = os.path.dirname(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__))))
    return os.path.join(os.path.dirname(experiments), "_tac_tmp", "openclaw_state")


def state_dir(profile):
    return os.path.join(state_root(), "openclaw-" + str(profile))


def config_path(profile):
    return os.path.join(state_dir(profile), "openclaw.json")


def explicit_state_dir(profile):
    """The literal directory OpenClaw gets through OPENCLAW_STATE_DIR.

    OpenClaw treats OPENCLAW_STATE_DIR as the final state directory and ignores the
    `--profile` suffix in that mode, while our profile tree uses
    `<root>/openclaw-<name>`. This sibling keeps the canonical profile unchanged and
    gives every CLI/Gateway child one config file with an exact, workspace-local path.
    """
    return os.path.join(state_root(), ".openclaw-" + str(profile) + "-explicit")


def explicit_config_path(profile):
    return os.path.join(explicit_state_dir(profile), "openclaw.json")


def explicit_workspace_dir(profile):
    """A separate OpenClaw workspace that has no sibling `.openclaw-*` entry.

    OpenClaw uses the agent workspace as a discovery root for adjacent state directories.
    If the explicit state dir sits directly beside the profile directory, model discovery
    observed that layout and silently answered `models list` with `{}`. Keeping
    the workspace clean also prevents the harness from inspecting an unrelated profile.
    """
    return os.path.join(state_root(), "runtime", "openclaw-" + str(profile), "workspace")


def sync_explicit(profile):
    """Publish the profile config to the exact state dir watched by OpenClaw."""
    dst = explicit_config_path(profile)
    src = config_path(profile)
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    # State discovery reads the adjacent workspace. It must exist before the first CLI
    # call and must not contain another `openclaw*` state/profile directory.
    os.makedirs(explicit_workspace_dir(profile), exist_ok=True)
    tmp = dst + ".tmp"
    with open(src, encoding="utf-8-sig") as f:
        cfg = json.load(f)
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)
    os.replace(tmp, dst)
    return dst


def _read(path):
    with open(path, encoding="utf-8-sig") as f:
        return json.load(f)


def _write(path, cfg):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def probe_shards():
    """Independent MCP children for evidence probes (never used by batch rows).

    A Gateway keeps an MCP stdio child alive across turns. If one probe wrote a marker and
    the next read from the same server, the returned data would come from the child's
    in-memory state rather than from tac-memory. Distinct server processes and distinct
    partitions prevent that shortcut.
    """
    return {
        "writer": {"partition": "u_c3_openclaw_probe_writer",
                   "server": "tac-memory-probe-writer"},
        "reader": {"partition": "u_c3_openclaw_probe_reader",
                   "server": "tac-memory-probe-reader"},
    }


def activate_probe(profile, role="reader", k=5, token=None):
    """Set the writer or reader shard; the probe reports which one was addressed."""
    shards = probe_shards()
    if role not in shards:
        raise ValueError("unknown OpenClaw probe role %r" % (role,))
    shard = shards[role]
    path = config_path(profile)
    cfg = _read(path)
    servers = (cfg.get("mcp") or {}).get("servers") or {}
    fresh = server_entry(shard["partition"], k=k, token=token)
    fresh["toolFilter"] = {"include": ["memory_add", "tac_prefetch"]}
    servers[shard["server"]] = fresh
    # Keep the canonical server definition clean too. A long-lived Gateway might otherwise
    # retain its earlier tools/list cache when probe and measured batches share a profile.
    canonical = server_entry("u_c3_openclaw_probe_reading", k=k, token=token)
    canonical["toolFilter"] = {"include": ["memory_get"]}
    servers[SERVER_NAME] = canonical
    other = "reader" if role == "writer" else "writer"
    servers.pop(shards[other]["server"], None)
    cfg.setdefault("mcp", {})["servers"] = servers
    _write(path, cfg)
    sync_explicit(profile)
    return {"path": path, "role": role, "server": shard["server"],
            "partition": shard["partition"]}


def clear_probe(profile):
    path = config_path(profile)
    cfg = _read(path)
    servers = (cfg.get("mcp") or {}).get("servers") or {}
    for shard in probe_shards().values():
        servers.pop(shard["server"], None)
    servers.pop(SERVER_NAME, None)
    cfg.setdefault("mcp", {})["servers"] = servers
    _write(path, cfg)
    sync_explicit(profile)
    return path


def build(profile, partition, k=5, token=None):
    """Write the mount into `profile` and return the profile's config path.

    The profile must already have been seeded by OpenclawAdapter (provider and memory
    settings). Refusing a missing profile is deliberate: creating half a config here makes
    Gateway startup fail several seconds later with a misleading "Unknown model".
    """
    path = config_path(profile)
    if not os.path.isfile(path):
        raise FileNotFoundError(
            "OpenClaw batch profile %r has no seeded config at %s; prepare the adapter "
            "before making the C=3 mount" % (profile, path))
    cfg = _read(path)
    servers = (cfg.get("mcp") or {}).get("servers") or {}
    # Preserve unrelated servers; this profile is dedicated to the experiment, but the
    # operator may later add a diagnostic server. Only replace this run's slot.
    servers[SERVER_NAME] = server_entry(partition, k=k, token=token)
    cfg.setdefault("mcp", {})["servers"] = servers
    _write(path, cfg)
    sync_explicit(profile)
    return path


def activate(profile, partition, k=5, token=None):
    """Point the batch profile's tac-memory definitions at THIS unit's partition.

    OpenClaw watches its config, so the change reaches the warm server without stopping
    or rebuilding the Gateway. Every process-wide tac-memory identity on the profile is
    redirected; other server names are left untouched.
    """
    path = config_path(profile)
    cfg = _read(path)
    servers = (cfg.get("mcp") or {}).get("servers") or {}
    fresh = server_entry(partition, k=k, token=token)
    # Preserve the profile's narrow tool filter while replacing the identity fields. The
    # earlier `servers[SERVER_NAME] = fresh` line immediately overwrote the filtered
    # object and expanded the agent-visible surface at unit activation.
    current = servers.get(SERVER_NAME)
    if isinstance(current, dict):
        old_filter = current.get("toolFilter")
        if old_filter:
            fresh["toolFilter"] = old_filter
    servers[SERVER_NAME] = fresh
    cfg.setdefault("mcp", {})["servers"] = servers
    _write(path, cfg)
    sync_explicit(profile)
    return path
