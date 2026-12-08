# -*- coding: utf-8 -*-
"""C=3 route B: seed the partition, prefetch on the experiment side, PROVE the injection.

WHY THIS EXISTS (the failure it prevents was measured today)
The first end-to-end claude run reported "PASS" -- 5 turns, a plan produced -- while the
agent had received NO memory at all:

    prompt_memory_block: False      (route B: correct, the block is not a prompt block)
    mcp_delivery       : None       (nothing to report -- no tool call ever happened)
    turn 1 mentions    : 王总 False / 陈总 False / 一页纸 False / Word False

So the row was a NoMem run wearing a C=3 label. This is exactly the failure mode
adapters/native_memory.py was written against for C=2, and the same rule applies here:
**an unverified injection is not a C=3 observation**, no matter how good the transcript
looks. `verified` below is computed from the retrieved texts vs what was written, and the
runner refuses to hand back a block it cannot prove.

WHY PREFETCH-THEN-INJECT RATHER THAN LETTING THE AGENT CALL THE TOOL
Measured on this machine (claude 2.1.316, route B): the model is shown an MCP tool LIST but
no schemas, and its own decision to call ToolSearch and then the tool is unreliable -- in
the real case run it did not call at all, while an explicitly instructed turn did. Leaving
that decision to the agent would make the memory channel fire for an unknown fraction of
runs, which is a confounded independent variable, not a treatment. Route B fixes it:
the experiment retrieves once, and the retrieved block is spliced into the first user
message -- identical in form to C=1, differing only in WHERE the memories came from.
"""
import json
import os
import sys
import time

from .tac_client import TacClient, TacError, classify_search, mask, user_id_for
from .tac_mcp_server import delivery_record, injection_block


def seed(cli, mems):
    """Write the case's memories into their own partition; `type` is never sent."""
    return [cli.add(m).get("action") for m in mems]


def prefetch(cli, query, written, k=5):
    """One retrieval + the delivery record + the rendered block.

    Returns (block, record, retrieved). `record["verified"]` is False whenever nothing we
    wrote came back verbatim -- the caller MUST treat that as "no memory", not as "the
    agent had a hard time".
    """
    res = cli.search(query, limit=k)
    cls = classify_search(res)
    rec = delivery_record(cls, written, k)
    from ..config import MEMORY_HEADER, MEMORY_FOOTER
    contents = cls["contents"]
    block = ("%s\n%s\n%s\n\n" % (
        MEMORY_HEADER, "\n".join("- " + c for c in contents), MEMORY_FOOTER)
        if contents else "")
    return block, rec, cls["records"]


def prepare(case_id, condition, k=5, token=None, base=None):
    """Seed + prefetch for ONE (case, condition). Returns a dict the runner can use."""
    from ..data_loader import load_case, memory_texts
    case = load_case(case_id)
    mems = memory_texts(case, condition)
    uid = user_id_for(case_id, "%s-c3" % condition)
    cli = TacClient(uid, base_url=base, token=token)
    actions = seed(cli, mems)
    block, rec, retrieved = prefetch(cli, case["query"], mems, k=k)
    rec.update({"partition": uid, "actions": actions, "token": mask(cli.token),
                "retrieved": [{"id": r.get("id"), "score": r.get("score")} for r in retrieved]})
    return {"case": case, "memories": mems, "block": block, "delivery": rec, "client": cli}


if __name__ == "__main__":
    # Manual check: seed + prefetch one case and print what would be injected.
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--case", type=int, default=2)
    ap.add_argument("--condition", default="Oracle-P")
    ap.add_argument("--k", type=int, default=5)
    a = ap.parse_args()
    out = prepare(a.case, a.condition, k=a.k)
    print(json.dumps({k: v for k, v in out["delivery"].items() if k != "token"},
                     ensure_ascii=False, indent=1))
    print("\n--- block to inject ---\n%s" % out["block"])
    sys.exit(0 if out["delivery"]["verified"] else 1)
