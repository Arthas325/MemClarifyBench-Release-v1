# Release Record

Published: 2026-12-08. Dataset version: 1.0. Current public release: `v1.0.1`.

| Item | Value |
|---|---|
| Public repository | https://github.com/Arthas325/MemClarifyBench-Release-v1 |
| Release | https://github.com/Arthas325/MemClarifyBench-Release-v1/releases/tag/v1.0.1 |
| Dataset SHA-256 | `624a9464928859b67df45997a833eeee0bf7537673c37ccfd4741b3342eab9e0` |
| Verified public ZIP | `MemClarifyBench-v1.0.1.zip`, SHA-256 `1fb1f76e481bf34d00efbb5e845833ecadb122764993a41a0ff98879c6a3e796` |

The new repository is the maintained entry point for the public project. The
earlier `MemClarifyBench-Release` repository and `MemClarifyBench` development
mirror remain separate publication history and are not the current download
target. The `v1.0.1` tag is fixed; subsequent maintenance on `main` does not
replace it. The tag name matches the earlier repository's final release, but
the earlier repository's tag is not renamed or moved.

The public ZIP is the authority for byte-exact distribution. It retains the
dataset version 1.0 and seven formal result CSV contents, and adds the runnable
live path, bilingual documentation, and integrity checks. A source checkout and
a GitHub source archive are convenience views; source text may be materialized
with CRLF line endings.

## Public and reviewer artifacts are independent

The public GitHub project and the manuscript reviewer archive are separate
deliverables:

- **Public project:** maintained open-source repository with the public dataset,
  synthetic attachments, runnable code, result tables, and maintenance
  documentation.
- **Reviewer archive:** fixed manuscript evidence with reviewer overviews, raw
  run bundles and case traces, calibration, repetition evidence, human-review
  originals, and attachment entities.

Reviewers should use the fixed reviewer package for manuscript evidence. Public
users should use this GitHub project. The two packages share dataset version 1.0
and synthetic attachment bytes but intentionally do not need identical code,
entry points, or supplementary files.

## Verification environment

| Item | Value |
|---|---|
| Operating system | Windows, local package workspace |
| Python | 3.12.3 |
| Offline requirements | Python standard library only |
| Analysis dependencies | NumPy 2.4.6, SciPy 1.18.1 |
| Live probe during preparation | Codex CLI 0.166.0 against the release-time control endpoint |

## Completed checks

| Check | Result |
|---|---|
| `python verify_release.py` | PASS |
| `python -B -m code.scripts.check_dataset` | PASS |
| `python -B -m unittest discover -s code/tests -v` | 11/11 PASS |
| `python -B run.py runner.par_batch --cases 1 --conditions NoMem --agent codex --check --jobs 1` | PASS (preview only) |
| `python -B run.py runner.par_batch --cases 1 --conditions Oracle-P --agent codex --injection mcp --check --jobs 1` | PASS (offline MCP launch preview) |
| Clean ZIP extraction and verification | PASS; no credentials or bytecode caches used |
| Dataset and formal-result fixtures | Repository checkout and clean ZIP preserve the frozen bytes |
| Hosted CI | Not a publication gate |

The configured probe and one-case wiring checks are release-time observations,
not a rerun of the full experiment. The public package excludes raw historical
traces, so its formal result tables cannot be rebuilt from public traces alone.

## Evidence scope

The public project includes the dataset, attachments, verifier, tests, live-run
source, public human-review evidence, formal result tables, seed provenance,
and checksums. It excludes raw model traces, scoring caches, internal source
mappings, reviewer-only calibration evidence, repetition archives, and
deployment configuration.

An administrator-only source snapshot maps included public artifacts to private
sources for copy auditing. It stays outside the public checkout.

## Integrity files

- `MANIFEST.json` records the release metadata, size, and SHA-256 of each
  distributed file except the two manifest files themselves.
- `SHA256SUMS.txt` records the SHA-256 of each distributed file except itself,
  including `MANIFEST.json`.
- The public ZIP contains 447 files. Its manifest covers 439 files and
  `MANIFEST.json` covers the same file set; source text uses its committed LF
  bytes, while dataset, attachment, audit, and formal-result fixtures remain
  byte-exact.

The manifest does not bind itself to a Git commit. This avoids a circular
requirement in which changing the recorded commit changes the manifest and
therefore the commit content. The release ZIP hash, dataset hash, and
file-level hashes provide the distribution integrity check.

## Distribution caveat

The GitHub Release ZIP is the fixed, byte-exact artifact. A normal source
archive or browser download of individual Office files is a different
distribution channel. Use the Release ZIP when exact fixture bytes matter.

The manuscript reviewer archive does not depend on this public checkout: it
contains its own frozen dataset, result files, and attachment entities.
