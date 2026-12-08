# -*- coding: utf-8 -*-
"""Two dataset guards that must pass before every formal batch.

    python scripts/check_dataset.py

Both checks exist because the failure mode they prevent is SILENT: the experiment runs
normally and the numbers are simply wrong.

  [1] LEAK   attachment metadata under attachments/ carries per-case answer summaries
             (manifest.jsonl -> still_needs_clarification / facts_directly_usable,
             model_outputs/*.json -> the generator output). A harness that can read those
             paths, or a run that stages anything outside attachments/files/id_<N>/, gives the
             agent the answer key. Only filenames + hashes belong at the data level.

  [2] FORMAT dataset.csv must be UTF-8-BOM + CRLF with the 8 expected columns and 200 rows.
             A tool that rewrites line endings (editor formatter, git autocrlf, csv.writer
             without newline="") makes the file unreadable to byte-exact writers and has
             silently changed the dataset once already (2026-11-13).

Exit code 0 = both checks pass.
"""
import csv
import hashlib
import io
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CSV_PATH = os.path.join(ROOT, "data", "dataset.csv")
ATT = os.path.join(ROOT, "attachments")
FIELDS = ["id", "query", "scenario", "task_type", "task_content",
          "ambiguity_details", "attachment_requirement", "memory"]

# strings that mean "this file encodes the answer to an ambiguity point"
LEAK_KEYS = ("still_needs_clarification", "facts_directly_usable", "model_output")


def check_leak():
    bad = []
    for name in sorted(os.listdir(ATT)):
        p = os.path.join(ATT, name)
        if not os.path.isfile(p) or name.startswith("."):
            continue
        # only DATA files can carry a case's answer; prose that merely names the fields
        # (attachments/README.md documents this hazard) must not trip the check.
        if not name.endswith((".json", ".jsonl", ".csv")):
            continue
        with open(p, encoding="utf-8-sig", errors="replace") as f:
            head = f.read(4096)
        for k in LEAK_KEYS:
            if k in head:
                bad.append((name, k))
                break
    return bad


def check_format():
    problems = []
    with open(CSV_PATH, "rb") as f:
        raw = f.read()
    if not raw.startswith(b"\xef\xbb\xbf"):
        problems.append("no UTF-8 BOM")
    if b"\r\n" not in raw:
        problems.append("no CRLF line ends")
    if raw.count(b"\n") != raw.count(b"\r\n"):
        problems.append("mixed line ends")
    text = raw.decode("utf-8-sig")
    rows = list(csv.DictReader(io.StringIO(text, newline="")))
    if list(rows[0].keys()) != FIELDS:
        problems.append("columns %s" % list(rows[0].keys()))
    if len(rows) != 200:
        problems.append("rows %d" % len(rows))
    ids = sorted(int(r["id"]) for r in rows)
    if ids != list(range(1, 201)):
        problems.append("ids are not 1..200")
    return problems, rows, raw


def check_binding(rows):
    """Every M point has exactly one P memory with the same id; every I point has an answer."""
    problems, n_m, n_p = [], 0, 0
    for r in rows:
        pts = json.loads(r["ambiguity_details"] or "[]")
        mem = json.loads(r["memory"] or "[]")
        m_ids = {p["point_id"] for p in pts if p.get("type") == "M"}
        p_ids = [m["memory_id"] for m in mem if m.get("type") == "P"]
        if sorted(m_ids) != sorted(p_ids):
            problems.append("case %s: M points and P memories differ" % r["id"])
        for p in pts:
            if p.get("type") == "I" and not p.get("preset_answer"):
                problems.append("case %s: I point %s has no preset_answer"
                                % (r["id"], p.get("point_id")))
        n_m += len(m_ids)
        n_p += len(p_ids)
    return problems, n_m, n_p


def main():
    ok = True

    bad = check_leak()
    if bad:
        ok = False
        print("[1] LEAK      FAIL")
        for n, k in bad:
            print("      %-28s contains %r -> move it out of the workspace" % (n, k))
    else:
        print("[1] LEAK      ok  (no answer-bearing metadata under attachments/)")

    problems, rows, raw = check_format()
    if problems:
        ok = False
        print("[2] FORMAT    FAIL  " + "; ".join(problems))
        print("      fix: python experiments/fix_line_endings.py --apply")
    else:
        print("[2] FORMAT    ok  (BOM+CRLF, 8 columns, 200 rows, ids 1..200)")

    problems, n_m, n_p = check_binding(rows)
    if problems:
        ok = False
        print("[3] BINDING   FAIL")
        for p in problems[:10]:
            print("      " + p)
    else:
        print("[3] BINDING   ok  (%d M points <-> %d P memories, every I point has a preset_answer)"
              % (n_m, n_p))

    n_pt = sum(len(json.loads(r["ambiguity_details"])) for r in rows)
    n_mem = sum(len(json.loads(r["memory"])) for r in rows)
    # what actually gets staged is what lives in attachments/files/, not the spec column
    files_dir = os.path.join(ATT, "files")
    with_files, with_spec = set(), set()
    for name in os.listdir(files_dir):
        d = os.path.join(files_dir, name)
        if os.path.isdir(d) and os.listdir(d):
            with_files.add(int(name.split("_")[1]))
    for r in rows:
        if (r["attachment_requirement"] or "").strip():
            with_spec.add(int(r["id"]))
    print("\n    sha256(dataset.csv) = %s" % hashlib.sha256(raw).hexdigest()[:16])
    print("    200 cases | %d points | %d memories" % (n_pt, n_mem))
    print("    attachments: %d cases staged | %d cases with attachment_requirement"
          % (len(with_files), len(with_spec)))
    if with_files != with_spec:
        ok = False
        print("    [4] COVERAGE  FAIL  %d case(s) have a spec but no file, %d have a file but no spec"
              % (len(with_spec - with_files), len(with_files - with_spec)))
    print("\n%s" % ("ALL CHECKS PASSED" if ok else "CHECKS FAILED -- do not launch a batch"))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
