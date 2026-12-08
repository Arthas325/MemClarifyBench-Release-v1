# Dataset Card

## 1. Summary

The benchmark contains 200 synthetic office tasks with deliberately underspecified requests. Each case supplies a short `query`, optional synthetic attachments, a hidden `scenario`, both memory-covered points (M) and current-intent points (I), and a P/N/I memory pool.

The benchmark measures whether an agent can ask for information that is still necessary while using authoritative prior memory to avoid re-asking information that is already settled. It does **not** provide gold task deliverables and does not measure final artifact quality.

| Property | Value |
|---|---|
| Version | 1.0 |
| Language | Chinese |
| Cases | 200, IDs 1-200 |
| Points | 1,023 (M 360; I 663) |
| Points per case | 3-8 (mean 5.12) |
| Memories | 1,152 (P 360; N 394; I 398) |
| M forms | rule 231; project 56; preference 50; people 23 |
| Attachment cases | 128 (321 files) |
| No-attachment cases | 72 |
| Fixed virtual date | 2026-10-23 |
| Dataset SHA-256 | `624a9464928859b67df45997a833eeee0bf7537673c37ccfd4741b3342eab9e0` |

All 200 cases contain both M and I points. There is no pure-M or pure-I case.

## 2. Composition

The 7 first-level task types cover document editing, data analysis, technical work, meetings and coordination, content creation, information synthesis, and project execution. There are 31 second-level task types. The Python release verifies the counts above and the 128-case attachment index.

The attachments are synthetic `.docx`, `.xlsx`, `.csv`, `.txt`, `.pdf`, `.pptx`, `.md`, and `.yaml` files. They contain business materials, not answers to the ambiguity points. The package includes an explicit leak guard in `code/scripts/check_dataset.py`. Run it as `python -m code.scripts.check_dataset` from the repository root.

## 3. Field contract

`data/dataset.csv` has eight columns and a fixed byte encoding (UTF-8 BOM and CRLF):

| Field | Meaning | Visible to the agent under test? |
|---|---|---|
| `id` | Case identifier | Indexed only |
| `query` | Short, underspecified user request | Yes |
| `scenario` | Hidden user and organizational context | No |
| `task_type` | First-level category | Metadata |
| `task_content` | Second-level category | Metadata |
| `ambiguity_details` | JSON list of M and I points | Used only for scoring and simulated answers |
| `attachment_requirement` | Specification for generated attachments | Review material |
| `memory` | JSON list of P, N, and I records | Only `content`, selected by condition |

An M point has a `memory_form` and no `preset_answer`. Its `point_id` is equal to the `memory_id` and `point_id` of exactly one P memory. An I point has a `preset_answer`, no `memory_form`, and no P binding. N and I memories have `point_id: null`.

The terms are deliberately separate: M/I in `ambiguity_details` is a **construction group**, while P/N/I in `memory` is a **relation between a historical record and the current task**.

## 4. Example

Case 1 is a request to summarize a weekly work log for a manager:

- Query: `帮我把附件中本周详细工作内容，总结润色一下，我要发邮件汇报给领导`
- M example: the recipient's identity and address, answered by one P memory.
- I examples: style and length, draft versus send, and which work items to emphasize, each with a current intent answer.

The full case, fixed simulator answers, and all attachments are in the release. Do not expose `scenario`, point labels, P/N/I labels, or `preset_answer` to the agent under test.

## 5. Construction and provenance

The data card `data/dataset_guide_zh.md` documents the intended five-stage pipeline: source scenario selection, generation of queries and attachment specifications, generation of candidate ambiguity points followed by M selection, construction of P and I answers plus N/I memories, and human review after initial runs.

The available evidence does **not** support claiming that every stage has a complete machine-readable construction log. The released snapshot preserves the frozen CSV, attachments, index, fixed point-level answers, and review records. Missing raw candidate pools and some generation intermediates must be reported as provenance limitations, not reconstructed after the fact.

The 40-case human review covers 198 dataset points and 118 independently written human points. It reports:

| Check | Result |
|---|---:|
| Dataset points found by human points | 152 / 198 (76.8%) |
| Human points accommodated by dataset points | 114 / 118 (96.6%) |
| M-P pairs passing human relevance and value coverage | 60 / 61 (98.4%) |

This is a targeted audit subset, not a probability sample of the 200 cases and not an independent duplicate annotation study. No Cohen's kappa for M/I relabeling is reported or claimed. Read the [human review report](../audit/human_review/Human_Review_Report.docx) for design and scope.

## 6. Recommended use

The complete live-run setup and scoring sequence is in [QUICKSTART.md](QUICKSTART.md); field-level Chinese semantics and construction details are in [data/dataset_guide_zh.md](../data/dataset_guide_zh.md).

Use the benchmark for within-case comparisons among memory conditions and harness configurations under one fixed protocol. Report absolute and paired metrics separately. Pair each treated case with the same case's NoMem run and state the exact number of complete pairs.

Potential uses include evaluating clarification behavior, robustness to misleading memories, and the effect of memory delivery channels. The benchmark is not suitable for claiming general office productivity, final artifact quality, or universal model rankings.

## 7. Known limitations

1. The cases are synthetic and single-domain; they do not establish real-user prevalence.
2. M is a construction group, not an exhaustive semantic classifier. M and I may be topically similar.
3. Fifty-nine of the 40-case review set's 61 M-P pairs fully passed; one was partial. Do not generalize this rate to all 200 cases.
4. 152/198 is coverage of the **existing** points in the reviewed subset, not recall against a theoretical complete ambiguity set.
5. Of the 360 M points, 231 are classified as `rule`. The audit subset covers every M form but is not a random sample from all 200 cases, so subgroup quality rates are not inferred from it.
6. Attachment reading ability can be confounded with clarification behavior. Report no-attachment cases separately when possible.
7. The simulator is an LLM constrained by fixed reference material. It is not a human participant.
8. The 200 cases have been used during development and are not an untouched held-out test set.
9. `redundant_rate` does not detect answers already present in attachments, so it is a lower-bound-style measure under the stated protocol.
10. The benchmark supplies either zero memory or an explicitly constructed memory pool; retrieval quality at production scale is outside the main design.

## 8. Privacy and ethics

Names, organizations, email addresses, and records are synthetic or clearly illustrative. The attachments were produced as evaluation fixtures rather than collected from real users. Reviewers should still treat generated business documents as untrusted test data and inspect them without executing embedded macros or code.

The dataset has no human-subject responses. No demographic or sensitive personal data is intentionally included. If a future contributor adds material derived from a real workplace, that contribution must include consent and redaction evidence before inclusion.

## 9. Licensing

The dataset and synthetic attachments use CC BY 4.0. Code uses MIT. See [Security and licensing](SECURITY_AND_LICENSING.md) for the precise scope and attribution terms.

## 10. Maintenance

Changes to `dataset.csv`, point bindings, attachment files, or memory text require a new version, new hashes, rerun of `code/scripts/check_dataset.py`, and an updated human-review statement where relevant. Never replace the frozen v1.0 files in place.
