# -*- coding: utf-8 -*-
"""Standalone probe: does the native-memory channel of a harness actually reach the model?

Usage:
    python -m experiments.runner.adapters.probe_native --agent codex
    python -m experiments.runner.adapters.probe_native --agent codex --mode off

--mode on  (default for C=2): seed a marker into the harness' own store, ask a FRESH
           session, expect the marker back  => the C=2 row is a real channel.
--mode off (C=1 sanity): the SAME marker is offered in the same place, but the adapter
           runs with native memory disabled, so the answer MUST be "不知道"  => the C=1
           row really does not read its own store.

Both directions matter. A channel that never opens makes C=2 a duplicate of C=2-NoMem;
a channel that never closes makes C=1 a hidden duplicate of C=2.
"""
import argparse
import json
import os
import sys

from .native_memory import probe_native_memory, probe_token, write_probe_files


def build(agent, native_on, **kw):
    """Build an adapter with the native-memory switch EXPLICITLY set.

    Every adapter takes `native_memory_off`; opencode's default used to be a hard-wired
    True, so passing it only to some branches silently probed the wrong direction
    (verified 2026-11-19: `build("opencode", native_on=True)` returned an adapter with
    native_memory_off=True, whose probe wrote a BLANK AGENTS.md and then "failed").
    """
    off = not native_on
    if agent == "codex":
        from .codex_adapter import CodexAdapter
        return CodexAdapter(native_memory_off=off, **kw)
    if agent == "claude":
        from .claude_adapter import ClaudeAdapter
        return ClaudeAdapter(native_memory_off=off, **kw)
    if agent == "openclaw":
        from .openclaw_adapter import OpenclawAdapter
        return OpenclawAdapter(native_memory_off=off, **kw)
    if agent == "opencode":
        from .opencode_adapter import OpencodeAdapter
        return OpencodeAdapter(native_memory_off=off, **kw)
    raise SystemExit("unknown agent %s" % agent)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--agent", required=True)
    ap.add_argument("--mode", default="on", choices=["on", "off"])
    ap.add_argument("--expect", default=None, choices=["pass", "fail"],
                    help="what the probe SHOULD report; exits 1 when it disagrees")
    ap.add_argument("--out", default="", help="append the JSON result to this file")
    a = ap.parse_args()

    native_on = a.mode == "on"
    ad = build(a.agent, native_on)
    marker = probe_token()
    res = probe_native_memory(ad, marker=marker)
    res.update({"agent": a.agent, "mode": a.mode, "native_on": native_on,
                "mechanism": getattr(ad, "native_memory_mechanism", None)})
    print(json.dumps(res, ensure_ascii=False, indent=2))
    if a.out:
        write_probe_files(a.out, res)
    if a.expect:
        want = "passed" if a.expect == "pass" else "failed"
        if res["status"] != want:
            print("\nPROBE MISMATCH: expected %s, got %s" % (want, res["status"]))
            return 1
        print("\nPROBE OK: %s as expected" % res["status"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
