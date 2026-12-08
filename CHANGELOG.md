# Changelog

All versions use the repository's dataset version and its Git release tag. The dataset itself remains version 1.0 in these entries; a software or documentation release does not silently alter the frozen data.

## Unreleased roadmap

- Confirm the paper author list, affiliations, manuscript title, and artifact DOI before making manuscript-specific claims in the public repository.
- Determine the final public redistribution policy for the reviewer evidence. Raw traces are not included in the public tree.
- Publish a tagged release only after a clean archive passes all checks.

## v1.0.1 candidate, 2026-12-07

This candidate is a maintenance release over `v1.0.0`. The tag must not be moved; publish `v1.0.1` only after the exact commit, clean archive, and CI checks pass.

### Changed

- Added an executable live-run path, environment-file loading, explicit preflight, and MCP launch checks.
- Added English and Chinese quickstarts, a usage and output contract, and a maintenance-oriented publishing guide.
- Updated the provenance and release record so that a local worktree is not confused with the immutable `v1.0.0` tag or the current public `main`.
- Corrected display rounding in the public results summary and pinned attachment references to the versioned dataset release.

### Integrity

- Verifier and manifest builder do not write Python bytecode into the package.
- The manifest records the release version, dataset SHA-256, and intended source commit.
- Attachment fixtures are marked byte-exact so text fixtures are not altered by Git line-ending conversion.
- Fixture bytes remain unchanged from the frozen dataset version.

### Not changed

- `data/dataset.csv`, the 321 attachment entities, and the seven formal result CSVs keep their frozen bytes.
- Raw model traces and the private source-snapshot record remain outside the public release.

## v1.0.0, 2026-12-03

- Initial public release: 200-case synthetic Chinese office benchmark, 1,023 ambiguity points, 1,152 memory records, 321 synthetic attachments, seven formal result CSVs, 40-case human review, data and code documentation, and checksum manifests.
- Reproduce the tag through the GitHub Release. The release tag is immutable.
