# -*- coding: utf-8 -*-
"""Audit BOTH directions of the memory channel for every harness, in one report.

For each agent:
  mode=on  (C=②) the seeded marker MUST come back   -> the native-memory row is real
  mode=off (C=①) the marker MUST NOT come back      -> the prompt row really is isolated

Why both: an "on" channel that never opens turns C=② into a duplicate of C=②-NoMem, and
an "off" channel that never closes turns C=① into a hidden duplicate of C=②. Either one
silently invalidates the comparison, and neither is visible from the traces alone.

Usage:
    python -m experiments.runner.adapters.probe_all
    python -m experiments.runner.adapters.probe_all --agents codex opencode
"""
import argparse
import json
import os
import sys

from .native_memory import probe_native_memory, write_probe_files
from .probe_native import build

HERE = os.path.dirname(os.path.abspath(__file__))
LOG = os.path.join(os.path.dirname(HERE), "probes", "native_probe_log.jsonl")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--agents", nargs="*",
                    default=["codex", "opencode", "claude", "openclaw"])
    ap.add_argument("--out", default=LOG)
    a = ap.parse_args()

    rows, bad = [], []
    for agent in a.agents:
        for mode, want in (("on", "passed"), ("off", "failed")):
            try:
                ad = build(agent, native_on=(mode == "on"))
                res = probe_native_memory(ad)
            except Exception as e:  # noqa: BLE001
                res = {"status": "error", "error": "%s: %s" % (type(e).__name__, e),
                       "reply": "", "marker": None}
            res.update({"agent": agent, "mode": mode, "expected": want})
            ok = res.get("status") == want
            res["ok"] = ok
            rows.append(res)
            if not ok:
                bad.append(res)
            write_probe_files(a.out, res)
            print("%-9s %-3s expected=%-6s got=%-6s %s  reply=%r"
                  % (agent, mode, want, res.get("status"),
                     "OK " if ok else "MISMATCH", (res.get("reply") or "")[:40]))

    print("\n" + "=" * 70)
    if bad:
        print("PROBES FAILED: %d of %d" % (len(bad), len(rows)))
        for r in bad:
            print("  %s/%s: expected %s, got %s  reply=%r  error=%s"
                  % (r["agent"], r["mode"], r["expected"], r.get("status"),
                     (r.get("reply") or "")[:120], r.get("error")))
        return 1
    print("ALL PROBES OK: %d checks (%d agents x 2 directions)"
          % (len(rows), len(a.agents)))
    print("log -> %s" % a.out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
