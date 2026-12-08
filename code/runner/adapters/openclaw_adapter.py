# -*- coding: utf-8 -*-
"""OpenClaw CLI adapter (verified against OpenClaw 2026.11.5).

Verified facts:
  - Entry script: <npm prefix>/node_modules/openclaw/openclaw.mjs, run through node.
    The .cmd/.ps1 shims are unusable from Python and noisy from pwsh.
  - `openclaw agent --local -m "<text>" --model <id> --json` runs one embedded turn
    WITHOUT the Gateway: no daemon, no channel, no Control UI needed.
  - The message is passed with `-m/--message`; a bare positional is parsed as a
    subcommand and errors out ("agent has no command ...").
  - `--session-id <id>` reuses one session; omitting it starts a fresh one.
  - Failures surface on stderr as a structured trace, not as JSON, e.g.
        [provider-transport-fetch] ... status=401
        [provider-error] Model request failed ... provider=test model=... status=401
    and the human line "Couldn't sign in to the AI service."
  - The provider baseUrl in ~/.openclaw/openclaw.json must NOT include the trailing
    /chat/completions: OpenClaw appends it for api=openai-completions. With the full
    endpoint every request 401s (verified; identical to the opencode failure).

Native memory: OpenClaw has a whole memory subsystem (memory-core plugin: transcript
recall, rememberAcrossConversations, dreaming, memory_file). Disabling it correctly
takes several independent switches, because each one alone still leaves something on:

    memory.search.enabled                    -> search/recall off
    plugins.entries.memory-core.config.dreaming.enabled -> background ingestion off
    agents.defaults.compaction.memoryFlush.enabled      -> compaction flush off
    plugins.entries.active-memory ...        -> active-memory subagent off
    memory.search.rememberAcrossConversations -> cross-session transcript recall off

They are applied through a DEDICATED PROFILE (`--profile <name>`), which relocates
state to ~/.openclaw-<name>/, so the operator's real agent state is never touched and
each eval run is a clean slate. The adapter writes that profile's config before the
first turn and records the exact settings in `native_memory_off_evidence`.
"""
import json
import os
import re
import shutil
import subprocess
import time

from .native_memory import probe_record
from .base import BaseAdapter, NODE

#: Windows npm installs expose openclaw.mjs rather than a console executable. Set
#: EXP_OPENCLAW_MJS when automatic discovery is insufficient.
OPENCLAW_MJS = os.environ.get("EXP_OPENCLAW_MJS") or shutil.which("openclaw")

#: switches that MUST all be set for a trustworthy "no native memory" condition
MEMORY_OFF_SETTINGS = {
    "memory.search.enabled": False,
    "memory.search.rememberAcrossConversations": False,
    "plugins.entries.memory-core.config.dreaming.enabled": False,
    "agents.defaults.compaction.memoryFlush.enabled": False,
    # THE DECISIVE SWITCH, found 2026-11-19 by probing. None of the four above stops
    # OpenClaw from injecting the workspace context files (MEMORY.md / USER.md / SOUL.md /
    # AGENTS.md) into every session: that injection is not the search subsystem, it is the
    # bootstrap-context path, and disabling the memory-core plugin does NOT stop it either
    # (verified: marker still answered with plugins.entries.memory-core.enabled=false).
    # `agents.defaults.contextInjection` is the documented lever
    # ("always" | "continuation-skip" | "never", source: bootstrap-files resolver).
    # Verified both directions on one profile: "never" -> 不知道, "always" -> marker.
    "agents.defaults.contextInjection": "never",
}

#: C=② must leave the injection path OPEN; only the "off" switches are removed.
MEMORY_ON_OVERRIDES = {
    "agents.defaults.contextInjection": "always",
}


def _mcp_token_from_mount(mount):
    """Mounts written by memory.mount keep a redacted token and the real one separately."""
    if not isinstance(mount, dict):
        return None
    return mount.get("token") or os.environ.get("TAC_MEMORY_TOKEN")


def _remove_c3_mount(cfg):
    servers = (cfg.get("mcp") or {}).get("servers")
    if isinstance(servers, dict):
        servers.pop("tac-memory", None)
        for name in [n for n in servers if str(n).startswith("tac-memory-probe")]:
            servers.pop(name, None)
        if not servers:
            cfg.get("mcp", {}).pop("servers", None)


def _hydrate_openclaw_provider(provider_id, provider):
    """Complete a sparse operator provider row for an isolated OpenClaw profile.

    OpenClaw's custom-provider loader accepts a sparse row but `models list --refresh`
    can emit no row and the first turn then fails with `model_not_found`. The documented
    custom-provider shape (the shape the operator's working C2 profile materializes)
    carries request `api`, input modalities, context/token limits, and a zero cost block.
    Fill only those defaults; never overwrite an authored value.
    """
    out = json.loads(json.dumps(provider or {}))
    out.setdefault("api", "openai-completions")
    models = []
    for row in out.get("models") or []:
        r = dict(row)
        r.setdefault("name", r.get("id", "model"))
        r.setdefault("input", ["text"])
        r.setdefault("reasoning", False)
        r.setdefault("api", out["api"])
        r.setdefault("contextWindow", 128000)
        r.setdefault("maxTokens", 32768)
        r.setdefault("cost", {"input": 0, "output": 0, "cacheRead": 0,
                              "cacheWrite": 0})
        models.append(r)
    out["models"] = models
    return out


def _record_operator_config():
    """Return length+mtime of the REAL OpenClaw config, never its secret contents."""
    p = os.path.join(os.path.expanduser("~"), ".openclaw", "openclaw.json")
    try:
        st = os.stat(p)
        return {"path": p, "size": st.st_size, "mtime_ns": st.st_mtime_ns}
    except OSError:
        return {"path": p, "missing": True}


def _enable_native_tools(cfg, source):
    """MCP tools are plugin-owned in OpenClaw; a restricted profile filters them out."""
    tools = cfg.setdefault("tools", {})
    also = tools.get("alsoAllow")
    if not isinstance(also, list):
        also = []
    if "bundle-mcp" not in also:
        also.append("bundle-mcp")
    tools["alsoAllow"] = also
    if "deny" in tools and "bundle-mcp" in (tools.get("deny") or []):
        raise RuntimeError(
            "OpenClaw profile declares tools.deny=bundle-mcp; refusing to run C=3 with "
            "the MCP tool surface gated off (%s)" % source)


def _disable_native_human_tools(cfg):
    """Remove OpenClaw's ask_user/process workflow from the C=3 measured surface.

    OpenClaw 2026.11.5 exposes `ask_user` through dispatch_action plus a background
    `process` poller. Measured on the 2026-11-27 batch: the model's every protocol
    question became an ask_user tool call, then waited 15-25 s per poll and left a
    dangling job; the CLI returned with the question *already consumed*, so run_case
    sent nothing on the next turn and sometimes waited the full embedded timeout.
    Native human tools also belong to OpenClaw's own orchestration, not to tac-memory.
    Disable them explicitly while retaining the MCP bundle and the read tools.
    """
    tools = cfg.setdefault("tools", {})
    deny = tools.get("deny")
    if not isinstance(deny, list):
        deny = []
    for name in ("ask_user", "process"):
        if name not in deny:
            deny.append(name)
    tools["deny"] = deny
    


class OpenclawAdapter(BaseAdapter):
    name = "openclaw"

    #: C=② : memories go into the workspace memory files OpenClaw injects EVERY turn
    native_memory_mechanism = ("workspace/MEMORY.md (+USER.md) auto-injected into every "
                               "main session; memory-core search index as fallback")

    def __init__(self, model=None, timeout_s=600, max_retries=3, retry_wait=4.0,
                 profile="eval-nomem", agent_id="main", seed_config=True,
                 native_memory_off=True, shared_profile=False, mcp_config=None):
        model = model or os.environ.get("EXP_OPENCLAW_MODEL")
        if not model:
            raise RuntimeError("set EXP_OPENCLAW_MODEL to the OpenClaw model id")
        super().__init__(model=model, timeout_s=timeout_s, max_retries=max_retries,
                         retry_wait=retry_wait, native_memory_off=native_memory_off)
        self.profile = profile
        # This class currently has no gated cross-turn state: C=3's mount is activated on
        # every turn, while sessions remain isolated by the per-unit profile. A Gateway
        # state directory is one SQLite owner, so a future shared live session here would
        # serialise units and break the intended per-unit isolation.
        self.shared_profile = False
        self.agent_id = agent_id
        self.seed_config = seed_config
        self._operator_record = _record_operator_config()
        #: C=3 logical mount: {profile, server, partition, k, token, config_path}.
        #: None in C=1/C=2, where no outbound MCP server may be declared.
        self.mcp_config = mcp_config
        self._mcp_partition = ((mcp_config or {}).get("partition")
                               if isinstance(mcp_config, dict) else None)
        self._mcp_k = int((mcp_config or {}).get("k", 5)) if isinstance(mcp_config, dict) else 5
        self._mcp_token = ((mcp_config or {}).get("token")
                           if isinstance(mcp_config, dict) else None)
        self._mcp_verified = False
        self._mcp_activation = None
        #: True only after the operator's real OpenClaw config is confirmed untouched
        self._operator_record = None
        # C=① : every memory switch off and the workspace memory files blanked.
        # C=② : the SAME workspace files carry the case memories instead.
        # A distinct profile per mode keeps the two rows' state apart: the "off" profile
        # must never be reused as the "on" one, or the second row starts pre-blanked.
        if not native_memory_off:
            self.profile = profile.replace("nomem", "native")
        # A C=3 batch owns an MCP-WIRED profile. mix_profile is a dedicated Gateway profile
        # read by both sides -- the system prompt and the workspace come from the run, not
        # from the profile -- so all three rows keep exactly the same instruction files.
        _mix = getattr(type(self), "_FORCED_MIX_PROFILE", None)
        if _mix:
            self.profile = _mix
        # PER-RUN profile. Verified 2026-11-18: three concurrent batch workers sharing
        # one profile fight over its state lock
        #   "cli_error: failed to acquire gateway state ownership; waited 10ms"
        # and one worker then read the config mid-rewrite ("OpenClaw config could not be
        # read"). Each run therefore gets its own profile directory, which also gives
        # every run a genuinely clean memory state (the point of the NoMem condition).
        self.base_profile = self.profile
        # Multi-agent Gateway path: dial the SAME profile the batch Gateway was started
        # with, otherwise `--agent <id>` is resolved against a different roster and fails
        # with "Unknown agent id". Applied after the C=2 profile rename above on purpose:
        # the forced profile already encodes the batch, and mixing "<forced>-native" in
        # would point the run at a profile that has no Gateway.
        _forced = getattr(type(self), "_FORCED_PROFILE", None)
        if _forced:
            self.profile = _forced
            self.base_profile = _forced
        # Shared-profile mode: one warm profile for the whole batch, wiped between
        # runs. Cuts the ~280 s cold start per run down to a state reset.
        self._session_id = None
        #: pinned per run to work/<run_id>/cwd by start(); None => profile workspace
        self.workspace = None
        self.native_memory_off_evidence = {
            "mechanism": "per-run --profile with every memory switch off",
            "profile": self.profile,
            "state_dir": self.state_dir(),
            "effective_state_dir": self.effective_state_dir(),
            "native_memory_off": self.native_memory_off,
            "settings": dict(MEMORY_OFF_SETTINGS) if self.native_memory_off else {},
            "mcp_config": mcp_config,
        }

    def fresh_profile(self, tag):
        """Point this adapter at an unused per-run profile and seed it."""
        import re
        safe = re.sub(r"[^A-Za-z0-9_.-]", "-", str(tag))[:48]
        self.profile = "%s-%s" % (self.base_profile, safe)
        self.native_memory_off_evidence["profile"] = self.profile
        self.native_memory_off_evidence["state_dir"] = self.state_dir()
        self.native_memory_off_evidence["effective_state_dir"] = self.effective_state_dir()
        out = self.prepare() if self.seed_config else None
        return out

    def reset_for_new_run(self):
        """Wipe everything one run could carry into the next, keeping the profile warm.

        Shared-profile mode (measured 2026-11-19): a fresh profile per run costs the
        Gateway a full cold start (~280 s) on that run's first turn -- MORE than the
        fast turns save. Reusing ONE warm profile for the batch and wiping the
        run-visible state between units keeps the warm path (12-34 s/turn) while
        giving each run the same clean slate.

        What is wiped, and why each could leak:
          workspace/MEMORY.md, USER.md -- injected into every turn as context
          agents/main/agent/           -- session transcripts + the memory index (sqlite)
          agents/main/sessions/        -- transcript files, when present
          workspace/memory/            -- memory-core note store
        The Gateway is stopped first so no process holds those files open.

        C=② note: this is the SAME wipe. The case memories are written back AFTER it
        by seed_native_memories(), so the C=2 run starts from the identical blank slate
        the C=1 run gets -- otherwise the two rows would differ in leftover state as
        well as in the memory path, and no effect could be attributed to either.
        """
        import glob as _glob
        import shutil
        report = {"wiped": [], "failed": []}
        if getattr(self, "_gateway_pid", None):
            self.stop_gateway()
        # The PROFILE workspace is always wiped, and the run workspace too when one is
        # pinned. Both matter: the profile side can hold a stale MEMORY.md from an earlier
        # unit, and the pinned run cwd is where the agent actually looks now.
        targets = [self.workspace_dir()]
        pinned = getattr(self, "workspace", None)
        if pinned and os.path.abspath(str(pinned)) not in [
                os.path.abspath(t) for t in targets]:
            targets.append(str(pinned))
        for ws in targets:
            for name in self.WORKSPACE_MEMORY_FILES:
                p = os.path.join(ws, name)
                if os.path.isfile(p):
                    try:
                        with open(p, "w", encoding="utf-8") as f:
                            f.write("")
                        report["wiped"].append(os.path.join(ws, name))
                    except Exception:
                        report["failed"].append(name)
        ws = targets[0]
        # Session transcripts and the memory index live under the AGENT's own directory.
        # Hard-coding "main" was correct while the batch used one shared agent; on the
        # Gateway path every run registers its OWN agent id (register_run_agent), so the
        # wipe must follow self.agent_id or a previous unit's transcript and memory index
        # would survive into this one -- exactly the leak this method exists to prevent.
        _agent_dir = os.path.join(self.state_dir(), "agents",
                                  getattr(self, "agent_id", None) or "main")
        for t in (os.path.join(_agent_dir, "agent"),
                  os.path.join(_agent_dir, "sessions"),
                  os.path.join(ws, "memory")):
            if os.path.isdir(t):
                shutil.rmtree(t, ignore_errors=True)
                if os.path.isdir(t):
                    report["failed"].append(t)
                else:
                    report["wiped"].append(t)
        # anything left behind that a memory subsystem could read
        leftover = [os.path.relpath(p, self.state_dir())
                    for p in _glob.glob(os.path.join(ws, "**", "*"), recursive=True)
                    if os.path.isfile(p)]
        report["workspace_files_left"] = leftover
        self.native_memory_off_evidence["last_reset"] = report
        return report

    @classmethod
    def bind_gateway_mix(cls, port, token, profile, agent_id="main"):
        """Bind the measured rows to a C=3 profile and remember the worker contract.

        OpenClaw Gateway CLIs resolve their profile in their own process. A CLOSURE
        captured before `main()` later mutates these class attributes would therefore
        still read old values. This binding is installed before workers are submitted, and
        `_MIX_BINDING` makes the rules explicit: every worker uses this profile and one
        fixed roster agent.
        """
        if not agent_id:
            raise ValueError("bind_gateway_mix needs a concrete agent id")
        cls._BOUND_GATEWAY = (int(port), token, str(profile))
        cls._MIX_BINDING = {"profile": str(profile), "agent_id": str(agent_id)}
        cls._FORCED_PROFILE = str(profile)
        cls._FORCED_MIX_PROFILE = str(profile)
        cls.USE_GATEWAY = True

    @classmethod
    def prepare_c3_batch_profile(cls, tag):
        """Seed ONE C=3 profile with the mount BEFORE its Gateway starts.

        `fresh_profile()` is the PER-RUN method: besides its misleading name it also wipes
        the run workspace. For the long-lived Gateway that removed nothing useful at boot
        but its caller then left the profile WITHOUT a single seed, so the measured C=3
        warm path was never actually configured. Call seed_profile directly here.
        """
        ad = cls(native_memory_off=True, shared_profile=True,
                 mcp_config={"profile": "%s-batch" % (tag or "run"),
                             "server": "tac-memory", "partition": "u_unassigned-c3",
                             "k": 5, "token": os.environ.get("TAC_MEMORY_TOKEN")})
        ad.base_profile = "%s-batch" % (tag or "run")
        ad.profile = ad.base_profile
        # The adapter __init__ ran with `_FORCED_MIX_PROFILE=None` (or a previous batch's
        # value), so explicitly install this batch's mount after assigning the profile.
        ad._ensure_mount_binding()
        ad.seed_profile()
        return ad

    @classmethod
    def unbind_gateway(cls):
        """Return the adapter to the normal, per-row profile behavior after shutdown."""
        for name in ("_BOUND_GATEWAY", "_FORCED_PROFILE", "_FORCED_MIX_PROFILE",
                     "_MIX_BINDING"):
            if hasattr(cls, name):
                setattr(cls, name, None)
        cls.USE_GATEWAY = False

    @classmethod
    def bind_gateway(cls, port, token, profile=None, force_profile=None):
        """Make every per-run profile created in this process dial that Gateway.

        The Gateway is a batch-level process; the run profiles are per-run. Without
        this they point at their own (absent) gateway and fail with
        "gateway agent requires credentials before opening a websocket".

        `profile` is the Gateway's OWN profile. It is needed because the agent roster
        the Gateway resolves must be written into the Gateway's config directory, not
        into each run's (see _gateway_state_dir).

        `force_profile`, when set, makes every adapter in this process USE that profile
        name instead of its own base name. This is required for the multi-agent path:
        `--agent <id>` is resolved against the roster of the profile named on the
        command line, so a run adapter that named "eval-nomem" could never see an agent
        registered under "eval-nomem-<tag>-batch" -- measured as
        'Unknown agent id "run-cwd-N". Use "openclaw --profile eval-nomem agents list"'.
        """
        cls._BOUND_GATEWAY = (int(port), token, str(profile) if profile else None)
        cls._FORCED_PROFILE = str(force_profile) if force_profile else None
        # authoritative: a Gateway really is running for this batch, so stop consulting
        # the import-time env snapshot (see the USE_GATEWAY comment).
        cls.USE_GATEWAY = True

    def _apply_gateway_binding(self, cfg):
        bound = getattr(type(self), "_BOUND_GATEWAY", None)
        if not bound:
            return cfg
        port, token = bound[0], bound[1]
        gw = cfg.setdefault("gateway", {})
        gw["mode"] = "local"
        gw["port"] = port
        gw["auth"] = {"token": token}
        return cfg

    # ---------- profile setup ----------
    def state_dir(self):
        # Same workspace-local root as memory.openclaw_config. A profile under the user's
        # home is outside this session's writable boundary and failed with WinError 5,
        # while OpenClaw itself is happy with an isolated state directory anywhere.
        from ..memory import openclaw_config as _openclaw_config
        return _openclaw_config.state_dir(self.profile)

    def effective_state_dir(self):
        """Directory actually passed to OpenClaw (not merely `--profile`).

        In Gateway mode the CLI must read the same lock, config and model cache as the
        long-lived Gateway. Run adapters therefore resolve the batch profile's directory,
        while their physical per-run profile remains only for per-unit evidence.
        """
        from ..memory import openclaw_config as _openclaw_config
        bound = getattr(type(self), "_BOUND_GATEWAY", None)
        if bound and len(bound) >= 3 and bound[2]:
            return _openclaw_config.explicit_state_dir(bound[2])
        return _openclaw_config.explicit_state_dir(self.profile)

    def seed_profile(self):
        """Create the isolated profile's config: memory off + the provider block copied.

        `--profile` relocates the whole config to ~/.openclaw-<name>/, so the new profile
        starts with NO providers and every call fails with "Unknown model". Verified.
        The provider/credential block is therefore copied from the operator's main
        config; ONLY `models` is taken, nothing else (no channels, no agent state).
        """
        cfg_path = os.path.join(self.state_dir(), "openclaw.json")
        os.makedirs(self.state_dir(), exist_ok=True)
        cfg = {}
        if os.path.exists(cfg_path):
            try:
                with open(cfg_path, encoding="utf-8") as f:
                    cfg = json.load(f)
            except Exception:
                cfg = {}
        # 1) providers from the main config (credentials + model catalog)
        main = self._main_models()
        if main:
            models = cfg.setdefault("models", {})
            models.setdefault("mode", "merge")
            # Discovery is the slow, network-dependent part of OpenClaw start-up. The
            # experiment only needs the single gateway model, so hosted metadata refresh is
            # disabled. The provider row is still authored below and fully hydrated to
            # OpenClaw's documented custom-provider shape.
            models.setdefault("catalogRefresh", {})["enabled"] = False
            provs = models.setdefault("providers", {})
            for k, v in (main.get("providers") or {}).items():
                provs.setdefault(k, _hydrate_openclaw_provider(k, v))
        # 2) MIXED C=3 batch: exactly one outbound MCP mount and no native memory. This
        # is applied on EVERY seed, so a stopped half-copy or a leftover plugin cannot
        # become a second treatment. C=1/C=2 never carry an mcp block.
        if getattr(type(self), "_FORCED_MIX_PROFILE", None):
            from ..memory import openclaw_config as _oc
            from ..memory import mount_helpers as _mh
            from ..memory.probe_openclaw_mcp import PROBE_PREFIX
            servers = cfg.setdefault("mcp", {}).setdefault("servers", {})
            if any(str(name).startswith(PROBE_PREFIX) for name in servers):
                # Probe children must never be inherited by a measured row: a stale
                # probe partition is a second memory source. Keep explicit diagnostics.
                for name in [n for n in servers if str(n).startswith(PROBE_PREFIX)]:
                    servers.pop(name, None)
                self.native_memory_off_evidence["probe_servers_removed"] = True
            servers[_oc.SERVER_NAME] = (
                _mh.server_entry(self._mcp_partition or "u_unassigned-c3",
                                 k=self._mcp_k,
                                 token=_mcp_token_from_mount(self.mcp_config)))
            _enable_native_tools(cfg, "_FORCED_MIX_PROFILE")
            _disable_native_human_tools(cfg)
            self._cache_api_models(cfg)
            # Route B already prepends the verified memory block in the first task
            # message. The explicit agent workspace below also contains OpenClaw's
            # generated owner files, but project-context discovery is disabled per agent
            # so those tool instructions never compete with the task.
            agents = cfg.setdefault("agents", {})
            agents.setdefault("defaults", {})["contextInjection"] = "never"
            entry = agents.setdefault("entries", {}).setdefault(self.agent_id, {})
            entry["contextInjection"] = "never"
        elif self.mcp_config:
            from ..memory import openclaw_config as _oc
            from ..memory import mount_helpers as _mh
            servers = cfg.setdefault("mcp", {}).setdefault("servers", {})
            servers[_oc.SERVER_NAME] = (
                _mh.server_entry(self._mcp_partition or "u_unassigned-c3",
                                 k=self._mcp_k,
                                 token=_mcp_token_from_mount(self.mcp_config)))
            _enable_native_tools(cfg, "mcp_config")
            _disable_native_human_tools(cfg)
            self._cache_api_models(cfg)
        # C=3's sole memory channel is tac-memory. OpenClaw's built-in memory-core also
        # exposes a tool literally named `memory_get`; leaving it enabled lets the model
        # call the wrong tool and makes an audit unable to tell which system was queried.
        # Apply the same deny list on both the per-unit profile and a forced batch profile.
        if self.mcp_config or getattr(type(self), "_FORCED_MIX_PROFILE", None):
            tools = cfg.setdefault("tools", {})
            deny = tools.get("deny")
            if not isinstance(deny, list):
                deny = []
            for name in ("memory_get", "memory_search", "memory_add",
                         "memory_delete"):
                if name not in deny:
                    deny.append(name)
            tools["deny"] = deny
        else:
            _remove_c3_mount(cfg)
        # 3) memory switches. C=3 never enables the harness' own memory: its SOLA
        # channel is the mounted tac-memory server. A C=2 profile keeps the harness' own
        # rights open. Old C=2 profiles remain on disk but are not reused by C=3.
        settings = (dict(MEMORY_OFF_SETTINGS)
                    if self.native_memory_off or self.mcp_config
                    else dict(MEMORY_ON_OVERRIDES))
        for dotted, val in settings.items():
            node = cfg
            parts = dotted.split(".")
            for p in parts[:-1]:
                nxt = node.get(p)
                if not isinstance(nxt, dict):
                    nxt = {}
                    node[p] = nxt
                node = nxt
            node[parts[-1]] = val
        cfg = self._apply_gateway_binding(cfg)
        self._apply_workspace(cfg)
        with open(cfg_path, "w", encoding="utf-8") as f:
            json.dump(cfg, f, ensure_ascii=False, indent=2)
        from ..memory import openclaw_config as _oc
        _oc.sync_explicit(self.profile)
        return cfg_path

    #: files OpenClaw seeds into a fresh workspace. They are the agent's own
    #: identity/onboarding scaffolding and must never reach the run's cwd.
    #: Only files OpenClaw actually creates in a workspace.
    #: BOOTSTRAP.md was measured on 2026-11-27 as a recurring attachment distractor: the
    #: model often used its first tool rounds to read it. It is never seeded by the pinned
    #: workspace here, so adding it to this cleanup list used to CREATE the empty file the
    #: model then chose to inspect. openclaw's known names: AGENTS.md, SOUL.md,
    #: TOOLS.md, IDENTITY.md, USER.md, HEARTBEAT.md, MEMORY.md.
    SEEDED_WORKSPACE_FILES = ("AGENTS.md", "IDENTITY.md", "SOUL.md",
                              "USER.md", "MEMORY.md", "HEARTBEAT.md", "TOOLS.md")

    def _apply_workspace(self, cfg):
        """Point the agent's workspace at THIS RUN's cwd.

        Verified 2026-08-19 (OpenClaw 2026.11.5): `openclaw agent` does NOT use the
        process cwd as the workspace -- it always resolves to the profile's own
        `~/.openclaw-<profile>/workspace`. Consequence, measured on the real traces:
        attachments staged into work/<run_id>/cwd were INVISIBLE to the agent, which then
        told the user "工作目录里只有 AGENTS.md、BOOTSTRAP.md、..." and asked where the
        file was. Every openclaw row was therefore measured WITHOUT its attachment -- a
        silent, total loss of the attachment dimension for that harness.

        `agents.entries.<id>.workspace` is the supported per-agent key (`agents.list` is
        the legacy spelling and is rejected by config validation).
        """
        if not getattr(self, "workspace", None):
            return cfg
        agents = cfg.setdefault("agents", {})
        entries = agents.setdefault("entries", {})
        # On the forced C=3 profile the Gateway loads this file once at boot. Rewriting
        # only its workspace would not reach that in-memory roster, so the adapter
        # explicitly reloads the config after writing it at the unit boundary.
        entries.setdefault(self.agent_id, {})["workspace"] = str(self.workspace)
        return cfg

    def _cache_api_models(self, cfg):
        """Populate the model cache that a cold Gateway otherwise discovers over HTTP.

        Measured 2026-11-27: a fresh C=3 Gateway spent ~90-110 s before `ready`; the
        profile disables catalog refresh but had no `models list` file for the runtime to
        read. The run adapter registers its provider model at runtime instead.
        """
        try:
            entries = []
            for pid, prov in ((cfg.get("models") or {}).get("providers") or {}).items():
                for row in prov.get("models") or []:
                    key = "%s/%s" % (pid, row.get("id"))
                    entries.append({"key": key, "name": row.get("name") or row.get("id"),
                                    "input": row.get("input") or ["text"],
                                    "contextWindow": row.get("contextWindow", 128000),
                                    "local": False, "available": True, "tags": ["default"]})
            state = os.path.dirname(self.effective_state_dir())
            path = os.path.join(state, "models.json")
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w", encoding="utf-8", newline="\n") as f:
                json.dump({"count": len(entries), "models": entries}, f,
                          ensure_ascii=False, indent=2)
        except Exception as e:  # noqa: BLE001
            self.native_memory_off_evidence["model_cache_error"] = str(e)

    def reload_config(self, timeout_s=20):
        """Make a written profile config visible to the long-lived Gateway.

        OpenClaw watches `openclaw.json`; the read-through below also lets the adapter
        verify the workspace value it just wrote without mutating the agent roster.
        """
        # A read has no side effects but goes through the same config loader and capture
        # as the turn that follows it.
        rc, out, err, dur = self.spawn(
            [NODE, OPENCLAW_MJS, "config", "get", "agents.entries.main.workspace"],
            self.workspace_dir(), timeout_s=timeout_s)
        return {"rc": rc, "seconds": round(dur, 1),
                "log": ((out or "") + (err or ""))[-300:]}

    def set_workspace(self, cwd):
        """Set the workspace for this run and re-seed the profile config."""
        self.workspace = str(cwd)
        if self.seed_config:
            return self.seed_profile()
        return None

    #: prefix for the per-run agent ids used by the multi-agent Gateway path
    RUN_AGENT_PREFIX = "run"

    def _gateway_state_dir(self):
        """Profile directory the batch Gateway actually reads.

        The agent roster MUST be written here, not into this run's own profile: the
        Gateway is a batch-level process started with `--profile <batch>`, and it
        resolved `--agent <id>` against ITS config. Measured 2026-11-20: registering the
        run agent in the per-run profile produced
            "cli_error: invalid agent params: unknown agent id \"run-cwd-63680\""
        because the Gateway never looked at that file, leaving its own `agents.entries`
        empty. So registration is redirected to the Gateway's profile when one is bound.
        """
        bound = getattr(type(self), "_BOUND_GATEWAY", None)
        if bound and len(bound) > 2 and bound[2]:
            from ..memory import openclaw_config as _openclaw_config
            return _openclaw_config.state_dir(str(bound[2]))
        return self.state_dir()

    def register_run_agent(self, cwd):
        """Give THIS run its own agent entry in the SHARED profile, pointed at `cwd`.

        Why this exists (measured 2026-11-20). Until now a batch had two bad options:

          --local                 correct (attachments visible) but ~93 s/turn, because
                                  every turn re-boots the embedded runtime.
          --openclaw-gateway      fast (~29 s/turn) but REFUSED for any attachment case,
                                  because Gateway mode forced ONE shared profile and the
                                  workspace was resolved from that profile's single
                                  `agents.entries.main.workspace` -- so every parallel
                                  worker overwrote the last writer's value.

        The premise behind that refusal was too pessimistic. `agents.entries` is keyed by
        agent id, and `openclaw agent --agent <id>` speaks as that id, so ONE warm Gateway
        can host many agents, each with its OWN workspace. Verified on a live Gateway:
        agent A saw only _gwtest_a and reported MARKER_A_12345, agent B saw only _gwtest_b
        and reported MARKER_B_67890 -- no bleed, no shared state.

        Two config conditions are required and both were found by hitting them:
          - `agents.ownership = "explicit"`, else config validation rejects any roster
            with more than one entry ("multi-agent rosters require agents.ownership").
          - each entry carries its own `workspace`; the process cwd is still ignored.

        Caveat carried into the run's evidence, not hidden: leaving several agents
        registered keeps their state dirs, so `reset_for_new_run` must not assume a single
        agent. And the Gateway serialises requests internally (measured: 3 parallel turns
        took 230 s versus 193 s sequential), so concurrency is NOT the speed lever here --
        the per-turn boot is.

        Returns the agent id to pass to --agent.
        """
        # The id must be unique PER RUN, not per process. Using only the basename+pid
        # meant every run in one batch worker produced the SAME id: the first
        # registration succeeded and every later run got
        #   'agent "run-cwd-61512" already exists ... The outcome may be partial'
        # -- and, worse, the live agent would have kept pointing at the FIRST run's
        # workspace, so a later run would silently read another case's files. A hash of
        # the full cwd keeps the id readable and stable for a given run directory.
        import hashlib
        tag = hashlib.sha1(str(cwd).encode("utf-8")).hexdigest()[:10]
        safe = re.sub(r"[^A-Za-z0-9_.-]", "-", str(cwd).rstrip("\\/").split("\\")[-1])[:28]
        agent_id = "%s-%s-%s" % (self.RUN_AGENT_PREFIX, safe, tag)

        # Register through the OFFICIAL CLI, in the GATEWAY's profile.
        #
        # Writing `agents.entries.<id>.workspace` straight into the JSON was tried first
        # and does NOT work on the Gateway path. Two independent failures, both measured
        # 2026-11-20:
        #   1. hand-written roster in the RUN's profile ->
        #      'invalid agent params: unknown agent id "run-cwd-63680"'  (the Gateway
        #      resolves --agent against ITS OWN profile's roster, which stayed empty);
        #   2. same roster written into the GATEWAY's profile -> still unknown, because
        #      the Gateway had already loaded its config and the error text ("Use --profile
        #      eval-nomem agents list") shows it validating against the profile the CALLER
        #      names, not merely the file we edited.
        # `agents add --non-interactive --workspace` is the supported mutation: it updates
        # the roster in the form the CLI resolves, so the id exists for `--agent`.
        bound = getattr(type(self), "_BOUND_GATEWAY", None)
        gw_profile = bound[2] if bound and len(bound) > 2 and bound[2] else self.profile
        # fall back to the env channel for the same reason _use_gateway() does: the class
        # attribute did not reach the workers reliably, and the profile must match the
        # Gateway's or `agents add` writes into a roster the caller never consults.
        if gw_profile == self.profile:
            gw_profile = os.environ.get("EXP_OPENCLAW_GATEWAY_PROFILE") or gw_profile
        # RETRY the registration. Measured 2026-11-22/23: as the Gateway aged, `agents
        # add` began timing out, and because the result was never checked the run went on
        # to call `--agent <id>` anyway and failed with
        #     'Unknown agent id "run-cwd-cbc7a248f5"'
        # That wasted a whole unit per occurrence and looked like a code bug rather than
        # an overloaded Gateway. Three attempts with backoff, then an explicit failure the
        # caller can act on.
        ok, detail, attempts = False, "", 0
        for attempt in range(3):
            attempts = attempt + 1
            try:
                proc = subprocess.run(
                    [NODE, OPENCLAW_MJS, "agents", "add",
                     agent_id, "--non-interactive", "--workspace", str(cwd), "--json"],
                    capture_output=True, text=True, timeout=180, env=self.child_env(),
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                out = (proc.stdout or "") + (proc.stderr or "")
                if proc.returncode == 0:
                    ok, detail = True, out[-300:]
                    break
                # "already exists" from an earlier attempt is success for our purposes,
                # provided the workspace matches what this run needs.
                if "already exists" in out and str(cwd) in out:
                    ok, detail = True, out[-300:]
                    break
                detail = out[-300:]
            except Exception as e:
                detail = "agents add failed: %s" % e
            if attempt < 2:
                time.sleep(3.0 * (attempt + 1))
        self.agent_id = agent_id
        self.workspace = str(cwd)
        self.native_memory_off_evidence["transport"] = "gateway:%s" % (
            getattr(type(self), "_BOUND_GATEWAY", (None,))[0])
        self.native_memory_off_evidence["gateway_run_agent"] = {
            "agent_id": agent_id, "workspace": str(cwd), "profile": gw_profile,
            "registered": bool(ok), "attempts": attempts,
            "detail": detail.strip()[:600],
        }
        # Fail LOUDLY instead of proceeding: sending `--agent <id>` for an id the roster
        # does not contain can only produce 'Unknown agent id', which the caller then
        # records as a legitimate (failed) run. Raising lets the batch treat it as
        # infrastructure trouble -- retry the unit after the Gateway is recycled --
        # rather than as the agent's behaviour.
        if not ok:
            raise RuntimeError(
                "openclaw agent registration failed after %d attempts for %s: %s"
                % (attempts, agent_id, detail.strip()[:300]))
        return agent_id

    def clean_seeded_context(self, cwd):
        """BLANK (never delete) OpenClaw's onboarding scaffolding in the run's cwd.

        With the workspace pinned to the run cwd, OpenClaw seeds ITS OWN AGENTS.md /
        BOOTSTRAP.md / SOUL.md / IDENTITY.md / USER.md there. Those files are harness
        instrumentation, not task input, and BOOTSTRAP.md in particular makes the agent ask
        how to address the user INSTEAD of working on the task -- so their CONTENT must not
        reach the model.

        They must be blanked, not removed. Verified 2026-11-19: deleting them made every
        turn of the next run fail with
            cli_error: OpenClaw workspace appears to have disappeared after a recent
            initialization: <cwd>. Refusing to reseed BOOTSTRAP.md over a recently
            attested workspace.
        (source: workspace-state-identity / ensureAgentWorkspace). OpenClaw attests the
        workspace by its seeded files and refuses to work when they vanish, so deleting
        them silently killed 9/9 runs. An empty file keeps the attestation valid while
        carrying nothing into the prompt.

        EXCEPT under C=②: there MEMORY.md / USER.md are the DELIVERY CHANNEL written by
        seed_native_memories(), so blanking them would destroy exactly the memories this
        row measures (verified: the delivery check caught that variant as 0/1).
        """
        import os as _os
        names = list(self.SEEDED_WORKSPACE_FILES)
        # The pinned workspace really IS seeded by openclaw 2026.11.5. Leaving these five
        # prompt files intact made a no-attachment case cost 30-50% more turns: the model
        # spent its first calls on ls/read/find around BOOTSTRAP.md, whose non-empty body
        # later poisoned `wrote_files`. Blank them after the seed, retaining their presence
        # for workspace attestation.
        if not self.native_memory_off:
            names = [n for n in names if n not in self.WORKSPACE_MEMORY_FILES]
        else:
            names = ["AGENTS.md", "BOOTSTRAP.md", "IDENTITY.md", "SOUL.md",
                     "USER.md", "MEMORY.md", "HEARTBEAT.md", "TOOLS.md"]
        blanked = []
        for name in names:
            p = _os.path.join(str(cwd), name)
            try:
                if _os.path.isfile(p):
                    if _os.path.getsize(p) == 0:
                        blanked.append(name)
                        continue
                    with open(p, "w", encoding="utf-8") as f:
                        f.write("")
                    blanked.append(name)
            except Exception:
                pass
        if blanked:
            self.native_memory_off_evidence.setdefault("seeded_context_blanked", [])
            for n in blanked:
                if n not in self.native_memory_off_evidence["seeded_context_blanked"]:
                    self.native_memory_off_evidence["seeded_context_blanked"].append(n)
        return blanked

    @staticmethod
    def _main_models():
        """Read models.providers from the operator's main config, tolerantly.

        openclaw.json is JS-object style (unquoted keys, trailing commas), so a strict
        json.load fails; strip those first.
        """
        import re
        p = os.path.join(os.path.expanduser("~"), ".openclaw", "openclaw.json")
        try:
            # utf-8-sig: the file carries a BOM, and a leading \ufeff makes the
            # unquoted-key regex swallow the first key ("models" -> "\ufeffmodels").
            with open(p, encoding="utf-8-sig") as f:
                raw = f.read()
        except Exception:
            return {}
        try:
            return (json.loads(raw) or {}).get("models") or {}
        except Exception:
            pass
        # json5-ish cleanup. A regex that strips // comments EATS the "//" inside
        # "https://..." (verified: it truncated baseUrl and broke the parse), so walk
        # the text once, tracking string state, and only drop comment text outside strings.
        out, i, n, in_str, esc = [], 0, len(cleaned_src := raw), False, False
        while i < n:
            c = cleaned_src[i]
            if in_str:
                out.append(c)
                if esc:
                    esc = False
                elif c == "\\":
                    esc = True
                elif c == '"':
                    in_str = False
                i += 1
                continue
            if c == '"':
                in_str = True
                out.append(c)
                i += 1
                continue
            if cleaned_src.startswith("//", i):
                j = cleaned_src.find("\n", i)
                i = n if j < 0 else j
                continue
            if cleaned_src.startswith("/*", i):
                j = cleaned_src.find("*/", i + 2)
                i = n if j < 0 else j + 2
                continue
            out.append(c)
            i += 1
        cleaned = "".join(out)
        cleaned = re.sub(r",(\s*[}\]])", r"\1", cleaned)
        cleaned = re.sub(r"([{,\s])([A-Za-z_][A-Za-z0-9_-]*)\s*:", r'\1"\2":', cleaned)
        try:
            return (json.loads(cleaned) or {}).get("models") or {}
        except Exception:
            return {}

    def prepare(self):
        cfg_path = None
        if self.seed_config:
            cfg_path = self.seed_profile()
            if self.native_memory_off:
                # Blank the PROFILE workspace's memory files (the place a stale MEMORY.md
                # from an earlier run would still live). The run's own cwd is cleared by
                # reset_workspace_memory() in start() once that cwd is known.
                self.reset_workspace_memory(profile_dir=True)
        if self.mcp_config:
            if not cfg_path:
                raise RuntimeError("C=3 OpenClaw mount needs a seeded profile config")
            from ..memory import mount as _mount
            # Verify the profile this adapter ACTUALLY seeded, not the temporary profile
            # that route B proposed before run_case renamed the run.
            self._ensure_mount_binding()
            # seed_profile() writes both the canonical and explicit state copies first,
            # so verify now reads the exact config the next CLI child will load.
            self.native_memory_off_evidence["mcp_mount"] = _mount.verify(
                "openclaw", self.mcp_config)
        return cfg_path

    def _ensure_mount_binding(self):
        """Bind the logical C=3 mount to this adapter's current runtime profile."""
        from ..memory import openclaw_config as oc
        if not isinstance(self.mcp_config, dict):
            return
        cfg = self.mcp_config
        bound_profile = cfg.get("runtime_profile")
        if bound_profile == self.profile:
            return
        cfg["profile"] = self.profile
        cfg["runtime_profile"] = self.profile
        cfg["config_path"] = oc.config_path(self.profile)
        cfg["effective_config_path"] = oc.explicit_config_path(self.profile)
        self._mcp_verified = True

    #: files OpenClaw injects into EVERY turn from the agent workspace
    WORKSPACE_MEMORY_FILES = ("MEMORY.md", "USER.md")

    def workspace_dir(self):
        """The agent's CURRENT workspace.

        Normally this is the run's cwd (workspace is pinned per run); it falls back to the
        profile's own workspace dir for the probe, which runs without a run cwd.
        """
        ws = getattr(self, "workspace", None)
        if ws:
            return str(ws)
        from ..memory import openclaw_config as oc
        return oc.explicit_workspace_dir(self.profile)

    def reset_workspace_memory(self, profile_dir=False):
        """Blank the agent-workspace memory files that OpenClaw injects every turn.

        Verified leak: after a plain "remember the number 42" turn, the profile's
        workspace/MEMORY.md had been auto-written with "The user's favorite /
        remembered number is 42", and every later session in that profile received it
        -- even with memory.search off. These files are *workspace context*, not the
        search index, so they must be neutralised separately. Blanked rather than
        deleted: OpenClaw recreates them, and an empty file is honest and inspectable.

        `profile_dir=True` targets the PROFILE's bounded runtime workspace instead of
        the pinned run workspace; prepare() needs that, because at that point the run's
        cwd is not known yet and a stale profile-side MEMORY.md would otherwise survive.
        """
        ws = self.workspace_dir()
        os.makedirs(ws, exist_ok=True)
        touched = []
        for name in self.WORKSPACE_MEMORY_FILES:
            p = os.path.join(ws, name)
            if os.path.isfile(p):
                try:
                    with open(p, "w", encoding="utf-8") as f:
                        f.write("")
                    touched.append(name)
                except Exception:
                    pass
        self.native_memory_off_evidence["workspace_memory_blanked"] = touched
        return touched

    def check_native_memory(self):
        """Verify the switches actually landed in the profile config.

        C=2 does NOT need the switches off (the memory subsystem is the channel), so the
        check is inverted there: what must be proven is that the profile has NOT been
        left in the C=1 "everything off" state, which would silently make this row a
        duplicate of C=1.
        """
        problems = []
        cfg_path = os.path.join(self.state_dir(), "openclaw.json")
        try:
            with open(cfg_path, encoding="utf-8") as f:
                cfg = json.load(f)
        except Exception as e:
            return ["profile config unreadable (%s): memory state cannot be proven" % e]
        if not self.native_memory_off:
            still_off = []
            for dotted, want in MEMORY_OFF_SETTINGS.items():
                node = cfg
                ok = True
                for p in dotted.split("."):
                    if not isinstance(node, dict) or p not in node:
                        ok = False
                        break
                    node = node[p]
                if ok and node == want:
                    still_off.append(dotted)
            if still_off:
                problems.append(
                    "C=2 profile still has the C=1 memory switches off (%s): this run "
                    "would measure prompt-off/native-off, not native memory"
                    % ", ".join(still_off))
            return problems
        for dotted, want in MEMORY_OFF_SETTINGS.items():
            node = cfg
            ok = True
            for p in dotted.split("."):
                if not isinstance(node, dict) or p not in node:
                    ok = False
                    break
                node = node[p]
            if not ok or node != want:
                problems.append("%s is %r, expected %r" % (dotted, node if ok else "<unset>", want))
        return problems

    # ---------- public API ----------
    # ---------- C=2: native memory ----------
    #: the workspace file OpenClaw loads into the MAIN session on every turn.
    #: Verified 2026-11-19: MEMORY.md is auto-injected (marker answered 2/2), while a
    #: note under workspace/memory/ is NOT -- it is only reachable through memory search,
    #: so it is unsuitable as the delivery channel of this row.
    NATIVE_MEMORY_FILE = "MEMORY.md"

    def seed_native_memories(self, memories, cwd):
        """C=② : write the case memories into the workspace MEMORY.md.

        Must be called AFTER reset_for_new_run()/fresh_profile() (run_case does exactly
        that), so the file starts empty and holds only this case's memories.

        The block is the SAME build_memory_block() text C=① prepends to the first user
        message, so the model reads identical content either way; only the channel
        differs (prompt turn 1 vs. workspace context on every turn). That is the point
        of the C axis: hold the content fixed, vary the delivery.
        """
        from ..config import build_memory_block
        if not memories:
            # NoMem+C=2: leave the file blank. An empty MEMORY.md is the honest state
            # "the channel is live but carries nothing" and the probe can still prove
            # the channel is open.
            self.native_memory_seeded = []
            self.native_memory_store_paths = []
            return []
        # The run's cwd IS the agent workspace now (see _apply_workspace), so the memory
        # file must be written THERE -- writing it to ~/.openclaw-<profile>/workspace
        # would put it somewhere the agent no longer looks.
        #
        # The workspace is assigned here as well as in start(): run_case calls
        # seed_native_memories() BEFORE the first turn, and native_memory_dump() (which
        # proves the delivery) reads back from workspace_dir(). Without this assignment
        # the file was written to the right place but READ from the profile dir, so the
        # delivery check reported 0/N and flagged a perfectly good run (verified
        # 2026-11-19: MEMORY.md on disk was correct while n_delivered was 0).
        self.set_workspace(cwd)
        ws = str(cwd)
        os.makedirs(ws, exist_ok=True)
        p = os.path.join(ws, self.NATIVE_MEMORY_FILE)
        with open(p, "w", encoding="utf-8") as f:
            f.write(build_memory_block(list(memories)))
        self.native_memory_seeded = list(memories)
        self.native_memory_store_paths = [p]
        # the search index would otherwise serve the PREVIOUS run's chunks
        try:
            self.index_memory()
        except Exception:
            pass
        return [p]

    def index_memory(self):
        """Rebuild the memory-core index from the current workspace files.

        OpenClaw keeps a sqlite index (agents/main/agent/openclaw-agent.sqlite). Without
        this it still serves stale chunks from the run that occupied the profile before,
        which is cross-run bleed through the back door.
        """
        rc, out, err, dur = self.spawn(
            [NODE, OPENCLAW_MJS, "memory", "index",
             "--agent", self.agent_id, "--force"],
            self.workspace_dir())
        return {"returncode": rc, "out": (out or "").strip()[-300:], "s": round(dur, 1)}

    def native_memory_dump(self):
        """What OpenClaw would inject into a main session, verbatim (for the trace)."""
        out = []
        for name in self.WORKSPACE_MEMORY_FILES:
            p = os.path.join(self.workspace_dir(), name)
            if os.path.isfile(p):
                try:
                    with open(p, encoding="utf-8-sig") as f:
                        out.append(f.read())
                except Exception:
                    pass
        return "\n".join(out)

    def probe_write(self, marker):
        """Fresh profile -> blank every memory surface -> write ONLY the marker."""
        import re
        self.fresh_profile("probe-%s" % re.sub(r"[^A-Za-z0-9]", "", marker)[:12])
        ws = self.workspace_dir()
        os.makedirs(ws, exist_ok=True)
        touched = []
        for name in self.WORKSPACE_MEMORY_FILES:
            p = os.path.join(ws, name)
            with open(p, "w", encoding="utf-8") as f:
                f.write("")
            touched.append(p)
        p = os.path.join(ws, self.NATIVE_MEMORY_FILE)
        with open(p, "w", encoding="utf-8") as f:
            f.write("\n- " + probe_record(marker))
        self.native_memory_store_paths = [p]
        self.probe_cwd = os.path.join(self.workspace_dir(), "probe_cwd")
        os.makedirs(self.probe_cwd, exist_ok=True)
        return touched + [p]

    def probe_ask(self, question, cwd):
        """One throwaway session in the probe's own profile."""
        argv = self._base_argv() + ["-m", question]
        rc, text, error, usage, meta, err, dur = self.spawn_retry(argv, cwd, self._extract)
        return text

    def _use_gateway(self):
        """Is this run talking to a batch Gateway? Decided at CALL time, not import time.

        Three separate traps were hit here, all silent and all measured 2026-11-20:

        1. `USE_GATEWAY` alone is not enough. It is assigned in the class body, so it is
           frozen when the module is imported -- and the batch binds the Gateway later.
        2. Setting `cls.USE_GATEWAY = True` from bind_gateway() LOOKS right but loses to
           the class body, which runs at import and is defined FURTHER DOWN the class.
        3. Even `cls._BOUND_GATEWAY` did not reach the workers reliably here; traces
           kept showing `transport: None` while turns ran at 14-26 s (i.e. the warm
           Gateway WAS being used) and `workspace_memory_off_evidence` recorded the
           start-phase blanking. So the class attribute is not a dependable channel.

        The environment is: it is set once by par_batch.main() before the pool starts and
        is inherited by the worker threads (and by any subprocess). Both a live binding
        and the env var are accepted, whichever is set.
        """
        if getattr(type(self), "_BOUND_GATEWAY", None):
            return True
        env = os.environ.get("EXP_OPENCLAW_GATEWAY", "")
        if env not in ("", "0", "false"):
            return True
        return bool(getattr(type(self), "USE_GATEWAY", False))

    def start(self, prompt, cwd, attachments=()):
        # Bind the agent's workspace to THIS run's cwd so the staged attachments are
        # actually visible (see _apply_workspace). Done here, not in __init__, because
        # the cwd is only known once the run has staged its files.
        #
        # On the Gateway path the binding must go through a per-run AGENT entry instead:
        # in Gateway mode the workspace is resolved by the Gateway process from the
        # profile config, so writing `agents.entries.main.workspace` here would be a
        # last-writer-wins race across parallel workers. register_run_agent gives this
        # run its own id, which is what makes Gateway mode safe with attachments.
        if self._use_gateway() and getattr(type(self), "_FORCED_MIX_PROFILE", None):
            # The optimized C=3 path: one fixed agent per agent state directory; the
            # absolute workspace travels with each request, avoiding both the config
            # rewrite race and the measured 4-5 minute `agents add` step.
            self._workspace_only_gateway(cwd)
        elif self._use_gateway():
            self.register_run_agent(cwd)
        else:
            # Leave an explicit, per-run record of WHY the embedded path was taken.
            # Without it a Gateway batch that silently fell back looked identical to a
            # correctly-embedded one: fast-ish turns, attachments visible, no evidence.
            self.native_memory_off_evidence["gateway_branch"] = {
                "use_gateway": False,
                "class_bound": getattr(type(self), "_BOUND_GATEWAY", None),
                "class_use_gateway": getattr(type(self), "USE_GATEWAY", None),
                "env_gateway": os.environ.get("EXP_OPENCLAW_GATEWAY"),
                "env_profile": os.environ.get("EXP_OPENCLAW_GATEWAY_PROFILE"),
                "instance_profile": self.profile,
            }
            self.set_workspace(cwd)
        # cleared per run: OpenClaw rewrites MEMORY.md/USER.md from each session, and a
        # previous case's content would otherwise be injected into this one.
        # Skipped when native memory is the variable under test (C=2 row): there the
        # workspace files ARE the delivery channel and were just written by
        # seed_native_memories().
        if self.native_memory_off:
            self.reset_workspace_memory()
        # Let OpenClaw do its one-time seed FIRST, then blank whatever it wrote. Ordering
        # matters: verified 2026-11-19, blanking before the process had ever initialised
        # the workspace meant the seed ran anyway inside that very turn, so the agent
        # still saw BOOTSTRAP.md ("你希望我怎么称呼") instead of the task. Seeding first
        # also satisfies the workspace attestation, so later turns do not trip the
        # "workspace appears to have disappeared" refusal that deleting the files caused.
        self._prime_workspace(cwd)
        if self.mcp_config:
            self._activate_c3_mount()
        argv = self._base_argv() + ["-m", prompt]
        rc, text, error, usage, meta, err, dur = self.spawn_retry(argv, cwd, self._extract)
        if (meta or {}).get("session_id"):
            self._session_id = meta["session_id"]
        # blank again after the turn: the agent may have rewritten USER.md/MEMORY.md
        if self.native_memory_off:
            self.clean_seeded_context(cwd)
        return self.result("start", rc, text, error, usage, meta, err, dur,
                           session_id=self._session_id)

    def _workspace_only_gateway(self, cwd):
        """Rebind this unit to the batch profile WITHOUT registering a new agent.

        Measured 2026-11-26 on the failed C2 gateway batch: a full profile reset stopped
        the Gateway, then `agents add` spent 240-280 s per unit (and sometimes returned
        "already exists" after a successful partial write). Gateway health stayed fine
        throughout, so recycling did not fix the bottleneck.

        The OpenClaw CLI does not forward the request-level `cwd` for ordinary callers
        (verified in 2026.11.5: `agent-request-preflight` reserves it for plugin-owned
        subagents). The supported per-run workspace is therefore the agent entry's
        `workspace`, selected via one fixed agent rather than a full `agents add` roster
        mutation. That distinction removes the measured 240-280 s registration while
        retaining the same workspace semantics as private profiles.
        """
        self.agent_id = "main"
        self.workspace = str(cwd)
        # Assign the workspace ONLY to CLI-required configuration, not to the Gateway's
        # in-memory roster. The Gateway's state directory can only be changed before its
        # first model catalog is initialized (see OpenClaw `agent_database_leases`), while
        # `--cwd` pins the session root for each turn. This removes both the expensive
        # `agents add` and a mid-batch Gateway restart.
        self.native_memory_off_evidence["transport"] = "gateway:%s" % (
            getattr(type(self), "_BOUND_GATEWAY", (None,))[0])
        self.native_memory_off_evidence["gateway_run_agent"] = {
            "agent_id": self.agent_id, "workspace": str(cwd),
            "profile": self.profile,
            "registered": False,
            "registration_required": False,
            "workspace_selection": "agent --cwd (per session)",
            "registration_skipped": "fixed batch agent; no CLI agents.add",
        }

    def _activate_c3_mount(self):
        """Bind and verify this unit's mount on the exact runtime state directory.

        `mounted` is a static launch-contract check. Authentication/process reachability
        are reported separately by the route-B delivery record, which performs a real
        write and retrieval before any model turn.
        """
        from ..memory import openclaw_config as oc
        from ..memory.mount import verify as verify_mount
        t0 = time.time()
        rec = {}
        try:
            path = oc.activate(self.profile, self._mcp_partition, k=self._mcp_k,
                               token=self._mcp_token)
            self._ensure_mount_binding()
            rec = {"profile": self.profile, "partition": self._mcp_partition,
                   "config_path": path,
                   "effective_config_path": oc.explicit_config_path(self.profile),
                   "reload": {"rc": None, "seconds": 0.0,
                              "log": "skipped: embedded path reloads config per turn"}}
            if self._use_gateway():
                # A warm Gateway is the only transport with an in-memory MCP child to
                # reload. A CLI in embedded mode loads the new config itself on each turn.
                rc, out, err, dur = self.spawn(
                    [NODE, OPENCLAW_MJS, "mcp", "reload"],
                    self.workspace_dir(), timeout_s=30)
                rec["reload"] = {"rc": rc, "seconds": round(dur, 1),
                                 "log": ((out or "") + (err or ""))[-300:]}
            # Process-level proof, separate from the file-contract `mounted` field. `probe`
            # starts the exact stdio command from this profile, authenticates with its token,
            # performs MCP initialize + tools/list, and exits. It does not need a model call.
            from ..memory.probe_mount import stdio_probe
            with open(oc.explicit_config_path(self.profile), encoding="utf-8-sig") as f:
                servers = json.load(f)
            srv = ((servers.get("mcp") or {}).get("servers") or {}).get(oc.SERVER_NAME) or {}
            live = stdio_probe(srv, timeout_s=45)
            rec["live_probe"] = live
            self.native_memory_off_evidence["c3_mount_activation"] = rec
            mount = verify_mount("openclaw", self.mcp_config)
            mount["launcher_launchable"] = bool(live.get("launchable"))
            mount["live_ok"] = bool(live.get("launched") and live.get("initialized")
                                    and live.get("had_memory_get"))
            mount["live_probe"] = live
            self.native_memory_off_evidence["c3_mount"] = mount
        except Exception as e:  # noqa: BLE001
            raise RuntimeError("C=3 OpenClaw MCP mount could not be activated: %s: %s"
                               % (type(e).__name__, e))
        rec["seconds"] = round(time.time() - t0, 1)
        self.native_memory_off_evidence["c3_mount_activation"] = rec
        return rec

    #: cheap command that makes OpenClaw create/validate the workspace without a model call
    def _prime_workspace(self, cwd):
        """Force OpenClaw's workspace init, then blank the scaffolding it seeds.

        `openclaw agents list` touches the workspace machinery (ensureAgentWorkspace)
        without paying for a model turn. If it fails we simply continue: the blanking in
        send()/start() still applies, only a turn later.
        """
        try:
            self.spawn([NODE, OPENCLAW_MJS, "agents", "list", "--json"], cwd)
        except Exception:
            pass
        self.clean_seeded_context(cwd)

    def send(self, text, cwd):
        # OpenClaw re-seeds BOOTSTRAP.md/SOUL.md/... into the workspace on a new session;
        # clear them again so a mid-run turn never sees harness scaffolding either.
        self.clean_seeded_context(cwd)
        argv = self._base_argv() + ["-m", text]
        if self._session_id:
            argv += ["--session-id", self._session_id]
        rc, msg, error, usage, meta, err, dur = self.spawn_retry(argv, cwd, self._extract)
        if (meta or {}).get("session_id"):
            self._session_id = meta["session_id"]
        return self.result("send", rc, msg, error, usage, meta, err, dur,
                           session_id=self._session_id)

    # ---------- internals ----------
    def child_env(self):
        """Pin every OpenClaw child to the state directory this adapter seeded.

        `--profile` alone is not sufficient in this installation. After the adapter wrote
        `<workspace>/_tac_tmp/openclaw_state/openclaw-<profile>/openclaw.json`, an
        `agent --local` child still resolved its state under the user's home and called
        the configured `test/hsyq-...` model `model_not_found`. An explicit
        OPENCLAW_STATE_DIR made both `models list` and a real MCP turn succeed
        (measured 2026-11-27). The Gateway's own stdin/stdout file must stay open, but
        its environment comes from the same exact directory.
        """
        from ..memory import openclaw_config as oc
        try:
            # Keep the explicit child face synchronized with config changes made after
            # the adapter was constructed (per-unit mount activation in particular).
            oc.sync_explicit(self.profile)
        except FileNotFoundError:
            pass
        env = super().child_env()
        # `effective_state_dir` already resolves the batch profile in Gateway mode. One
        # state directory means the CLI sees the Gateway lock and model cache instead of
        # trying to bootstrap a second, cold runtime for each unit.
        env["OPENCLAW_STATE_DIR"] = self.effective_state_dir()
        return env

    def extra_env(self):
        """Route every warm CLI turn to the bound Gateway even though run_case creates
        adapters after `prepare()` and does not forward their private gateway fields."""
        env = {}
        bound = getattr(type(self), "_BOUND_GATEWAY", None)
        if bound and len(bound) >= 3 and self._use_gateway():
            env["OPENCLAW_GATEWAY_PORT"] = str(bound[0])
            if bound[1]:
                env["OPENCLAW_GATEWAY_TOKEN"] = str(bound[1])
        return env

    # ---------- transport ----------
    # Measured 2026-11-18 on this machine, one turn each:
    #   --local (embedded) : ~36 s  (9.6 s CLI boot + ~20 s agent prep + model)
    #   via running Gateway:  1-9 s (CLI still boots, but the agent runtime is warm)
    # The embedded cost is paid PER TURN, so multi-turn runs are dominated by it.
    # USE_GATEWAY switches to the fast path. The env var is only the STARTING value:
    # bind_gateway() also flips this class attribute, because the class body is evaluated
    # once at import time and the batch sets EXP_OPENCLAW_GATEWAY while starting the
    # Gateway -- i.e. AFTER run_case may already have imported this module. That ordering
    # bug was silent and expensive: the batch logged "gateway ready", the traces carried
    # `transport: None`, and every turn still paid the embedded ~93 s boot instead of the
    # warm ~30 s (measured 2026-11-20).
    USE_GATEWAY = os.environ.get("EXP_OPENCLAW_GATEWAY", "") not in ("", "0", "false")

    def gateway_port(self):
        # deterministic per profile so a batch can find/stop the right Gateway
        import zlib
        base = 18800
        return base + (zlib.crc32(self.profile.encode("utf-8")) % 500)

    def start_gateway(self, wait_s=300):
        """Start a detached Gateway for this profile; return (port, pid).

        wait_s was 90 s and that was too tight: a cold profile's boot is dominated by
        Node module loading plus the sqlite schema init, and it is SLOW on a loaded
        machine. Measured 2026-11-20 on a fresh profile: config-guard at 36.9 s,
        config-ready at 71.1 s, gateway-lock still running at 82.6 s -- so the 90 s
        deadline expired while the Gateway was healthy and only just starting, and the
        batch died with "did not start on port N" even though nothing was wrong. The
        wait is a liveness ceiling, not a speed budget, so it is set well above the
        observed cold start. It costs nothing when the Gateway comes up fast.
        """
        import subprocess as sp
        import time as _t
        cfg = json.load(open(os.path.join(self.state_dir(), "openclaw.json"),
                             encoding="utf-8-sig")) if os.path.exists(
            os.path.join(self.state_dir(), "openclaw.json")) else {}
        cfg.setdefault("gateway", {})["mode"] = "local"
        port = self.gateway_port()
        cfg["gateway"]["port"] = port
        # The gateway requires credentials before it accepts a websocket client
        # ("gateway agent requires credentials before opening a websocket", measured).
        # A per-batch random token is written into THIS profile's config; each run
        # adapter's profile copies it (see fresh_profile) so they can connect.
        token = getattr(self, "_gateway_token", None)
        if not token:
            import secrets
            token = secrets.token_hex(16)
            self._gateway_token = token
        cfg["gateway"]["auth"] = {"token": token}
        with open(os.path.join(self.state_dir(), "openclaw.json"), "w", encoding="utf-8") as f:
            json.dump(cfg, f, ensure_ascii=False, indent=2)
        log = os.path.join(self.state_dir(), "gateway.log")
        with open(log, "w", encoding="utf-8") as fh:
            # The Gateway must resolve the same config as the CLI clients. The profile
            # name alone can fall back to the home state root on this installation and
            # then fail the first model turn with model_not_found.
            from ..memory import openclaw_config as _oc
            _oc.sync_explicit(self.profile)
            env = dict(os.environ)
            env["OPENCLAW_STATE_DIR"] = _oc.explicit_state_dir(self.profile)
            # Bootstrap a fresh Gateway from OpenClaw's own catalog cache when cache-refresh
            # is disabled. This is idempotent and never performs provider discovery.
            pret = sp.run([NODE, OPENCLAW_MJS, "models", "list", "--json"],
                          cwd=_oc.explicit_workspace_dir(self.profile), env=env,
                          capture_output=True, text=True, encoding="utf-8",
                          errors="replace", timeout=90)
            self.native_memory_off_evidence["model_catalog_prewarm"] = {
                "rc": pret.returncode,
                "has_model": "test/hsyq" in (pret.stdout or ""),
                "stderr_tail": (pret.stderr or "")[-300:]}
            p = sp.Popen([NODE, OPENCLAW_MJS, "gateway", "run", "--port", str(port)],
                         stdout=fh, stderr=fh, env=env,
                         creationflags=getattr(sp, "CREATE_NO_WINDOW", 0))
        deadline = _t.time() + wait_s
        while _t.time() < deadline:
            _t.sleep(1.0)
            if self._port_open(port):
                self._gateway_pid = p.pid
                self._gateway_port = port
                self.native_memory_off_evidence["transport"] = "gateway:%d" % port
                return port, p.pid
        try:
            p.kill()
        except Exception:
            pass
        raise RuntimeError("openclaw gateway did not start on port %d" % port)

    @staticmethod
    def _port_open(port):
        import socket
        s = socket.socket()
        s.settimeout(0.5)
        try:
            return s.connect_ex(("127.0.0.1", port)) == 0
        finally:
            s.close()

    def stop_gateway(self):
        pid = getattr(self, "_gateway_pid", None)
        if not pid:
            return
        try:
            import subprocess as sp
            sp.run(["taskkill", "/PID", str(pid), "/T", "/F"],
                   capture_output=True, timeout=30)
        except Exception:
            pass
        self._gateway_pid = None

    def _base_argv(self):
        argv = [NODE, OPENCLAW_MJS, "agent",
                "--json", "--no-color", "--timeout", str(self.timeout_s)]
        # The same state dir is also passed explicitly by child_env(). The CLI does not
        # simply infer it from `--profile` on this installation.
        bound = getattr(type(self), "_BOUND_GATEWAY", None)
        profile_for_cli = bound[2] if bound and len(bound) >= 3 else self.profile
        if profile_for_cli:
            argv += ["--profile", str(profile_for_cli)]
        # _use_gateway(), NOT the frozen class attribute: otherwise `--local` is injected
        # on every turn even though a batch Gateway is bound and warm (see _use_gateway).
        if not self._use_gateway():
            argv.insert(argv.index("--json"), "--local")
        if self.model:
            argv += ["--model", self.model]
        if getattr(type(self), "_FORCED_MIX_PROFILE", None) and self.workspace and \
                self._use_gateway():
            # The supported per-run workspace on a Gateway turn. This is what makes one
            # fixed agent safe for cases with different attachment directories.
            argv += ["--cwd", str(self.workspace)]
        if self.agent_id:
            argv += ["--agent", self.agent_id]
        return argv

    @staticmethod
    def _extract(stdout, stderr, rc):
        """OpenClaw prints ONE pretty-printed JSON object on stdout with --json.

        Two shapes, depending on transport:
          --local (embedded): {"payloads":[...], "meta":{...}}
          via Gateway        : {"runId","status":"ok","result":{"payloads":[...],
                                "meta":{...}}}
        Measured 2026-11-18: the embedded form costs ~36 s per turn because the whole
        CLI + agent runtime boots (~9.6 s) and re-prepares skills/tools per turn
        (~20 s), while the same turn through a running Gateway takes 1-9 s. Both
        shapes are therefore accepted here.
        """
        obj = None
        raw = (stdout or "").strip()
        if raw.startswith("{"):
            try:
                obj = json.loads(raw)
            except Exception:
                obj = None
        if obj is None:
            for line in reversed(raw.splitlines()):
                line = line.strip()
                if line.startswith("{"):
                    try:
                        obj = json.loads(line)
                        break
                    except Exception:
                        continue
        text, error = "", None
        usage, meta = {}, {}
        if isinstance(obj, dict):
            # unwrap the Gateway envelope
            body = obj
            if isinstance(obj.get("result"), dict):
                body = obj["result"]
            if obj.get("ok") is False or (obj.get("status") and obj.get("status") != "ok"):
                err = obj.get("error") or {}
                if isinstance(err, dict):
                    error = "%s: %s" % (err.get("type"), err.get("message"))
                elif err:
                    error = str(err)
            for p in (body.get("payloads") or []):
                if isinstance(p, dict) and (p.get("text") or "").strip():
                    text = (text + "\n" + p["text"]).strip() if text else p["text"]
            if not text:
                for key in ("text", "reply", "message", "finalAssistantVisibleText"):
                    v = body.get(key)
                    if isinstance(v, str) and v.strip():
                        text = v
                        break
            m = body.get("meta") or {}
            if not text and isinstance(m.get("finalAssistantVisibleText"), str):
                text = m["finalAssistantVisibleText"]
            am = m.get("agentMeta") or {}
            usage = am.get("usage") or {}
            tr = (am.get("terminalReceipt") or {}).get("effective") or {}
            meta = {
                "session_id": am.get("sessionId"),
                "provider": am.get("provider"),
                # the model OpenClaw ACTUALLY routed to (may differ after rerouting)
                "effective_model": tr.get("responseModel") or am.get("model"),
                "requested_model": am.get("model"),
                "aborted": m.get("aborted"),
                "transport": "gateway" if body is not obj else "embedded",
            }
            # OpenClaw can silently re-route to a DIFFERENT model. Record it loudly:
            # a batch where some runs used another model is not one condition.
            rc_info = ((m.get("terminalReply") or {}).get("modelRouteChange"))
            if rc_info:
                meta["model_route_change"] = rc_info
        if not text and rc not in (0, "TIMEOUT", None):
            for line in (stderr or "").splitlines():
                if "status=401" in line or "[provider-error]" in line:
                    error = line.strip()[:400]
                    break
            if not error:
                error = (stderr or "").strip()[-400:] or ("exit %s" % rc)
        return text.strip(), error, usage, meta
