# Publishing on GitHub

The public repository is [Arthas325/MemClarifyBench-Release](https://github.com/Arthas325/MemClarifyBench-Release). Use it as the primary shareable link, for the v1.0.0 Release, and for later versioned updates.

The private source audit file, generated ZIPs, credentials, caches, and raw traces are excluded by `.gitignore` and are not in the public repository.

## 1. Release entry points

| Item | Location |
|---|---|
| Public repository | https://github.com/Arthas325/MemClarifyBench-Release |
| Quickstart (English / Chinese) | [`docs/QUICKSTART.md`](QUICKSTART.md) / [`docs/QUICKSTART.zh-CN.md`](QUICKSTART.zh-CN.md) |
| Chinese documentation index | [`docs/zh-CN/README.md`](zh-CN/README.md) |
| Dataset card | [`docs/DATASET_CARD.md`](DATASET_CARD.md) |
| Reproduction guide | [`docs/REPRODUCTION.md`](REPRODUCTION.md) |
| Results summary | [`docs/RESULTS.md`](RESULTS.md) |
| Downloadable v1.0 archive | GitHub Releases, tag `v1.0.0` |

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

The fifth command requires private configuration; it checks the control endpoint and Codex/provider wiring without running a benchmark case. The first four are read-only or offline. The GitHub Actions workflow runs the offline checks on Python 3.12 and 3.13.

## 3. Future updates

Clone the public repository with a normal Git client:

```bash
git clone https://github.com/Arthas325/MemClarifyBench-Release.git
cd MemClarifyBench-Release
```

Make changes in a branch, regenerate `MANIFEST.json` and `SHA256SUMS.txt`, rerun all checks, then open a pull request or commit to `main` through the account's normal Git authentication. Use the GitHub web editor for a one-file documentation correction.

Do not replace `main` history casually: third-party links and release tags refer to existing commits. Make subsequent releases with a new version and tag.

A separate repository, [Arthas325/MemClarifyBench](https://github.com/Arthas325/MemClarifyBench), is a SHA-256 test mirror from the initial publication attempt. It is not the recommended release URL: its first pushes exposed a hosted-CI compatibility limitation. Keep it only as a development mirror or delete it after the release is fully archived.

## 4. Git LFS

The attached files are all far below GitHub's per-file limit, and the whole repository is approximately 96 MB unpacked including its maintained history. LFS is unnecessary. Do not commit the release ZIP into the working tree as a duplicate of the data; attach it to the GitHub Release.

## 5. v1.0.0 Release

Create the GitHub Release from tag `v1.0.0`, targeting `main`:

- Title: `Memory-Guided Clarification Benchmark v1.0`
- Body: a short v1.0 summary, dataset card link, reproduction guide link, and SHA-256 digest.
- Assets: `Memory-Guided-Clarification-Benchmark-v1.0.zip` and `ARTIFACT_SHA256.json`.

Both assets must remain outside the Git tree. The ZIP checksum must be compared to the value in its sidecar JSON before uploading.

## 6. Repository settings

- Enable branch protection on `main` after the initial release.
- Add topics such as `benchmark`, `clarification`, `agent-memory`, `office-agents`, and `reproducible-research`.
- Confirm that the repository description names the benchmark and version.
- The mixed dataset/code licensing is explained in [SECURITY_AND_LICENSING.md](SECURITY_AND_LICENSING.md); GitHub may display one detected license label, so the README and license files are authoritative.
- Add the manuscript citation, DOI, and exact author metadata when those identifiers exist.

## 7. Privacy check

The public Git history must not contain a credential. If a secret is accidentally committed and pushed, rotate it first, then remove it from Git history and purge cached GitHub references. Merely deleting the file in a later commit is insufficient. Never include the private `reproduction/source_snapshot/SOURCE_SNAPSHOT.json`, raw model traces, or private deployment configuration.

The 2026-12-07 candidate audit scanned the public worktree and available history for API-key and token shapes, private service hosts, profile paths, Office external links, malformed Office archives, and text encoding damage. The public tree reports no credential-shaped match. This is a screening result, not proof that every possible sensitive string is absent. The reviewer package retains raw traces with model aliases and one failed-request private host; those traces stay outside the public repository and require controlled reviewer access.

## 8. Archive and cite

After the Release and checks pass, archive the exact repository state through Zenodo or an equivalent DOI service. Cite the repository, dataset DOI, version, and manuscript separately. The benchmark's public evidence boundary is described in [RESULTS.md](RESULTS.md): raw traces are private, so public users verify package integrity and curated evidence, not a full trace-governed rebuild.
