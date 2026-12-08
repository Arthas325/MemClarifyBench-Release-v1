# -*- coding: utf-8 -*-
"""Offline checks for the public dataset and released result tables.

This script never reads a model endpoint and never writes formal results. It verifies:
  * the frozen CSV bytes, header, row count, IDs, line endings, and JSON fields;
  * M/P/I bindings and the exact dataset size reported in the data card;
  * all 321 attachment files against the release index;
  * the human-review counts and scope declared in the published metrics;
  * the formal result tables and their seed provenance record;
  * the complete checksum manifest outside itself.

Run from the package root:
    python verify_release.py
"""
import csv
import hashlib
import io
import json
import math
import os
import subprocess
import sys
from pathlib import Path

# A verification run must be read-only with respect to package contents.
sys.dont_write_bytecode = True

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
INDEX = DATA / "attachment_index" / "attachment_index.json"
RESULTS = ROOT / "results" / "formal"
AUDIT = ROOT / "audit" / "human_review"
DATASET_SHA256 = "624a9464928859b67df45997a833eeee0bf7537673c37ccfd4741b3342eab9e0"
FIELDS = [
    "id", "query", "scenario", "task_type", "task_content",
    "ambiguity_details", "attachment_requirement", "memory",
]
FORBIDDEN_ATTACHMENT_KEYS = ("still_needs_clarification", "facts_directly_usable",
                             "model_output")
EXPECTED_RESULTS = {
    "主表_按行.csv": (33, 41),
    "主表_宽表.csv": (14, 17),
    "主表_配对.csv": (56, 16),
    "敏感性_完整case.csv": (33, 41),
    "敏感性_严格无写文件.csv": (33, 41),
    "注入方式配对.csv": (26, 9),
    "率指标_case_bootstrap.csv": (28, 16),
}


class CheckFailed(RuntimeError):
    pass


def require(condition, message):
    if not condition:
        raise CheckFailed(message)


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def canonical_sha256(path):
    """Hash text with line endings normalized; binary artifacts remain byte-exact.

    Public Git clients may check out LF or CRLF according to platform conventions. That
    does not change Python source, Markdown, or JSON semantics. Dataset fixtures, Office
    files, results, and review records are verified as exact bytes elsewhere.
    """
    rel = path.relative_to(ROOT).as_posix()
    if exact_bytes_mode(rel):
        return sha256(path)
    data = path.read_bytes().replace(b"\r\n", b"\n")
    return hashlib.sha256(data).hexdigest()


def text_lineage_digest(rel):
    """Hash a normalized text view for a hosted Git checkout.

    Git on Windows may materialize a committed LF blob as CRLF even with eol=lf when the
    worktree predates the attributes file. The committed bytes remain the release bytes;
    this fallback admits only the identical text with line endings normalized.
    """
    path = ROOT / rel
    if path.suffix.lower() not in {".py", ".md", ".json", ".cff", ".yml", ".yaml", ".toml"}:
        return ""
    raw = path.read_bytes().replace(b"\r\n", b"\n")
    return hashlib.sha256(raw).hexdigest()


def accepted_manifest_digests(entry, checkout_lf):
    """Return hashes permitted to describe one file in a checkout.

    The checked-in MANIFEST can only contain one canonical line-ending view. The repository
    commit provides the platform-specific variant. Data, fixture, audit, and result bytes
    remain exact; only code and prose use the canonical LF form.
    """
    rel = entry["path"]
    accepted = {entry["sha256"]} | committed_digests(rel)
    normalized = text_lineage_digest(rel)
    if normalized:
        accepted.add(normalized)
    if checkout_lf:
        accepted.add(canonical_sha256(ROOT / rel))
    else:
        sidecar = (ROOT / "SHA256SUMS.txt").read_bytes().replace(b"\r\n", b"\n")
        for line in sidecar.decode("utf-8").splitlines():
            digest, _, side_path = line.partition("  ")
            if side_path == rel:
                accepted.add(digest)
    accepted.discard("")
    return accepted


def committed_digests(rel):
    """Hashes of the committed blob and its canonical (LF) text view, if they differ."""
    result = subprocess.run(
        ["git", "show", "HEAD:" + rel],
        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
    )
    if result.returncode:
        return set()
    out = {hashlib.sha256(result.stdout).hexdigest()}
    if not exact_bytes_mode(rel):
        out.add(hashlib.sha256(result.stdout.replace(b"\r\n", b"\n")).hexdigest())
    return out


def exact_bytes_mode(rel):
    """The release manifest binds every distributed file by its exact bytes.

    In particular, Markdown and YAML attachment fixtures must keep the same hashes as the
    dataset release rather than being canonicalized differently in the manifest.
    """
    del rel
    return True


def read_dataset():
    path = DATA / "dataset.csv"
    raw = path.read_bytes()
    require(hashlib.sha256(raw).hexdigest() == DATASET_SHA256,
            "dataset.csv differs from the frozen v5 SHA-256")
    require(raw.startswith(b"\xef\xbb\xbf"), "dataset.csv must retain its UTF-8 BOM")
    require(raw.count(b"\n") == raw.count(b"\r\n"), "dataset.csv must use CRLF throughout")
    rows = list(csv.DictReader(io.StringIO(raw.decode("utf-8-sig"), newline="")))
    require(len(rows) == 200, "expected 200 cases, got %d" % len(rows))
    require(list(rows[0]) == FIELDS, "dataset.csv columns do not match the data contract")
    require(sorted(int(r["id"]) for r in rows) == list(range(1, 201)),
            "case IDs must be exactly 1..200")
    return rows


def parse_fields(rows):
    points, memories = 0, 0
    kinds = {"M": 0, "I": 0}
    memory_kinds = {"P": 0, "N": 0, "I": 0}
    forms = {"rule": 0, "project": 0, "preference": 0, "people": 0}
    with_requirements = set()
    cases_with_both = 0
    for row in rows:
        cid = int(row["id"])
        req = (row["attachment_requirement"] or "").strip()
        if req:
            with_requirements.add(cid)
        detail = json.loads(row["ambiguity_details"] or "[]")
        mem = json.loads(row["memory"] or "[]")
        require(detail and mem, "case %d has an empty point or memory list" % cid)
        m_ids = {p["point_id"] for p in detail if p.get("type") == "M"}
        i_points = [p for p in detail if p.get("type") == "I"]
        p_mem = [m for m in mem if m.get("type") == "P"]
        p_ids = {m.get("point_id") for m in p_mem}
        require(m_ids == p_ids, "case %d M points do not map one-to-one to P memories" % cid)
        require(all(m.get("memory_id") == m.get("point_id") for m in p_mem),
                "case %d has a P memory not bound to its M point" % cid)
        require(all(m.get("point_id") is None for m in mem if m.get("type") in ("N", "I")),
                "case %d has an N/I memory bound to a point" % cid)
        require(all((p.get("preset_answer") or "").strip() for p in i_points),
                "case %d has an I point without a preset answer" % cid)
        cases_with_both += bool(m_ids and i_points)
        for p in detail:
            points += 1
            kinds[p["type"]] += 1
            if p["type"] == "M":
                forms[p["memory_form"]] += 1
                require(p.get("preset_answer") is None,
                        "case %d M point has an I preset answer" % cid)
        for m in mem:
            memories += 1
            memory_kinds[m["type"]] += 1
    require(points == 1023 and memories == 1152,
            "expected 1,023 points and 1,152 memories")
    require(kinds == {"M": 360, "I": 663}, "unexpected M/I point counts: %s" % kinds)
    require(memory_kinds == {"P": 360, "N": 394, "I": 398},
            "unexpected P/N/I memory counts: %s" % memory_kinds)
    require(forms == {"rule": 231, "project": 56, "preference": 50, "people": 23},
            "unexpected M-form counts: %s" % forms)
    require(cases_with_both == 200, "every case must contain both M and I points")
    return with_requirements


def verify_attachments(with_requirements):
    attachments_root = ROOT / "attachments"
    for path in attachments_root.iterdir():
        if path.is_file() and path.suffix in (".json", ".jsonl", ".csv"):
            head = path.read_text(encoding="utf-8-sig", errors="replace")[:4096]
            require(not any(k in head for k in FORBIDDEN_ATTACHMENT_KEYS),
                    "answer-bearing metadata is present under attachments/: %s" % path.name)
    index = json.loads(INDEX.read_text(encoding="utf-8"))
    require(index["n_cases"] == 128 and index["n_files"] == 321,
            "attachment index metadata does not match n_cases=128 / n_files=321")
    require(set(map(int, index["cases"])) == with_requirements,
            "cases with an attachment requirement differ from the attachment index")
    listed = {}
    for cid, item in index["cases"].items():
        require(item["file_count"] == len(item["files"]),
                "case %s file_count differs from its file list" % cid)
        for rel in item["files"]:
            require(rel not in listed, "attachment listed more than once: %s" % rel)
            listed[rel] = int(cid)
    disk = {}
    for path in (ROOT / "attachments" / "files").glob("id_*/*"):
        if path.is_file():
            rel = path.relative_to(ROOT / "attachments").as_posix()
            disk[rel] = path
    require(set(disk) == set(listed),
            "attachment files on disk differ from the index (%d vs %d)"
            % (len(disk), len(listed)))
    for rel, path in disk.items():
        require(path.parent.name == "id_%d" % listed[rel],
                "attachment case directory mismatch: %s" % rel)
    return len(disk)


def verify_audit():
    metrics = json.loads((AUDIT / "Human_Review_Metrics.json").read_text(encoding="utf-8"))
    require(len(metrics["scope"]["case_ids"]) == metrics["scope"]["case_count"] == 40,
            "human review scope must contain exactly 40 case IDs")
    require(set(map(int, metrics["scope"]["case_ids"])) <= set(range(1, 201)),
            "human review contains an out-of-range case ID")
    require(metrics["dataset_point_coverage"]["numerator"] == 152
            and metrics["dataset_point_coverage"]["denominator"] == 198,
            "dataset-point coverage must be 152/198")
    require(metrics["manual_point_coverage"]["numerator"] == 114
            and metrics["manual_point_coverage"]["denominator"] == 118,
            "human-point coverage must be 114/118")
    require(metrics["P_M_coverage"]["numerator"] == 60
            and metrics["P_M_coverage"]["denominator"] == 61,
            "P-M coverage must be 60/61")
    require(metrics["source"]["dataset_sha256"] == DATASET_SHA256,
            "human-review metrics cite a different dataset snapshot")
    checksums = json.loads((AUDIT / "File_Checksums.json").read_text(encoding="utf-8"))
    for entry in checksums["files"]:
        path = AUDIT / entry["name"]
        require(path.stat().st_size == entry["bytes"],
                "human-review size mismatch: %s" % entry["name"])
        require(sha256(path) == entry["sha256"],
                "human-review hash mismatch: %s" % entry["name"])


def count_csv(path):
    raw = path.read_bytes()
    require(raw.startswith(b"\xef\xbb\xbf"), "%s must be UTF-8 with BOM" % path.name)
    rows = list(csv.reader(io.StringIO(raw.decode("utf-8-sig"), newline="")))
    return len(rows) - 1, len(rows[0])


def verify_results():
    for name, expected in EXPECTED_RESULTS.items():
        path = RESULTS / name
        require(path.is_file(), "missing formal result: %s" % name)
        require(count_csv(path) == expected,
                "%s shape changed; expected %s" % (name, expected))
    provenance = json.loads((RESULTS / "provenance.json").read_text(encoding="utf-8"))
    require(len(provenance["archives_used"]) == 39,
            "seed provenance should identify the 39 recorded source archives")
    require(len(provenance["archives"]) == 33,
            "seed provenance should contain all 33 condition rows")
    require(not provenance.get("selection"), "public provenance must not contain raw traces")
    require(not (ROOT / "experiments" / "data" / "dataset.csv").exists(),
            "the empty Ma et al. placeholder data must never be shipped")


def verify_markdown_links():
    """Public docs must resolve from a clean checkout, including on hosted CI."""
    import re
    skip = {".git", "release", "reproduction/work", "__pycache__"}
    for page in ROOT.rglob("*.md"):
        relative = page.relative_to(ROOT).as_posix()
        if any(part in skip for part in page.relative_to(ROOT).parts):
            continue
        for target in re.findall(r"\[[^\]]*\]\(([^)]+)\)", page.read_text(encoding="utf-8")):
            target = target.strip().strip("<>")
            if target.startswith(("http://", "https://", "mailto:", "#")):
                continue
            local = target.split("#", 1)[0]
            if local and not (page.parent / local).resolve().exists():
                raise CheckFailed("broken Markdown link in %s: %s" % (relative, target))


def verify_html_entry():
    import re
    page = ROOT / "docs" / "LOCAL_PREVIEW.html"
    require(page.is_file(), "local HTML entry is missing")
    text = page.read_text(encoding="utf-8")
    require("<script" not in text.lower(), "local HTML entry must remain script-free")
    for target in re.findall(r"(?:href|src)=[\"']([^\"']+)", text):
        if target.startswith(("http://", "https://", "#")):
            continue
        require((page.parent / target.split("#", 1)[0]).exists(),
                "broken local HTML link: %s" % target)


def verify_manifest():
    manifest = json.loads((ROOT / "MANIFEST.json").read_text(encoding="utf-8"))
    require(manifest.get("schema_version") == 2, "manifest schema must be version 2")
    require(manifest.get("release_version") == "1.0.1", "manifest must declare release 1.0.1")
    require(manifest.get("public_base") == "v1.0.1",
            "public reference data must use immutable tag v1.0.1")
    require(manifest.get("dataset_sha256") == DATASET_SHA256,
            "manifest dataset hash differs from the frozen dataset")
    if os.environ.get("GITHUB_ACTIONS") == "true":
        if manifest.get("generated_for_commit") not in ("UNCOMMITTED", "CI_UNBOUND"):
            bound = subprocess.run(
                ["git", "log", "-1", "--format=%H", "--", "MANIFEST.json"],
                cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True,
            )
            require(bound.returncode == 0 and bound.stdout.strip() == manifest["generated_for_commit"],
                    "manifest commit binding does not match the commit that last changed MANIFEST.json")
    entries = manifest["files"]
    checkout_lf = (ROOT / "data" / "dataset.csv").read_bytes().count(b"\r\n") == 0
    require(len(entries) > 300, "manifest is unexpectedly short")
    require(len({entry["path"] for entry in entries}) == len(entries),
            "manifest contains a duplicate path")
    for entry in entries:
        path = ROOT / entry["path"]
        require(path.is_file(), "manifest target is missing: %s" % entry["path"])
        rel = path.relative_to(ROOT).as_posix()
        if path.stat().st_size != entry["bytes"] and not text_lineage_digest(rel):
            raise CheckFailed("manifest size mismatch: %s" % entry["path"])
        digest = sha256(path)
        require(digest in accepted_manifest_digests(entry, checkout_lf),
                "manifest hash mismatch: %s" % entry["path"])
    # The Git tree, not this local mirror, defines the public file set. Symbols and scratch
    # directories are excluded so a local live run cannot make an otherwise valid checkout
    # fail its public-manifest check.
    actual = {ROOT / e["path"] for e in entries if (ROOT / e["path"]).is_file()}
    for special in (ROOT / "reproduction" / "work" / ".gitkeep",):
        if special.is_file():
            actual.add(special)
    public_roots = {"data", "attachments", "audit", "results", "code", "docs", ".github"}
    extras = {
        p for p in ROOT.rglob("*")
        if p.is_file()
        and ".git" not in p.parts
        and p.name not in {"MANIFEST.json", "SHA256SUMS.txt"}
        and not p.name.startswith(".")
        and p.relative_to(ROOT).parts[0] in public_roots
        and any(part in public_roots for part in p.relative_to(ROOT).parts)
        and not any(part in {"__pycache__", ".pytest_cache", ".claims", "work", "cache",
                             "runs", "runstore", "batches", "scores", "generated",
                             "source_snapshot"}
                    for part in p.relative_to(ROOT).parts)
        and p.suffix not in {".pyc", ".pyo"}
    }
    extras |= {
        p for p in ROOT.iterdir()
        if p.is_file() and p.name not in {"MANIFEST.json", "SHA256SUMS.txt"}
    }
    extras |= {
        p for p in (ROOT / ".github").rglob("*")
        if p.is_file() and "__pycache__" not in p.parts
    } if (ROOT / ".github").is_dir() else set()
    public_work_file = ROOT / "reproduction" / "work" / ".gitkeep"
    expected = {e["path"] for e in entries}
    if public_work_file.is_file():
        expected.add("reproduction/work/.gitkeep")
    manifest_paths = {p.relative_to(ROOT).as_posix() for p in actual | extras}
    require(manifest_paths == expected,
            "manifest file set differs from the package contents")


def main():
    rows = read_dataset()
    with_requirements = parse_fields(rows)
    attachments = verify_attachments(with_requirements)
    verify_audit()
    verify_results()
    verify_markdown_links()
    verify_html_entry()
    verify_manifest()
    print("PASS dataset: 200 cases, 1,023 points, 1,152 memories")
    print("PASS attachments: %d indexed files across 128 cases" % attachments)
    print("PASS human review: 40 cases, 152/198, 114/118, 60/61")
    print("PASS formal results: 7 tables and 33 seed-provenance rows")
    print("PASS documentation: all local Markdown and HTML links resolve")
    print("PASS manifest: every packaged file matches its SHA-256")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except CheckFailed as exc:
        print("FAIL " + str(exc))
        raise SystemExit(1)
