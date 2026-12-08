# Contributing and Maintaining

This repository is both a benchmark and an evidence record. Changes must preserve both roles.

## Version and data policy

- A dataset change requires a new dataset version and a new dataset SHA-256. Do not silently rewrite `data/dataset.csv`.
- A formal result table is immutable output for its recorded experiment. New runs go in a separate directory with their own configuration and provenance.
- `v1.0.1` is the current published baseline. Create a new tag for later releases; never move a published tag.
- The repository belongs to the v1.0 dataset generation. Dataset and formal-result changes require a new version rather than an in-place replacement.

## Workflow

1. Create a branch from `main`.
2. Make a scoped change. Record any new run under a new run identifier.
3. Run the offline checks:

   ```bash
   python verify_release.py
   python -m code.scripts.check_dataset
   python -m unittest discover -s code/tests -v
   python run.py runner.par_batch --cases 1 --conditions NoMem --agent codex --check --jobs 1
   python run.py runner.par_batch --cases 1 --conditions Oracle-P --agent codex --injection mcp --check --jobs 1
   ```

4. Regenerate the manifest only after the content is final:

   ```bash
   python code/scripts/build_public_manifest.py
   python verify_release.py
   ```

5. Review the diff. Do not commit credentials, private endpoints, raw traces, generated run directories, release ZIPs, or the private source-snapshot record.
6. Commit and open a pull request. The offline checks are the local release gate; hosted CI is optional. Never move a published tag.

## Adding a benchmark case or attachment

A complete change records:

- case ID, query, hidden scenario, first- and second-level task type;
- every M and I ambiguity point, with P memory bound to M;
- preset answers for every I point;
- related-but-inapplicable N memories and unrelated I-memories;
- an attachment specification and synthetic file with hashes;
- a check that neither the attachment nor metadata exposes an answer;
- a check that the file opens in target tools and is byte-stable.

Do not add attachment files at the repository root. Keep the case-to-file index exact and add a synthetic-only metadata statement.

## Adding a harness or model

Record the harness and version, executable, base model, provider, delivery channel, configuration fingerprint, virtual date, permissions, attachment staging, timeouts, and parsing version. Do not merge results from different configurations into one row.

Raw traces should be stored outside the Git tree. A future public trace release must be separately reviewed, redacted, hashed, and versioned; a maintained code update must not be disguised as an immutable evidence release.

## Review criteria

- Dataset hash and M/P bindings are intact.
- Attachments are synthetic, openable, non-answer-bearing, and index-consistent.
- Metrics use explicit numerators and denominators.
- No hidden label, scenario, preset answer, or type label leaks to the agent under test.
- Formal results are not replaced in place.
- Public documentation admits missing evidence and configuration differences.
- The archive verifies from a clean extraction, outside Git, without a model call.

## Reporting problems

Open an issue with a minimal reproduction, the release tag, Python version, harness version, and the failing command. Remove keys and personal paths from logs before posting. For a data or attachment problem, include the case ID and file hash, not a public redistribution copy of private material.

## Licensing of contributions

Contributions to code are accepted under MIT. Contributions to dataset content and synthetic attachments are accepted under CC BY 4.0. By submitting a contribution, you confirm that you have the right to redistribute it under the applicable license.
