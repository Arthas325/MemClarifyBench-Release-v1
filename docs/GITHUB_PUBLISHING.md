# Publishing on GitHub

The public repository is [Arthas325/MemClarifyBench-Release-v1](https://github.com/Arthas325/MemClarifyBench-Release-v1). Use it as the primary shareable link and for later versioned updates. The `v1.0.1` Release carries the fixed public ZIP; `main` carries maintained source.

The private source audit file, generated ZIPs, credentials, caches, and raw traces are excluded by `.gitignore` and are not in the public repository.

## 1. Release entry points

| Item | Location |
|---|---|
| Public repository | https://github.com/Arthas325/MemClarifyBench-Release-v1 |
| Quickstart (English / Chinese) | [`docs/QUICKSTART.md`](QUICKSTART.md) / [`docs/QUICKSTART.zh-CN.md`](QUICKSTART.zh-CN.md) |
| Chinese documentation index | [`docs/zh-CN/README.md`](zh-CN/README.md) |
| Dataset card | [`docs/DATASET_CARD.md`](DATASET_CARD.md) |
| Reproduction guide | [`docs/REPRODUCTION.md`](REPRODUCTION.md) |
| Results summary | [`docs/RESULTS.md`](RESULTS.md) |
| Downloadable v1.0.1 archive | GitHub Releases, tag `v1.0.1` |

The package attribution is Xinyan Hu. Public commits use the maintainer's GitHub-account name `Xinyan Hu`. Contact and affiliation should be added only after the author fixes the submission metadata; do not publish an email address as public author metadata without explicit consent.

## 2. Verify before publishing

Run from the repository root:

```bash
python verify_release.py
python -B -m code.scripts.check_dataset
python -B -m unittest discover -s code/tests -v
python -B run.py runner.par_batch --cases 1 --conditions NoMem --agent codex --check --jobs 1
python -B run.py --env-file private.env runner.par_batch --cases 1 --conditions NoMem --agent codex --probe --jobs 1
```

The fifth command requires private configuration; it checks the control endpoint and Codex/provider wiring without running a benchmark case. The first four are read-only or offline. They, together with clean-extraction verification of the distributed ZIP, are the release gate. The manually dispatched workflow is an optional maintainer check, not a publication requirement.

## 3. Future updates

Clone the public repository with a normal Git client:

```bash
git clone https://github.com/Arthas325/MemClarifyBench-Release-v1.git
cd MemClarifyBench-Release-v1
```

Make changes in a branch, regenerate `MANIFEST.json` and `SHA256SUMS.txt`, rerun all local checks, then open a pull request or commit to `main` through the account's normal Git authentication. Use the GitHub web editor for a one-file documentation correction.

Do not replace `main` history casually: third-party links and release tags refer to existing commits. Make subsequent releases with a new version and tag.

The original [Arthas325/MemClarifyBench-Release](https://github.com/Arthas325/MemClarifyBench-Release) repository and the [Arthas325/MemClarifyBench](https://github.com/Arthas325/MemClarifyBench) development mirror belong to earlier publication attempts. Neither is the current entry point.

## 4. Git LFS

The attached files are all far below GitHub's per-file limit, and the whole repository is approximately 96 MB unpacked including its maintained history. LFS is unnecessary. Do not commit the release ZIP into the working tree as a duplicate of the data; attach it to the GitHub Release.

## 5. Published v1.0.1 Release

The current release is <https://github.com/Arthas325/MemClarifyBench-Release-v1/releases/tag/v1.0.1>. Its public ZIP is hosted outside the Git tree and carries SHA-256 `1fb1f76e481bf34d00efbb5e845833ecadb122764993a41a0ff98879c6a3e796`.

Future releases should attach one clearly named public ZIP and its SHA-256 in the release notes. Do not leave similarly named, conflicting archives on the same release.

## 6. Repository settings

- Enable branch protection on `main` after the initial release.
- Add topics such as `benchmark`, `clarification`, `agent-memory`, `office-agents`, and `reproducible-research`.
- Confirm that the repository description names the benchmark and version.
- The mixed dataset/code licensing is explained in [SECURITY_AND_LICENSING.md](SECURITY_AND_LICENSING.md); GitHub may display one detected license label, so the README and license files are authoritative.
- Add the manuscript citation, DOI, and exact author metadata when those identifiers exist.

## 7. Privacy check

The public Git history must not contain a credential. If a secret is accidentally committed and pushed, rotate it first, then remove it from Git history and purge cached GitHub references. Merely deleting the file in a later commit is insufficient. Never include the private `reproduction/source_snapshot/SOURCE_SNAPSHOT.json`, raw model traces, or private deployment configuration.

The 2026-12-07 public-tree audit scanned the public worktree and available history for API-key and token shapes, private service hosts, profile paths, Office external links, malformed Office archives, and text encoding damage. The public tree reports no credential-shaped match. This is a screening result, not proof that every possible sensitive string is absent. The reviewer package retains raw traces with model aliases and one failed-request private host; those traces stay outside the public repository and require controlled reviewer access.

## 8. Archive and cite

After the fixed Release ZIP passes local checks, archive the exact repository state through Zenodo or an equivalent DOI service. Cite the repository, dataset DOI, version, and manuscript separately. The benchmark's public evidence boundary is described in [RESULTS.md](RESULTS.md): raw traces are private, so public users verify package integrity and curated evidence, not a full trace-governed rebuild.
