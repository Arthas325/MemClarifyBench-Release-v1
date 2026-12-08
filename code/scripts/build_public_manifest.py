# -*- coding: utf-8 -*-
"""Regenerate MANIFEST.json and SHA256SUMS.txt for the public Git tree.

Run from the package root:
    python code/scripts/build_public_manifest.py

Git supplies the exact public file set, so the internal source snapshot, release
ZIPs, work directories, and bytecode caches cannot enter either manifest. Common
GitHub-facing top-level files are listed first in SHA256SUMS.txt.
"""
import hashlib
import json
import os
import sys
from pathlib import Path

# Running this script must not add bytecode to the tree it is about to hash.
sys.dont_write_bytecode = True

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
MANIFEST_NAMES = {"MANIFEST.json", "SHA256SUMS.txt"}
TOP_PRIORITY = (".env.example", ".gitattributes", ".gitignore", "CITATION.cff",
                "LICENSE-CODE", "LICENSE-DATA", "README.md", "CHANGELOG.md",
                "CONTRIBUTING.md", "USAGE.md", "MANIFEST.json")


def committed_manifest_commit():
    """On CI, bind the verified manifest to the commit that contains it."""
    if not os.environ.get("GITHUB_ACTIONS"):
        return "UNCOMMITTED"
    import subprocess
    result = subprocess.run(["git", "log", "-1", "--format=%H", "--", "MANIFEST.json"],
                            cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    if result.returncode:
        return "CI_UNBOUND"
    return result.stdout.strip() or "CI_UNBOUND"


def exact_bytes_mode(rel):
    """Hash every published file by its work-tree bytes.

    Attachments and formal result files are contract fixtures whose exact hashes are cited
    by the reviewer package. Canonical newline hashing here would silently change their
    published evidence hashes.
    """
    del rel
    return True


def sha256(path):
    path = Path(path)
    rel = os.path.relpath(path, ROOT).replace(os.sep, "/")
    raw = path.read_bytes()
    if not exact_bytes_mode(rel):
        raw = raw.replace(b"\r\n", b"\n")
    return hashlib.sha256(raw).hexdigest()


def is_ignored(path):
    internal = os.path.join(ROOT, "reproduction", "source_snapshot")
    release = os.path.join(ROOT, "release")
    return any(path.startswith(prefix + os.sep) for prefix in (internal, release))


def git_public_paths():
    """Ask Git for tracked and untracked public files, honoring every ignore rule."""
    import subprocess
    result = subprocess.run(
        ["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
        cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
    )
    if result.returncode:
        raise RuntimeError(result.stderr.decode("utf-8", "replace").strip())
    paths = []
    for raw in result.stdout.split(b"\0"):
        if raw:
            rel = raw.decode("utf-8")
            full = os.path.join(ROOT, rel)
            if rel in MANIFEST_NAMES or not os.path.isfile(full):
                continue
            # .gitignore is not inherited from a staged target after a local materialization
            # step. Apply the public-tree boundary explicitly, not only through Git's status.
            normalized = rel.replace("\\", "/")
            parts = normalized.split("/")
            if normalized in (".env",) or normalized.startswith((
                    "release/", "reproduction/source_snapshot/", "reproduction/work/",
                    "reproduction/cache/", "reproduction/generated/")):
                continue
            if normalized.startswith("code/runstore/") or (
                    normalized.startswith("reproduction/")
                    and (normalized.endswith((".png", "_upload.py"))
                         or parts[1:2] == ["git_prepare_release_candidate.py"]
                         or parts[1:2] == ["git_sync_candidate_files.ps1"])):
                continue
            paths.append(full)
    return sorted(set(paths), key=lambda p: os.path.relpath(p, ROOT).replace(os.sep, "/"))


def checksum_order(files):
    def key(path):
        rel = os.path.relpath(path, ROOT).replace(os.sep, "/")
        if os.path.dirname(rel) == "" and rel in TOP_PRIORITY:
            return (0, TOP_PRIORITY.index(rel), "")
        return (1, 0, rel)
    return sorted(files, key=key)


def main():
    files = git_public_paths()
    entries = []
    for path in files:
        rel = os.path.relpath(path, ROOT).replace(os.sep, "/")
        entries.append({"path": rel, "bytes": os.path.getsize(path), "sha256": sha256(path)})
    manifest = {
        "schema_version": 2,
        "release_version": "1.0.1",
        "public_base": "v1.0.1",
        "generated_for_commit": os.environ.get("RELEASE_COMMIT_SHA") or committed_manifest_commit(),
        "dataset_sha256": "624a9464928859b67df45997a833eeee0bf7537673c37ccfd4741b3342eab9e0",
        "generated_by": "Memory-Guided Clarification Benchmark public tree",
        "files": entries,
    }
    with open(os.path.join(ROOT, "MANIFEST.json"), "w", encoding="utf-8", newline="\n") as stream:
        json.dump(manifest, stream, ensure_ascii=False, indent=1)
        stream.write("\n")

    lines = ["%s  %s" % (sha256(path),
                          os.path.relpath(path, ROOT).replace(os.sep, "/"))
             for path in checksum_order(files)]
    with open(os.path.join(ROOT, "SHA256SUMS.txt"), "w", encoding="utf-8", newline="\n") as stream:
        stream.write("\n".join(lines) + "\n")
    print("wrote 2 manifests covering %d files" % len(files))
    return 0


if __name__ == "__main__":
    sys.exit(main())
