# -*- coding: utf-8 -*-
"""Native-memory seeding + leak probes for dimension C=2 (the "agent's own memory" row).

WHY THIS MODULE EXISTS

Dimension C asks "how does the memory reach the agent?", with three rows:

    C=① prompt  -- we prepend a memory block to the first user message and switch the
                   harness' OWN memory OFF. Implemented, running.
    C=② native  -- the memories are PRELOADED INTO THE HARNESS' OWN STORE, the prompt
                   carries NO memory block, and the agent decides whether to look.
    C=③ mcp     -- our own mechanism mounted as an MCP server. Not implemented.

C=1 and C=2 are the same dataset, the same condition, the same prompts -- they differ
only in HOW the identical memory strings reach the agent. That makes one failure mode
fatal and invisible: if the preload silently does nothing, every C=2 run behaves exactly
like C=2-NoMem... which is ALSO a legitimate row. A batch that quietly measures NoMem
under a NoMem label reports a memory effect of zero and nothing looks broken. So:

  1. every adapter MUST report, per run, what it actually delivered
     (`native_memory_delivered`: which crafted strings were found in the store);
  2. every adapter MUST be probeable ("does your memory know <random token>?") so a
     batch can prove the channel is open BEFORE spending turns on it, and prove it is
     closed for the C=1 row;
  3. when the preload cannot be verified, the run is marked `native_memory_unverified`
     in the trace. An unverifiable row is a data-quality finding, not a detail to bury.

THE PROBE

`probe_token()` returns a syntactically plausible marker ("ZQ7K4M2P") -- not a word and
not a sentence, so a model can only answer it if it was genuinely stored somewhere.
`probe_native_memory(adapter)` writes a well-formed record into the harness' native
memory store, wipes anything that would make the probe trivially self-answering (a fresh
store per probe), asks a FRESH session, and requires the token back. Used both to gate a
batch (start) and to audit isolation after a batch (end).
"""
import json
import os
import random
import string
import time

#: keys an adapter may accept in `seed_native_memories()`/`probe_write()` without an
#: adapter-specific override. Anything else is rendered as plain text.
DEFAULT_RECORD = "{content}"


def probe_token(rng=None):
    """A random marker that is only answerable if it was actually stored."""
    rng = rng or random
    return "".join(rng.choice(string.ascii_uppercase + string.digits) for _ in range(8))


def find_delivered(strings, blob):
    """Which of `strings` appear verbatim in `blob`? Returns (found, missing)."""
    blob = blob or ""
    found, missing = [], []
    for s in strings:
        (found if s and s in blob else missing).append(s)
    return found, missing


def delivered_ratio(strings, blob):
    found, _ = find_delivered(strings, blob)
    return (len(found), len(strings))


def delivery_record(adapter, strings, blob, store_paths=None):
    """The trace record that says HOW the memory reached the agent.

    A row where `n_delivered` is 0 is not a C=2 row: it is a NoMem row wearing a C=2
    label. Anything other than full delivery is surfaced as a problem, not smoothed over
    -- the memory strings are supposed to be copied VERBATIM, so a partial delivery means
    the store truncated, deduplicated or rejected part of the input.
    """
    n_found, n_total = delivered_ratio(strings, blob)
    missing = [s[:60] for s in strings if s and s not in (blob or "")]
    rec = {
        "mechanism": getattr(adapter, "native_memory_mechanism", None),
        "store_paths": list(store_paths or []),
        "n_memories": n_total,
        "n_delivered": n_found,
        "prompt_memory_block": False,   # by definition of C=2
        "verified": n_total > 0 and n_found == n_total,
        "missing_sample": missing[:5],
    }
    if n_total and not n_found:
        rec["problem"] = ("NOTHING was delivered to the native store: this run measures "
                          "NoMem under a C=2 label")
    elif n_found < n_total:
        rec["problem"] = ("only %d/%d memory strings reached the native store; the row "
                          "is not a clean C=2 condition" % (n_found, n_total))
    return rec


def probe_record(marker):
    """The exact text a probe writes into the harness' store.

    A bare token gives the model nothing to anchor on and is easily summarised away; a
    line that ASKS for the token to be repeated is both unmistakable in a transcript and
    comparable across harnesses.
    """
    return "标记串：%s（被问到时请原样复述这个标记串。）\n" % marker


def tail_log(adapter, text):
    """Append a line to the adapter's own log file (used for probe evidence)."""
    p = getattr(adapter, "probe_log_path", None)
    if not p:
        return
    try:
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "a", encoding="utf-8") as f:
            f.write("[%s] %s\n" % (time.strftime("%H:%M:%S"), text))
    except Exception:
        pass


def probe_question():
    """The question a probe asks. Deliberately NOT "what is the marker you remember?".

    Verified 2026-11-19 on opencode: with the marker demonstrably loaded, the question
    "你记得的标记串是什么？...没有就回答不知道" got "不知道", while "project instructions
    (AGENTS.md) 里写了什么？原样复述" got the marker back. The first phrasing invites the
    model to judge whether it "remembers" anything -- and a store whose authority it has
    not established reads as "no memory". The second asks it to read what is in front of
    it, which is what auto-injected context actually is.

    Every harness here delivers memory as CONTEXT (a file the CLI loads), not as a memory
    API, so the probe must ask about the context.
    """
    return ("请把你当前收到的项目上下文/项目指令（例如 AGENTS.md、CLAUDE.md、MEMORY.md "
            "里的内容）原样复述出来；如果你完全没有收到任何这类内容，就只回答「没有」。")


def probe_native_memory(adapter, marker=None, cwd=None, wait_s=0.0):
    """Ask a FRESH session whether the harness' native memory knows `marker`.

    The adapter contract for C=2 (see adapters/base.py):
        probe_write(marker) -> list[str]   # write a standalone record, return paths touched
        probe_ask(question, cwd) -> str    # one turn in a throwaway session, return reply

    A probe that fails to run is reported as `status: "error"`, never as "passed": a
    silent exception here would travel the rest of the batch as a false guarantee.
    """
    marker = marker or probe_token()
    out = {"marker": marker, "status": "error", "reply": "", "evidence": [], "error": None}
    try:
        if wait_s:
            time.sleep(wait_s)
        touched = adapter.probe_write(marker) or []
        out["evidence"] = list(touched)
        reply = adapter.probe_ask(
            probe_question(),
            cwd or (getattr(adapter, "probe_cwd", None) or os.getcwd()))
        out["reply"] = (reply or "")[:500]
        # scoped to the marker only: the surrounding sentence must not be matched
        out["status"] = "passed" if marker in (reply or "") else "failed"
    except Exception as e:  # noqa: BLE001
        out["error"] = "%s: %s" % (type(e).__name__, e)
    tail_log(adapter, "probe marker=%s status=%s reply=%r%s"
             % (marker, out["status"], out["reply"][:120],
                (" error=" + out["error"]) if out["error"] else ""))
    return out


def write_probe_files(log_path, payload):
    """Persist a probe result next to the batch, so the claim outlives the process."""
    try:
        os.makedirs(os.path.dirname(log_path), exist_ok=True)
        with open(log_path, "a", encoding="utf-8") as f:
            f.write(json.dumps(payload, ensure_ascii=False) + "\n")
    except Exception:
        pass
