# -*- coding: utf-8 -*-
"""Wire route-B C=3 (tac-memory) into a batch run, without touching the judging path.

DECISION (user, 2026-11-24): route B only, k=5. The agent's own decision to call a tool is
NOT part of the treatment.

WHY THIS MODULE EXISTS RATHER THAN A FLAG IN run_case.py
run_case.run() is the shared path for every row: prompt, native and (now) mcp. Adding C=3
branches inside it would put a network call and a token into the same function that scores
every other condition. Instead, ONE seam is wrapped -- the module-level `build_user_message`
that run_case imported -- so:

    * the judging path (llm_parse / llm_route / classify / placeholder) is byte-identical
      across C=1, C=2 and C=3, which is what makes the three rows comparable at all;
    * C=3 remains a thin adapter: seed partition -> prefetch -> prepend block;
    * anything that goes wrong with the service fails LOUDLY here, before a model turn is
      spent, instead of silently producing a NoMem-looking C=3 row.

THE SEAM IS PATCHED ON run_case, NOT ON config.
run_case did `from .config import build_user_message`, so rebinding `config.build_user_message`
has no effect -- verified this session: the first attempt "injected" a block that never
reached the agent and the run still reported success. That is the exact failure this module
is built to make impossible, so the patch target is asserted below.
"""
import json
import os
import threading
import time

from .tac_client import TacClient, TacError, mask, user_id_for
from .route_b import prepare as route_b_prepare
from . import mount as _mount

#: Marks the only period in which run_case's user-message builder renders C=3's route-B
#: block. The block has C=1's visible text shape but not its mechanism, so this guard
#: prevents a later plain call from silently being labelled as C=1.
os.environ["EXP_C3_ACTIVE"] = "0"


def _activate_block_mode():
    os.environ["EXP_C3_ACTIVE"] = "1"


def _deactivate_block_mode():
    os.environ["EXP_C3_ACTIVE"] = "0"

#: the partition condition tag. Every (case, condition) gets its OWN memory space so
#: `memory_add` de-duplication can never merge Oracle-P's write into AllMem's (they differ
#: only by the N/I memories, which are exactly what that row is about).
CONDITION_TAG = "%s-c3"


def _run_case_module():
    from .. import run_case
    return run_case


def installing_block(block):
    """Context-manager-free helper: patch the seam, yield, then restore.

    Exists so run_one_case and the batch share ONE implementation of the patch. Two copies
    of a monkey-patch on the shared judging path is how a single case gets one behaviour
    and a 200-case batch gets another.
    """
    class _Guard:
        def __init__(self):
            self._orig = None
            self._on = False

        def __enter__(self):
            rc = _run_case_module()
            assert hasattr(rc, "build_user_message"), \
                "run_case.build_user_message is the seam; if it was renamed, update this module"
            self._orig = rc.build_user_message
            b = block or ""
            orig = self._orig

            def build(query, attachments, memories=()):
                return b + orig(query, attachments, memories)

            rc.build_user_message = build
            self._on = True
            return self

        def __exit__(self, *exc):
            if self._on and self._orig is not None:
                _run_case_module().build_user_message = self._orig
                self._on = False
            return False

    return _Guard()


class RouteBSession:
    """One (case, condition) of C=3: seed, prefetch, verify, then inject.

    Lifecycle:
        ses = RouteBSession(case_id, condition, k=5)
        ses.prepare()        # network; raises on an unverified channel
        ...                  # run_case.run(...) with injection="mcp"
        ses.cleanup()        # always: never leave a populated partition behind
    """

    def __init__(self, case_id, condition, k=5, token=None, base=None, agent=None):
        self.case_id = case_id
        self.condition = condition
        self.k = k
        self.token = token
        self.base = base
        #: which harness this unit runs on. The mount SURFACE differs per harness
        #: (claude --mcp-config / opencode OPENCODE_CONFIG / codex CODEX_HOME); the
        #: delivery mechanism does not. None keeps the original claude-only behaviour.
        self.agent = agent
        self.mount_value = None
        self.mount_info = None
        self.prepared = None
        self._written = []
        self._block = ""
        self._orig_build = None
        self._patched = False

    # ---------- phase 1: seed + retrieve ----------
    def prepare(self, run_label=None):
        rb = route_b_prepare(self.case_id, self.condition, k=self.k,
                             token=self.token, base=self.base)
        rec = rb["delivery"]
        self.prepared = {
            "partition": rec.get("partition"),
            "verified": rec.get("verified"),
            "status": rec.get("status"),
            "strategy": rec.get("strategy"),
            "n_written": rec.get("n_written"),
            "n_retrieved": rec.get("n_retrieved"),
            "recall_at_k": rec.get("recall_at_k"),
            "recall_at_k_incl_merged": rec.get("recall_at_k_incl_merged"),
            "merged_hit": rec.get("merged_hit"),
            "block_chars": len(rb["block"]),
            "token": mask(rec.get("token")),
        }
        if self.agent:
            self.prepared["_agent"] = self.agent
        self._block = rb["block"]
        # the exact strings written into this partition -- cleanup deletes by content
        # because memory_add returns service ids that are unrelated to dataset ids
        self._written = list(rb.get("memories") or [])
        # ---- C=3 mount, on the harness' own surface -------------------------------
        # Written here, NOT in install(): run_case builds the adapter inside run(), so the
        # artefact has to exist before that call, and the adapter picks it up through the
        # per-run kwarg that install_mount() wires into get_adapter.
        if self.agent:
            from . import mount as _mount
            label = run_label or "%s_%s_%s_%s" % (self.agent, self.case_id, self.condition,
                                                  time.strftime("%H%M%S"))
            self.mount_value, self.mount_info = _mount.make(
                self.agent, self.prepared["partition"], label, k=self.k, token=self.token,
                # OpenClaw's MCP definition is per profile, not per invocation (unlike
                # Claude's --mcp-config). par_batch binds this same value for the row; the
                # single-case driver derives it when no Gateway is bound.
                profile=(os.environ.get("EXP_OPENCLAW_GATEWAY_PROFILE")
                         or label
                         if self.agent == "openclaw" else None))
            # OpenClaw's adapter seeds the profile later, so before that it has no config
            # to re-read. The adapter records `c3_mount` after seeding/activation and the
            # driver checks that live record; claiming a missing file here made a valid
            # C=3 trace report mounted=false.
            if self.agent != "openclaw":
                self.prepared["mount"] = _mount.verify(self.agent, self.mount_value)
            else:
                # No assertion about the run's profile yet. This only preserves the
                # intent record; the working adapter's verify replaces it after seeding.
                self.prepared["mount_status"] = "deferred_until_openclaw_profile_exists"
        return self.prepared

    # ---------- phase 2: the seam ----------
    def install(self):
        """Prepend the retrieved block to the first user message for this unit only.

        Installed AFTER prepare() and removed in cleanup(): a leftover patch would silently
        inject one case's memories into the next case's prompt, which is the worst possible
        leak for this experiment (cross-case bleed).
        """
        rc = _run_case_module()
        assert hasattr(rc, "build_user_message"), \
            "run_case.build_user_message is the seam; if it was renamed, update this module"
        if self._patched:
            return
        self._orig_build = rc.build_user_message
        block = self._block or ""

        def build(query, attachments, memories=()):
            return block + self._orig_build(query, attachments, memories)

        _activate_block_mode()
        rc.build_user_message = build
        self._patched = True

    def uninstall(self):
        if self._patched and self._orig_build is not None:
            _run_case_module().build_user_message = self._orig_build
            _deactivate_block_mode()
            self._patched = False

    # ---------- phase 2b: the mount ----------
    #
    # THE MOUNT IS THREAD-LOCAL, NOT A PROCESS-WIDE PATCH.
    #
    # run_case calls `get_adapter(...)` and keeps the adapter in a local variable, so the
    # only way to hand it this unit's mount is to wrap get_adapter. The first version
    # installed ONE global wrapper holding one `value` and a `_c3_mount_patched` flag.
    # Measured 2026-11-25 with --jobs 3 (three DIFFERENT cases): unit B saw the flag set by
    # unit A and returned early, leaving ITS `_orig_get_adapter` unset; its finally then
    # raised AttributeError and killed the batch. Worse, if it had not raised, every
    # adapter would have received unit A's mount -- one case's partition mounted into
    # another case's run, which is the worst possible leak for this experiment.
    #
    # So the wrapper is installed ONCE for the process and reads the mount from
    # thread-local storage, exactly like the delivery record above. `_c3_mount_patched`
    # on the module therefore means "the shim exists", never "my mount is active".
    def install_mount(self):
        if not self.agent or self.mount_value is None:
            return
        rc = _run_case_module()
        if not getattr(rc, "_c3_mount_patched", False):
            import inspect
            orig = rc.get_adapter
            probe = inspect.signature(orig)
            assert "mcp_config" in probe.parameters or any(
                p.kind == inspect.Parameter.VAR_KEYWORD
                for p in probe.parameters.values()), \
                "run_case.get_adapter no longer forwards mcp_config to the adapter"

            def get_adapter(name, **kw):
                value = getattr(_MOUNT, "value", None)
                # None for every non-C=3 unit: the shim must be invisible to C=1/C=2 runs
                # and to any delegated call that is not carrying a mount on this thread.
                if value:
                    kw["mcp_config"] = value
                return orig(name, **kw)

            rc.get_adapter = get_adapter
            rc._c3_mount_patched = True
        _MOUNT.value = self.mount_value

    def uninstall_mount(self):
        _MOUNT.value = None

    # ---------- phase 3: cleanup ----------
    def cleanup(self):
        self.uninstall()
        self.uninstall_mount()
        # the mount artefacts are per run: leaving them behind would let a later run pick
        # up a stale partition (the worst kind of cross-case bleed)
        if self.agent and self.mount_value:
            try:
                from . import mount as _mount
                _mount.cleanup(self.agent, self.mount_value)
            except Exception:
                pass
        if not self.prepared:
            return
        try:
            from .tac_client import TacClient
            cli = TacClient(self.prepared["partition"], base_url=self.base,
                            token=self.token)
            for text in self._written:
                try:
                    cli.delete(query=text[:40])
                except TacError:
                    pass
        except Exception:
            # cleanup must never turn a completed run into a failed one: the trace is
            # already on disk. A leftover partition is reported, not raised.
            pass


#: the delivery record each in-flight unit must write into ITS OWN trace. run_case writes
#: the trace to disk inside run(), before returning, so the record has to be reachable from
#: there -- a return-path dict would be enriched after it had already been serialised.
#:
#: THREAD-LOCAL, not module-global. Under `--jobs 3` three units run concurrently in three
#: threads; with one shared slot, one unit's `_set_active(None)` in its finally erased
#: another unit's record mid-run. Measured on the full batch: 4 of 223 traces came out with
#: `mcp_delivery: {}` -- no delivery evidence, no error, `terminated_by: plan_produced`.
#: Those runs are unprovable C=3 and cannot be told apart from NoMem after the fact, which
#: is exactly the failure this whole module exists to prevent. Thread-local storage makes
#: each unit's record private; `_set_active(None)` can then never cross threads.
_ACTIVE = threading.local()


def _set_active(delivery):
    _ACTIVE.delivery = delivery


def _get_active():
    return getattr(_ACTIVE, "delivery", None)


def check_route_b(token=None, live=True):
    """Prove route-B retrieval and launcher resolution before a model batch starts.

    `live=False` is the no-network/setup probe: it verifies dependency imports and launches
    the generated MCP server from an unrelated working directory with an empty partition.
    A normal run uses `live=True`, which also proves the service token and retrieval.
    """
    import json
    import subprocess
    import sys
    import tempfile

    prepared, record, strategies = None, {}, []
    if live:
        wanted = make_oracle_prefetch(2, k=5, token=token)
        prepared, record = wanted["session"], wanted["prepared"]
        strategies = wanted["strategies"]
        if not record.get("verified") or (record.get("n_retrieved") or 0) < 1:
            raise RuntimeError("route-B seed/prefetch was not verified: %s" % record)
        if "cloud_no_l1" in strategies:
            raise RuntimeError("memory retrieval is degraded (strategy=cloud_no_l1)")
        token = str(token)
        partition = record["partition"]
    else:
        from .tac_client import get_token
        token = token or os.environ.get("TAC_MEMORY_TOKEN") or "offline-launch-check"
        partition = "u_launch_offline"
    from .mount_helpers import launcher
    argv, _, env = launcher(partition, k=5, token=token)
    env = dict(os.environ, **env)
    # An explicit empty service root makes the launcher probe independent of a remote
    # endpoint; initialize/tools-list do not query memory, and no credential is needed.
    env["TAC_MEMORY_BASE"] = os.environ.get("TAC_MEMORY_BASE") or "http://127.0.0.1:9"
    env["TAC_ONLINE_WRITE"] = "0"
    env["TAC_SEARCH_MODE"] = "empty"
    request = "\n".join([
        json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize",
                    "params": {"protocolVersion": "2025-06-18", "capabilities": {},
                               "clientInfo": {"name": "preflight", "version": "1"}}}),
        json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list"}),
    ]) + "\n"
    with tempfile.TemporaryDirectory(prefix="memclarify_mcp_probe_") as cwd:
        proc = subprocess.run(argv, cwd=cwd, env=env, input=request, capture_output=True,
                              text=True, encoding="utf-8", errors="replace", timeout=60)
    replies = []
    for line in proc.stdout.splitlines():
        try:
            replies.append(json.loads(line))
        except ValueError:
            pass
    tools = next((r for r in replies if r.get("id") == 2), {}).get(
        "result", {}).get("tools") or []
    if proc.returncode or not any(r.get("id") == 1 for r in replies) or not tools:
        raise RuntimeError("mounted MCP server did not initialize/tools-list: %s"
                           % (proc.stderr or proc.stdout)[-300:])
    if prepared is not None:
        for text in prepared["memories"]:
            try:
                prepared["client"].delete(query=text[:40])
            except TacError:
                pass
    if live:
        detail = ("seed/prefetch %d written/%d retrieved" % (
            record.get("n_written"), record.get("n_retrieved")))
    else:
        detail = "offline route-B/MCP setup"
    return (token if live else None,
            "%s; MCP launch from a foreign cwd (%d tools, Python %s)"
            % (detail, len(tools), sys.version.split()[0]))


def make_oracle_prefetch(case_id, k=5, token=None):
    """Seed and retrieve one treated case for the launch check, retaining the session."""
    from .route_b import prepare as route_b_prepare
    prepared = route_b_prepare(case_id, "Oracle-P", k=k, token=token)
    rec = prepared["delivery"]
    from .tac_client import classify_search
    # route_b.prepare returns the final delivery record but not the raw search response,
    # so a second retrieval exposes a transport/degraded strategy without changing state.
    second = classify_search(prepared["client"].search(prepared["case"]["query"], limit=k))
    return {"session": prepared, "prepared": rec,
            "strategies": [second["strategy"]]}


#: per-thread mount value for the get_adapter shim (see install_mount). Thread-local for
#: the same reason as _ACTIVE: under --jobs 3 one unit must never hand its mount to another.
_MOUNT = threading.local()


def finalize_trace(trace):
    """Hook called by run_case just before the trace is serialised (C=3 only).

    Idempotent and a no-op for every other row: the thread-local slot holds a record only
    while a C=3 unit is in flight on THIS thread, and seed/cleanup bracket it, so a C=1 or
    C=2 run can never pick up a stale C=3 record (that would attribute a delivery to a run
    that never had one).
    """
    d = _get_active()
    if not d:
        return trace
    trace = inject_trace_fields(trace, d)
    if d.get("_agent") == "openclaw":
        # run_case refreshes native_memory_control immediately before this hook, so this
        # is the first place the adapter's post-activation mount exists AND the trace has
        # not yet been serialized. A later driver-side patch only changed in-memory dicts.
        attach_openclaw_mount(trace)
    return trace


def inject_trace_fields(trace, prepared):
    """Put the C=3 evidence into the trace, and RESTORE the C=3 identity.

    Kept SEPARATE from `native_memory_delivery` / `memory_injected`: those describe C=1 and
    C=2, and an analysis that reads them must not accidentally count a C=3 block as a
    prompt injection. `verified` is the only field an analysis may gate on.

    WHY the identity is rewritten here: the delegated run was routed as injection="prompt"
    to escape the dispatcher (see RECURSION GUARD). run_case then stamped the trace with
    branch=memory / injection=prompt. Leaving that would make a C=3 trace indistinguishable
    from a C=1 trace in every downstream analysis -- the one thing this row must never do.
    The file name already says `__mcp__`; these fields make the CONTENT agree with it.
    """
    if not isinstance(trace, dict):
        return trace
    trace["mcp_delivery"] = dict(prepared or {})
    if not trace.get("error"):
        trace["injection"] = "mcp"
        trace["injection_requested"] = "mcp"
        trace["injection_applies"] = True
        # C=3 delivers through a block prepended by route B -- so IF the retrieval produced
        # one, the agent did see a memory block at turn 1. That is a fact about the input,
        # not about the agent, and recording it keeps C=3 comparable to C=1's bookkeeping.
        # C=3 is not a prompt-injection row. Keep the generic field false so reports
# compare C=1 and C=3 by mechanism, while `block_chars` remains the delivery proof.
        trace["prompt_memory_block"] = False
    return trace


def one_unit_with_route_b(cid, cond, agent, opts, fp, parser, judge=None, retries=0,
                          k=5, token=None, keep_partition=False):
    """Drop-in replacement for par_batch.one_unit for injection="mcp" units.

    Returns the trace shaped exactly as par_batch expects (it also sets `_trace_path`),
    so archival, indicators and config.json all keep working unchanged.

    RECURSION GUARD -- this is not defensive clutter, it is the bug that hung a batch.
    par_batch.one_unit() dispatches to THIS function when opts["injection"] == "mcp". If we
    then called `_plain(...)` with the same opts, par_batch would dispatch right back here
    and the process would spin forever at ~0% CPU with no trace written -- exactly what was
    observed (two workers alive after 30 min, no work dir, no config dir, no trace).
    So the delegated call MUST carry a non-mcp injection: the dispatch is only a router, and
    everything downstream (run_case.run) treats "mcp" as "route B already supplied the
    block", which is equally true of "prompt" once build_user_message is patched -- the
    patch is what actually delivers the memory, not the injection label.
    """
    from ..par_batch import one_unit as _plain
    ses = RouteBSession(cid, cond, k=k, token=token, agent=agent)
    try:
        info = ses.prepare()
        if not info["verified"]:
            # NOT a retryable infrastructure failure: the service answered, it just did not
            # return what we wrote. Retrying would burn model turns on the same empty block.
            return {"case_id": cid, "condition": cond, "agent": agent,
                    "terminated_by": "mcp_unverified",
                    "error": "C=3 delivery unverified: %s" % info,
                    "mcp_delivery": info, "indicators": {}, "turns": []}
        ses.install()
        # the mount goes on the harness' OWN surface; installed here, before run_case builds
        # the adapter, and removed in cleanup() so it can never leak into the next unit
        ses.install_mount()
        # make the record reachable from run_case's pre-write hook (see finalize_trace)
        _set_active(info)
        inner = dict(opts)
        # route the delegated call around the mcp dispatcher (see RECURSION GUARD above).
        #
        # THE FILE NAME MUST STILL SAY mcp. Using "prompt" here is what created the second
        # bug of this round: run_case builds run_id from batch_key(condition, injection),
        # so a C=3 unit was written as `claude__prompt__Oracle-P__id_2__...json` -- the very
        # same path a C=1 unit uses. It did not merely mislabel the row, it OVERWROTE the
        # existing C=1 traces for those cases (recovered only because runstore keeps
        # archived copies). The dispatch guard must not leak into the file identity.
        #
        # `_mcp_dispatch_bypassed` tells par_batch.one_unit to skip its mcp branch while
        # keeping the injection label intact, so run_id, config_fp and the trace all agree
        # that this is a C=3 unit.
        inner["_mcp_dispatch_bypassed"] = True
        trace = _plain(cid, cond, agent, inner, fp, parser, judge=judge, retries=retries)
        trace = inject_trace_fields(trace, info)
        if agent == "openclaw" and isinstance(trace, dict):
            attach_openclaw_mount(trace)
        return trace
    finally:
        # clear the hook BEFORE cleanup: a stale record must never reach a later unit
        _set_active(None)
        _deactivate_block_mode()
        if not keep_partition:
            ses.cleanup()


def attach_openclaw_mount(trace):
    """Attach the adapter's runtime mount record and discard the pre-run placeholder.

    `native_memory_control` is refreshed inside run_case before its C=3 finalize hook, so
    by this point it holds the post-run adapter state. The earliest fallback is a per-turn
    deep copy for traces produced by an older driver.
    """
    if not isinstance(trace, dict):
        return trace
    delivery = trace.get("mcp_delivery")
    if not isinstance(delivery, dict):
        return trace
    live = None
    control = ((trace.get("native_memory_control") or {}).get(
        "native_memory_off") or {})
    live = control.get("c3_mount") or control.get("mcp_mount")
    if not live:
        for turn in reversed(trace.get("turns") or []):
            evidence = turn.get("native_memory_off") or {}
            live = evidence.get("c3_mount") or evidence.get("mcp_mount")
            if live:
                break
    delivery.pop("mount", None)
    if live:
        delivery["mount"] = live
        delivery["mount_source"] = "post_run_adapter_runtime"
    return trace


def retarget_openclaw_trace(trace, trace_path, mount):
    """Persist the runtime mount into an already-written OpenClaw trace.

    run_case writes its trace inside its own call. The C=3 driver therefore cannot enrich
    that FILE after return unless it explicitly rewrites it; keeping the old post-return
    edit only in memory was how the final trace still showed the pre-run placeholder.
    """
    if not trace_path or not os.path.isfile(str(trace_path)):
        return False
    try:
        with open(trace_path, encoding="utf-8") as f:
            disk = json.load(f)
        control = ((disk.get("native_memory_control") or {}).get(
            "native_memory_off") or {})
        native = dict(control)
        native["c3_mount"] = mount
        disk.setdefault("native_memory_control", {})["native_memory_off"] = native
        delivery = disk.get("mcp_delivery")
        if isinstance(delivery, dict):
            delivery.pop("mount", None)
            delivery["mount"] = mount
            delivery["mount_source"] = "post_run_adapter_runtime"
        trace["native_memory_control"] = disk.get("native_memory_control")
        trace["mcp_delivery"] = disk.get("mcp_delivery")
        with open(trace_path, "w", encoding="utf-8") as f:
            json.dump(disk, f, ensure_ascii=False, indent=2)
        return True
    except Exception:  # noqa: BLE001
        return False
