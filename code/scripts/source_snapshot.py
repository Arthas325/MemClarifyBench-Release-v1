# -*- coding: utf-8 -*-
"""Explicit private-to-public source manifest outside the distributable tree.

This script is run from the public package root by release maintenance only:

    python code/scripts/source_snapshot.py --source-root C:\\path\\to\\private\\paper
"""
import argparse
import hashlib
import json
import os
import sys

RELEASE = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
RELATIVE_PAIRS = {
    "data/dataset.csv": "data/dataset.csv",
    "data/数据集说明.md": "data/dataset_guide_zh.md",
    "data/attachment_index/attachment_index.json": "data/attachment_index/attachment_index.json",
    "data/attachment_index/case_files.json": "data/attachment_index/case_files.json",
    "attachments/files": "attachments/files",
    "experiments/主实验汇总": "results/formal",
    "experiments/全局汇总/主实验汇总与分析结论.md": "results/formal/analysis_zh.md",
    "deliverables/数据集审计交付物/人工审查材料": "audit/human_review",
    "experiments/runner": "code/runner",
    "experiments/summarize_bundle.py": "code/scripts/summarize_bundle.py",
    "experiments/merge_v9_200.py": "code/scripts/merge_v9_200.py",
}


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def files(root, rel):
    path = os.path.join(root, rel)
    if os.path.isfile(path):
        return [(rel, rel)]
    found = []
    for base, dirs, names in os.walk(path):
        dirs[:] = [d for d in dirs if d != "__pycache__"]
        for name in names:
            if not name.endswith(".pyc"):
                full = os.path.join(base, name)
                found.append((os.path.relpath(full, root).replace(os.sep, "/"), None))
    return found


def is_modified_code(path, release_rel):
    destination = os.path.join(RELEASE, release_rel)
    if not os.path.isfile(destination):
        return True
    return sha256(path) != sha256(destination)


def build(source_root):
    entries = []
    for src_rel, release_rel in sorted(RELATIVE_PAIRS.items()):
        for src_file, _ in sorted(files(source_root, src_rel)):
            src_path = os.path.join(source_root, src_file)
            suffix = os.path.relpath(src_path, os.path.join(source_root, src_rel))
            if os.path.isdir(os.path.join(source_root, src_rel)):
                dst_rel = os.path.join(release_rel, suffix).replace(os.sep, "/")
            else:
                dst_rel = release_rel
            status = "copied"
            if dst_rel.startswith("code/") and is_modified_code(src_path, dst_rel):
                status = "modified-for-public-release"
            elif not os.path.isfile(os.path.join(RELEASE, dst_rel)):
                status = "not-included"
            entries.append({
                "source": src_file,
                "release": dst_rel,
                "source_bytes": os.path.getsize(src_path),
                "source_sha256": sha256(src_path),
                "status": status,
            })
    normalized = []
    for e in entries:
        e.pop("release_sha256", None)
        release_path = os.path.join(RELEASE, e["release"])
        if os.path.isfile(release_path):
            e["release_bytes"] = os.path.getsize(release_path)
            e["release_sha256"] = sha256(release_path)
        normalized.append(e)
    return {
        "schema_version": 1,
        "source_root": os.path.basename(os.path.abspath(source_root)),
        "policy": "private source recorded outside release; raw runs and secrets excluded",
        "intentional_exclusions": ["experiments/runstore raw model traces",
                                   "experiments/gold caches",
                                   "experiments/runner/memory token_handoff.py"],
        "files": normalized,
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--source-root", required=True)
    a = ap.parse_args()
    if not os.path.isdir(a.source_root):
        raise SystemExit("source root not found: %s" % a.source_root)
    out_dir = os.path.join(RELEASE, "reproduction", "source_snapshot")
    os.makedirs(out_dir, exist_ok=True)
    out = os.path.join(out_dir, "SOURCE_SNAPSHOT.json")
    data = build(a.source_root)
    with open(out, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    print("wrote %s (%d source files)" % (out, len(data["files"])))
    return 0


if __name__ == "__main__":
    sys.exit(main())
