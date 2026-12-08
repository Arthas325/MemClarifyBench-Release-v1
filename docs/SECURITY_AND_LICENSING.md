# Security, Privacy, and Licensing

## 1. Release boundary

This package contains synthetic benchmark data, their synthetic attachments, evaluation code, public audit documents, and derived formal result tables. It does **not** contain:

- API keys, bearer tokens, or account credentials;
- private service URLs or deployment hostnames;
- private users' filesystem paths;
- raw traces from the private experiments;
- unrelated model outputs, intermediate scratch notes, or historical caches.

The release process removes these items from the public artifact rather than relying on a reader not to notice them.

## 2. Credentials

Code reads service configuration from environment variables and fails closed when required values are absent. No credentials are included in `.env.example`.

Before publishing a modified copy:

```bash
python code/verify_release.py
```

Also run a dedicated secret scanner against the completed repository and generated archive. A scanner should cover plain text, Office document metadata, archive members, and Git history if the artifact is hosted in Git.

Rotate a credential immediately if it was ever committed, emailed, pasted into a trace, or stored in a public artifact. Removing the line from a file alone is not sufficient after a secret has been exposed.

## 3. Raw traces and reason for withholding

The private run archive includes full agent conversations, failures, tool output, and generated content. Some outputs contain unrelated business-like material, endpoint errors, and details not needed to verify the benchmark. Publishing that tree wholesale would broaden the disclosure beyond the research artifact.

The public package instead includes a seed provenance file that records condition archive names and search patterns with raw per-case selections removed. Consequently, the released formal tables are auditable for schema, counts, metric definitions, and provenance structure, but they are not independently recomputable without the private traces.

The manuscript reviewer archive is exactly this kind of separate artifact: it keeps raw traces for controlled review and explicitly does not claim public redistribution safety. It records 2,219 files containing original model aliases, one failed-request private hostname, and 22 files with local-path shapes, while finding no API-key-shaped text in its 2,733 runstore JSON files. Do not move that tree into this public repository.

If a future release publishes trace data, create another separately reviewed trace artifact:

1. Select only traces needed to reproduce the reported table.
2. Redact endpoint hostnames, tokens, account paths, headers, and unrelated content.
3. Retain the fields needed for scoring: case ID, condition, question text, answer text, point routing, final plan when needed, and write-audit status.
4. Record a per-file manifest and a reproducible table build.
5. Verify that no model credential, user data, or unrelated private material is present.

Do not claim that the current formal CSV can be rebuilt from the public package alone.

## 4. Dataset license

The synthetic dataset (`data/dataset.csv` and `attachments/files/**`) is released under the **Creative Commons Attribution 4.0 International license (CC BY 4.0)**: https://creativecommons.org/licenses/by/4.0/

This permits sharing and adaptation, including commercial use, with attribution. The release must preserve the dataset name, version, source link, and modification notice. Users must not imply that the authors endorse a derived benchmark without a separate agreement.

## 5. Software license

Code under `code/` is released under the **MIT License**. The software is provided as-is and without warranty. Each redistribution must retain the copyright and permission notice in [LICENSE-CODE](../LICENSE-CODE).

The experiment code launches third-party harnesses. Those tools have their own licenses and terms, which are not re-licensed by this package.

## 6. Third-party materials

The attachments are generated evaluation fixtures. They may refer to generic-looking company and product names and imitate common office formats, but they are part of the benchmark data and are covered by the dataset license above.

Before a derived redistribution, contributors are responsible for excluding any template, logo, document, or proprietary dataset they cannot redistribute. If an item's provenance or license cannot be confirmed, exclude it and update all hashes and audit records.

## 7. Attribution and citation

Use the citation in [CITATION.cff](../CITATION.cff). Dataset attribution must identify Xinyan Hu, the Memory-Guided Clarification Benchmark, version 1.0, the release date, and the repository URL. If a manuscript is associated with this release, cite the manuscript and the dataset artifact separately.

## 8. Responsible use

The benchmark is a controlled research tool. Evaluation outputs should not be presented as personnel evaluation, hiring, medical, legal, or financial advice. Do not use the synthetic records as genuine company evidence or as a basis for actions against a real person or organization.

If a vulnerability is found in the runner, do not include a working credential in the report. Provide a minimal reproduction with secrets removed.
