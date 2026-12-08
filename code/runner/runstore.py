# -*- coding: utf-8 -*-
"""Run store: group traces by "one experiment run" instead of a flat pile.

Existing flat files in experiments/runs/ are LEFT UNTOUCHED (user requirement).
New runs live under experiments/runstore/<run_id>/:

    runstore/<run_id>/
        manifest.json        # what this run is: settings, matcher version, case list
        cases/<case_id>.json # one file per case: the 3 conditions side by side
        indicators.json      # aggregated table

A "run" = one sitting: N cases x M memory conditions, all under identical settings.
"""
import json
import os
import time

from .config import EXP_ROOT

# A run bundle is generated evidence, not source code. Keeping it under the same EXP_ROOT
# as traces, summaries, and caches makes redirection and .gitignore effective.
STORE = os.path.join(str(EXP_ROOT), "runstore")


def new_run_id(tag):
    return "%s_%s" % (tag, time.strftime("%Y%m%d-%H%M%S"))


def run_dir(run_id):
    return os.path.join(STORE, run_id)


def save_run(run_id, manifest, per_case, indicators):
    """per_case: {case_id: {condition: trace}} ; indicators: list of dicts."""
    d = run_dir(run_id)
    os.makedirs(os.path.join(d, "cases"), exist_ok=True)
    manifest = dict(manifest)
    manifest["run_id"] = run_id
    manifest["saved_at"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")
    with open(os.path.join(d, "manifest.json"), "w", encoding="utf-8") as f:
        json.dump(manifest, f, ensure_ascii=False, indent=1)
    for cid, by_cond in per_case.items():
        with open(os.path.join(d, "cases", "case_%03d.json" % int(cid)), "w",
                  encoding="utf-8") as f:
            json.dump(by_cond, f, ensure_ascii=False, indent=1)
    with open(os.path.join(d, "indicators.json"), "w", encoding="utf-8") as f:
        json.dump(indicators, f, ensure_ascii=False, indent=1)
    return d


def list_runs():
    if not os.path.isdir(STORE):
        return []
    out = []
    for name in sorted(os.listdir(STORE)):
        mf = os.path.join(STORE, name, "manifest.json")
        if os.path.isfile(mf):
            try:
                with open(mf, encoding="utf-8") as f:
                    out.append(json.load(f))
            except Exception:
                continue
    out.sort(key=lambda m: m.get("saved_at") or "", reverse=True)
    return out


def load_run(run_id):
    d = run_dir(run_id)
    with open(os.path.join(d, "manifest.json"), encoding="utf-8") as f:
        manifest = json.load(f)
    cases = {}
    cdir = os.path.join(d, "cases")
    for fn in sorted(os.listdir(cdir)):
        if fn.endswith(".json"):
            with open(os.path.join(cdir, fn), encoding="utf-8") as f:
                cases[int(fn.split("_")[1].split(".")[0])] = json.load(f)
    ind = []
    ip = os.path.join(d, "indicators.json")
    if os.path.isfile(ip):
        with open(ip, encoding="utf-8") as f:
            ind = json.load(f)
    return {"manifest": manifest, "cases": cases, "indicators": ind}