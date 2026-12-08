# -*- coding: utf-8 -*-
"""Where each harness' C=3 mount is materialised on disk, and how to confirm it took.

WHY A SHARED MODULE
Route B (see batch_c3.py) delivers the memory itself, so the mount is not what carries
the payload -- but a row labelled C=3 must still be able to show that the memory system
was actually PRESENT in the run. Each harness has a different mount surface:

    claude    --mcp-config <json> --strict-mcp-config      (per run, argv)
    opencode  OPENCODE_CONFIG=<json>, 'mcp' block          (per run, env, ADDITIVE)
    codex     CODEX_HOME=<dir> with [mcp_servers.*]        (per run, env, NOT expressible
                                                            as -c overrides)
    tac       <global_home>/.tac/settings.json 'mcpServers' (per run, FILE -- measured
                                                            2026-11-25: the cc backend
                                                            IGNORES options.mcpServers and
                                                            reads tac-cli's own settings)
    openclaw  <profile>/openclaw.json 'mcp.servers'        (per run, FILE read by the
                                                            warm batch Gateway)

The surfaces differ; the requirement does not. So the question this module answers is the
same for all of them: given a harness name, a partition and a run id, write the mount
artefact and return the value the adapter must be constructed with.

THE RECORD IS EVIDENCE, NOT A PROMISE
`verify()` re-reads the artefact and reports what is really in it -- including whether the
token is present. It deliberately reports "token_present": never the token.
"""
import json
import os
import tempfile

from .tac_client import mask
from . import openclaw_config

#: harness -> the adapter kwarg that carries the mount
KWARG = {"claude": "mcp_config", "opencode": "mcp_config", "codex": "mcp_config",
         "tac": "mcp_config", "openclaw": "mcp_config"}
#: harness -> the env var the adapter sets from that kwarg (for the trace)
ENV_VAR = {"claude": "argv --mcp-config", "opencode": "OPENCODE_CONFIG",
           "codex": "CODEX_HOME", "tac": "<global_home>/.tac/settings.json",
           "openclaw": "--profile <batch>/openclaw.json:mcp.servers"}


def root():
    """A directory OUTSIDE the agent's work dir, so the mount is never an attachment."""
    d = os.environ.get("EXP_C3_MOUNT_DIR") or os.path.join(tempfile.gettempdir(), "eval_c3_mount")
    os.makedirs(d, exist_ok=True)
    return d


def make(agent, partition, run_id, k=5, token=None, base_dir=None, profile=None):
    """Write the mount artefact for one run and return (value_for_adapter, info).

    `profile` is only used by openclaw: that harness' config file already exists and
    belongs to the warm batch Gateway, so the function edits its `mcp.servers` entry
    instead of inventing a second config surface.
    """
    d = base_dir or root()
    os.makedirs(d, exist_ok=True)
    safe = "".join(c if c.isalnum() or c in "-_." else "_" for c in str(run_id))[:80]
    info = {"agent": agent, "partition": partition, "k": k, "token": mask(token),
            "env_var": ENV_VAR.get(agent)}

    if agent == "claude":
        path = os.path.join(d, "claude_mcp_%s.json" % safe)
        env = {"PYTHONIOENCODING": "utf-8", "TAC_USER_ID": partition,
               "TAC_AGENT_ID": "omnimemeval", "TAC_SEARCH_MODE": "real", "TAC_K": str(k)}
        if token:
            env["TAC_MEMORY_TOKEN"] = token
        from .opencode_config import REPO
        cfg = {"mcpServers": {"tac-memory": {
            "type": "stdio", "command": "python",
            "args": ["-m", "runner.memory.tac_mcp_server"],
            "env": env, "cwd": REPO}}}
        with open(path, "w", encoding="utf-8", newline="\n") as f:
            json.dump(cfg, f, ensure_ascii=False, indent=1)
        info.update({"artifact": path, "kind": "mcp-config-json"})
        return os.path.abspath(path), info

    if agent == "opencode":
        from .opencode_config import build
        path = os.path.join(d, "opencode_%s.json" % safe)
        build(path, partition, k=k, token=token)
        info.update({"artifact": os.path.abspath(path), "kind": "opencode-profile"})
        return os.path.abspath(path), info

    if agent == "codex":
        from .codex_home import build
        path = os.path.join(d, "codex_home_%s" % safe)
        build(path, partition, k=k, token=token)
        info.update({"artifact": path, "kind": "codex-home"})
        return path, info

    if agent == "tac":
        # MEASURED 2026-11-25, in this order:
        #   * data.options.mcpServers is ACCEPTED but never launches the server -- the
        #     agent's tools stayed at the built-in set and no child process appeared.
        #   * tac-cli reads <USERPROFILE>/.tac/settings.json 'mcpServers' instead; with the
        #     entry there, the child DOUBLES (.tac/log/mcp-stdout/tac-memory.stdout.log
        #     shows initialize + tools/list) and the model lists tac-memory_tac_prefetch.
        #   * `cwd` and `PYTHONPATH` in the server entry are NOT honoured, so the launcher
        #     must not need either: `-c` with an explicit sys.path insert is used below.
        #   * the settings file must be written WITHOUT a BOM; PowerShell's Out-File adds
        #     one and the entry is then silently ignored.
        path = os.path.join(d, "tac_settings_%s.json" % safe)
        from .opencode_config import REPO
        from ..adapters.base import NODE  # noqa: F401  (kept for parity with other mounts)
        import sys as _sys
        bootstrap = (
            "import runpy,sys; sys.argv=['tac_mcp_server']; "
            "sys.path.insert(0, %r); "
            "runpy.run_module('runner.memory.tac_mcp_server', "
            "run_name='__main__')" % REPO)
        env = {"PYTHONIOENCODING": "utf-8", "TAC_USER_ID": partition,
               "TAC_AGENT_ID": "omnimemeval", "TAC_SEARCH_MODE": "real", "TAC_K": str(k)}
        if token:
            env["TAC_MEMORY_TOKEN"] = token
        cfg = {"mcpServers": {"tac-memory": {
            "command": _sys.executable,
            "args": ["-X", "utf8", "-c", bootstrap],
            "env": env}}}
        with open(path, "w", encoding="utf-8", newline="\n") as f:
            json.dump(cfg, f, ensure_ascii=False, indent=1)
        info.update({"artifact": os.path.abspath(path), "kind": "tac-settings-json"})
        return os.path.abspath(path), info

    if agent == "openclaw":
        # OpenClaw's supported outbound MCP schema is `mcp.servers` (NOT the Claude-style
        # `mcpServers`). The batch Gateway owns this profile and loads it at boot, so the
        # server definition must exist BEFORE start_gateway(). All run-specific values live
        # in the per-unit environment and the server is merely selected on each turn.
        if not profile:
            raise ValueError("openclaw mount requires the batch profile name")
        # The adapter's seed_profile() writes the same compound mount configuration
        # (server + workspace + memory switches) atomically. Do not refresh that file
        # here with a placeholder: make() only records the partition this run intends to
        # activate. build() remains available for a profile created outside the adapter.
        path = openclaw_config.config_path(profile)
        env = openclaw_server_entry(partition, k=k, token=token)["env"]
        # Per-unit evidence. A batch-wide profile cannot prove "this unit's memory channel
        # came from THIS partition"; this one-file record can, and tampering with it cannot
        # alter the actual mount.
        per_unit = os.path.join(d, "openclaw_unit_%s.json" % safe)
        with open(per_unit, "w", encoding="utf-8", newline="\n") as f:
            json.dump({"profile": profile, "server": "tac-memory",
                       "partition": partition, "k": k,
                       "shell": info.get("sandbox"), "config_path": path}, f,
                      ensure_ascii=False, indent=1)
        info.update({"artifact": path, "unit_artifact": per_unit,
                     "kind": "openclaw-profile-mcp",
                     "partition": partition, "token": mask(env.get("TAC_MEMORY_TOKEN")),
                     "token_present": bool(env.get("TAC_MEMORY_TOKEN"))})
        # Store the real token only in this in-memory adapter value. Trace records use
        # `info`, whose token is already masked by the shared mask() contract. The
        # standalone C=3 driver does not pass a token into prepare(), so resolve the same
        # account-scoped credential as TacClient; otherwise the mounted child is alive but
        # unauthenticated and the trace correctly (but unhelpfully) says mounted=false.
        if not token:
            from .tac_client import TacClient
            token = TacClient(partition).token
        value = {"profile": profile, "server": "tac-memory", "partition": partition,
                 "k": k, "token": token,
                 # Logical profile identity, not the batch Gateway's temporary profile.
                 # The adapter seeds and activates this profile's own config.
                 "config_path": openclaw_config.config_path(profile)}
        return value, info

    raise ValueError("no C=3 mount surface defined for agent %r" % (agent,))


def openclaw_server_entry(partition, k=5, token=None):
    """The exact stdio definition OpenClaw' embedded runner receives.

    The absolute Python path and the `-c` bootstrap keep the child independent of the
    server's cwd/PYTHONPATH. This matters on the Gateway path: the same JSON shape was
    silently ignored in the 2026-11-24 OpenClaw smoke when it was placed under the
    wrong key, so this function is the single source for both the file and the verifier.
    """
    from .mount_helpers import server_entry
    return server_entry(partition, k=k, token=token)


def verify(agent, value):
    """Re-read the artefact and report what is REALLY mounted. Never raises.

    `mounted` is the only field an analysis should gate on. `token_present` exists so a
    silent "the child could not authenticate" is visible here instead of surfacing as an
    empty retrieval three layers later.
    """
    out = {"agent": agent, "value": value, "mounted": False, "server": "tac-memory"}
    try:
        if agent == "claude":
            with open(value, encoding="utf-8") as f:
                cfg = json.load(f)
            srv = (cfg.get("mcpServers") or {}).get("tac-memory") or {}
            env = srv.get("env") or {}
            out.update({"mounted": bool(srv), "cwd": srv.get("cwd"),
                        "token_present": bool(env.get("TAC_MEMORY_TOKEN")),
                        "partition": env.get("TAC_USER_ID"),
                        "cwd_exists": bool(srv.get("cwd")) and os.path.isdir(srv["cwd"])})
        elif agent == "opencode":
            with open(value, encoding="utf-8") as f:
                cfg = json.load(f)
            srv = (cfg.get("mcp") or {}).get("tac-memory") or {}
            env = srv.get("environment") or {}
            out.update({"mounted": bool(srv), "cwd": srv.get("cwd"),
                        "token_present": bool(env.get("TAC_MEMORY_TOKEN")),
                        "partition": env.get("TAC_USER_ID"),
                        # the failure measured 2026-11-25: no cwd -> the module import dies
                        # in whatever directory opencode happens to run from
                        "cwd_is_absolute": bool(srv.get("cwd")) and os.path.isabs(srv["cwd"]),
                        "cwd_exists": bool(srv.get("cwd")) and os.path.isdir(srv["cwd"])})
        elif agent == "codex":
            p = os.path.join(value, "config.toml")
            with open(p, encoding="utf-8") as f:
                toml = f.read()
            # the partition and the token live in the [mcp_servers.tac-memory.env] table;
            # without reading them the codex record cannot answer "whose memory was this"
            # and, under --jobs>1, a mount swapped between threads would look healthy.
            import re
            part = re.search(r'^TAC_USER_ID = "([^"]*)"', toml, re.M)
            out.update({"mounted": "[mcp_servers.tac-memory]" in toml,
                        "artifact": p,
                        "partition": part.group(1) if part else None,
                        "token_present": "TAC_MEMORY_TOKEN" in toml,
                        # codex cannot even start without an auth file (os error 2)
                        "auth_present": os.path.isfile(os.path.join(value, "auth.json")),
                        "catalog_present": os.path.isfile(
                            os.path.join(value, "cc-switch-model-catalog.json")),
                        "native_memory_off": "memories = false" in toml})
        elif agent == "tac":
            with open(value, encoding="utf-8") as f:
                cfg = json.load(f)
            srv = (cfg.get("mcpServers") or {}).get("tac-memory") or {}
            env = srv.get("env") or {}
            token_ok = bool(env.get("TAC_MEMORY_TOKEN"))
            out.update({"artifact": value,
                        "partition": env.get("TAC_USER_ID"),
                        "token_present": token_ok,
                        # MEASURED 2026-11-25: a mount written WITHOUT the token still
                        # "connects"; the agent-side server then cannot authenticate and can
                        # only return an empty block, while the experiment-side prefetch
                        # succeeds -- so `verified` alone said the row was fine. The mount is
                        # therefore only counted as mounted when it can actually authenticate.
                        "mounted": bool(srv) and token_ok,
                        "launcher_self_contained": "sys.path.insert" in " ".join(
                            srv.get("args") or []),
                        "has_bom": False})
        elif agent == "openclaw":
            # `value` is the logical mount returned by make(), not a path. The config that
            # a CLI child ACTUALLY reads is the profile's explicit state directory. The
            # prepare-time config_path can name a profile that the adapter replaces a
            # moment later; checking that path produced mounted=false in otherwise valid
            # runs. Prefer the exact effective path the adapter reports, then verify the
            # same launch contract that the child requires.
            profile = value.get("profile") if isinstance(value, dict) else None
            name = ((value.get("runtime_profile") or profile)
                    if isinstance(value, dict) else None)
            candidates = []
            if isinstance(value, dict):
                for key in ("effective_config_path", "runtime_config_path", "config_path"):
                    if value.get(key):
                        candidates.append(str(value[key]))
            if name:
                candidates.insert(0, openclaw_config.explicit_config_path(name))
                candidates.append(openclaw_config.config_path(name))
            seen, errors = set(), []
            path, cfg = None, None
            for candidate in candidates:
                candidate = os.path.abspath(candidate)
                if candidate in seen:
                    continue
                seen.add(candidate)
                try:
                    with open(candidate, encoding="utf-8-sig") as f:
                        loaded = json.load(f)
                    if isinstance((loaded.get("mcp") or {}).get("servers", {}),
                                  dict) and "tac-memory" in (
                                      loaded.get("mcp") or {}).get("servers", {}):
                        path, cfg = candidate, loaded
                        break
                except Exception as e:  # noqa: BLE001
                    errors.append("%s: %s: %s" % (candidate, type(e).__name__, e))
            if cfg is None:
                raise FileNotFoundError("no config with mcp.servers.tac-memory; "
                                        + " | ".join(errors)[-800:])
            srv = ((cfg.get("mcp") or {}).get("servers") or {}).get("tac-memory") or {}
            env = srv.get("env") or {}
            token_ok = bool(env.get("TAC_MEMORY_TOKEN"))
            expected = (value.get("partition") if isinstance(value, dict) else None)
            partition = env.get("TAC_USER_ID")
            cwd_ok = bool(srv.get("cwd")) and os.path.isdir(str(srv["cwd"]))
            tool_names = sorted((srv.get("toolFilter") or {}).get("include") or [])
            redirect = bool(name) and str(path).lower().startswith(
                os.path.abspath(openclaw_config.explicit_state_dir(name)).lower())
            out.update({
                "artifact": path,
                "profile": profile,
                "runtime_profile": name,
                "effective_config_path": path,
                "state_dir": openclaw_config.explicit_state_dir(name) if name else None,
                "redirected_state_dir": redirect,
                "partition": partition,
                "partition_present": bool(partition),
                "partition_matches": bool(expected) and partition == expected,
                "token_present": token_ok,
                "cwd": srv.get("cwd"),
                "cwd_exists": cwd_ok,
                "launcher_self_contained": (
                    "sys.path.insert" in " ".join(srv.get("args") or [])),
                # `mounted` means the static launch contract is present in the SAME state
                # directory that the CLI/Gateway child reads. It does NOT claim that the
                # MCP subprocess has started; `launcher_launchable` and `live_probe` are
                # the separate process-level evidence.
                "mounted": bool(srv) and token_ok and cwd_ok and bool(partition)
                and (not expected or partition == expected),
                "tool_names": tool_names,
                "tool_filter_ok": bool(tool_names),
                "launcher_launchable": None,
                "live_probe": None,
                "check_errors": errors,
            })
    except Exception as e:  # noqa: BLE001
        out["error"] = "%s: %s" % (type(e).__name__, e)
    return out


def cleanup(agent, value):
    """Remove a per-run mount artefact. Best effort: never fail a finished run."""
    import shutil
    try:
        if not value:
            return
        # openclaw's value is a logical dict for the batch profile, not a disposable
        # artefact; deleting the profile here would pull the config out from under the
        # warm Gateway. The batch owner removes that whole profile after shutdown.
        if agent == "openclaw":
            return
        if agent == "codex" and os.path.isdir(value):
            shutil.rmtree(value, ignore_errors=True)
        elif os.path.isfile(value):
            os.remove(value)
    except Exception:
        pass
