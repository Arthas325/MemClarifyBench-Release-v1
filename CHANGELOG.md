# Changelog

All versions use the repository's dataset version and its Git release tag. The dataset itself remains version 1.0 in these entries; a software or documentation release does not silently alter the frozen data.

## Unreleased roadmap

- Confirm the paper author list, affiliations, manuscript title, and artifact DOI before making manuscript-specific claims in the public repository.
- Determine the final public redistribution policy for the reviewer evidence. Raw traces are not included in the public tree.
- Publish future tagged releases only after a clean archive passes the local checks.

## v1.0.1, 2026-12-08

This maintenance release is published with its clean-verified ZIP in the new public repository. The replaced publication attempt retains its own history.

### Changed

- Added an executable live-run path, environment-file loading, explicit preflight, and MCP launch checks.
- Added English and Chinese quickstarts, a usage and output contract, and a maintenance-oriented publishing guide.
- Updated the provenance and release record so that the fixed Release ZIP is not confused with maintained source on `main`.
- Corrected display rounding in the public results summary and pinned attachment references to the versioned dataset release.

### Integrity

- Verifier and manifest builder do not write Python bytecode into the package.
- The manifest records the release version, dataset SHA-256, and file-level hashes without circular commit binding.
- Dataset, attachment, audit, and formal-result fixtures remain byte-exact; source text uses its committed LF view.
- Fixture bytes remain unchanged from the frozen dataset version.

### Not changed

- `data/dataset.csv`, the 321 attachment entities, and the seven formal result CSVs keep their frozen bytes.
- Raw model traces and the private source-snapshot record remain outside the public release.

## v1.0.0, 2026-12-03

- Initial public release: 200-case synthetic Chinese office benchmark, 1,023 ambiguity points, 1,152 memory records, 321 synthetic attachments, seven formal result CSVs, 40-case human review, data and code documentation, and checksum manifests.
- Initial dataset release in the earlier publication repository.
