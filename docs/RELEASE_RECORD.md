# Release Record

Initial release: 2026-12-03. Maintenance candidate: 2026-12-07. Dataset version: 1.0.

| Release | Commit | State |
|---|---|---|
| `v1.0.0` | `9374e887b15c9735464ab2319dcf8e4f13301737` | Published, immutable initial data release |
| Public `main` at audit start | `bdbcf71c68a23aba6532686d3acc4a0d7ad28971` | Observed from the GitHub API on 2026-12-07; not the same as the local baseline |
| `v1.0.1` candidate | Parent `152ee70913c63f598fb61ba5acb83458b8a3fbd34181a0d45eeb478a9670b7d` | Prepared public tree; final commit and tag require a clean archive and hosted CI |

Do not move or recreate a published tag. The previous record cited run `47057869473` for commit `757089d`, but the GitHub API showed that `main` subsequently advanced to `bdbcf71`. Treat CI run IDs as historical evidence only when they are paired with the exact commit that they checked.

The prepared `v1.0.1` project keeps the version 1.0 dataset and seven formal result CSV contents intact. It adds a runnable live path, bilingual usage documentation, a manifest release binding, and reproducible integrity checks. Its final commit, tag, and hosted CI result must be recorded here before a public announcement.

## Public and reviewer artifacts are independent

The public GitHub project and the manuscript reviewer archive are separate deliverables:

- **Public project:** maintained open-source repository with the public dataset, synthetic attachments, runnable code, result tables, and maintenance documentation.
- **Reviewer archive:** fixed manuscript evidence with the reviewer read-only package, raw run bundles and case traces, router calibration, repetition evidence, human-review originals, and an attachment companion.

They intentionally need not contain the same code, entry points, or files. Reviewers use the reviewer archive for the paper evidence; public users use the GitHub project. Dataset version 1.0 and synthetic attachment bytes are shared, while privacy and execution surfaces differ. Do not describe the public project as a substitute for the reviewer archive, and do not describe the reviewer archive as a public code release.

## Verification environment

| Item | Value |
|---|---|
| Operating system | Windows, local package workspace |
| Python | 3.12.3 |
| Offline requirements | Python standard library only |
| Analysis dependencies | NumPy 2.4.6, SciPy 1.18.1 |
| Live model probe | Codex CLI 0.166.0 against the release-time control endpoint |

## Completed checks for the prepared public tree

| Check | Result |
|---|---|
| `python verify_release.py` | PASS |
| `python -B -m code.scripts.check_dataset` | PASS |
| `python -B -m unittest discover -s code/tests -v` | 11/11 PASS |
| `python -B run.py runner.par_batch --cases 1 --conditions NoMem --agent codex --check --jobs 1` | PASS (preview only) |
| `python -B run.py runner.par_batch --cases 1 --conditions Oracle-P --agent codex --injection mcp --check --jobs 1` | PASS (offline MCP launch preview) |
| Clean ZIP extraction and verification | PASS; no credentials or bytecode caches used |
| GitHub Actions for this exact candidate | Pending commit and push |
| Dataset and formal result fixtures | Worktree and clean ZIP preserve the frozen bytes |

The earlier configured Codex probe and one-case NoMem/Oracle-P wiring check remain useful historical release-time observations. They are not evidence that this new candidate's full live experiment was rerun. The public package excludes raw historical traces, so its formal tables cannot be rebuilt from public traces alone.

## Evidence scope

The public project includes the dataset, attachments, verifier, tests, live-run source, public human-review evidence, formal result tables, seed provenance, and checksums. It excludes raw model traces, scoring caches, internal source mappings, reviewer-only calibration evidence, repetition archives, and deployment configuration.

An administrator-only source snapshot maps included public artifacts to private sources for copy auditing. It is kept outside the public checkout. The archive omits private traces, caches, deployment configuration, and the pre-atomic legacy persona source.

## Final integrity files

- `MANIFEST.json`: schema-bound release metadata plus exact size and SHA-256 for every distributed file except the two manifest files themselves.
- `SHA256SUMS.txt`: SHA-256 for every distributed file except itself, including `MANIFEST.json`.
- The prepared clean archive contains 447 files. The manifest covers the 438 files other than the two manifest files and the six untracked Git-internal publication-helper paths that are intentionally excluded by the public-tree policy.

The manifest's `generated_for_commit` field is filled once the final commit exists. CI regenerates the manifest, checks that regeneration is deterministic, and verifies the commit binding.

## Publishing caveat: binary files hosted by GitHub

The prepared archive preserves exact fixture bytes and verifies from its clean extraction. GitHub's normal web upload path stores images and Office files as **Git blobs**; fetching these blobs is not the same operation as committing a byte-for-byte ZIP asset. The existing hosted `v1.0.0` tag and the prepared `v1.0.1` candidate should therefore be treated as two different distribution channels, not identical byte sets.

For a public release that must preserve dataset, result, and attachment hashes exactly, attach the prepared ZIP as a GitHub **Release asset**. If an exact-byte Git checkout is also required, use Git LFS with documented `git lfs fetch` and `git lfs checkout` steps, or publish the ZIP archive as authoritative. Do not claim that a plain hosted Git clone reproduces the prepared ZIP hashes; review the canonical publication channel and tell reviewers which channel is authoritative.

The manuscript reviewer archive does not depend on this public Git checkout: it contains its own frozen dataset, result files, and attachment entities.
