# Memory-Guided Clarification Benchmark

A 200-case Chinese office-agent benchmark for **memory-guided clarification**. It tests whether an agent can stop re-asking facts already available in the user's prior memory (M points) while still asking for decisions that only the current user can supply (I points).

The maintained public project is https://github.com/Arthas325/MemClarifyBench-Release-v1. The frozen dataset is version 1.0; `v1.0.1` is the current release and the verified public ZIP is attached to it. The earlier [Arthas325/MemClarifyBench-Release](https://github.com/Arthas325/MemClarifyBench-Release) repository belongs to the initial publication attempt.

## Why this benchmark exists

An underspecified office request can contain two kinds of missing information:

- **M (memory-selected):** a gap that a plausible, stable prior-user memory can fill. With the relevant P memory supplied, the agent should stop asking and use it.
- **I (intention):** a gap bound to a decision the current user must make. Supplying unrelated memory should not replace the question.

The benchmark evaluates the full behavior. It is not enough to ask fewer questions: an agent that stops asking M points but also drops I points has not performed better clarification. The task set includes P memories, related but non-applicable N memories, and unrelated I-memories, with three paired conditions: NoMem, Oracle-P, and AllMem.

## Start here

- [Local project overview](docs/LOCAL_PREVIEW.html): a static, script-free HTML entry for browsing the project and links.
- [Quickstart](docs/QUICKSTART.md): install, configure, probe, run a scored pair, and inspect the record.
- [Usage and output contract](USAGE.md): the minimum input discipline, result unit, and reporting rules for a new evaluation.
- [中文快速开始](docs/QUICKSTART.zh-CN.md) and [中文文档索引](docs/zh-CN/README.md): complete Chinese setup, reproduction, results, and maintenance guidance.
- [Dataset card](docs/DATASET_CARD.md): composition, fields, provenance, audit scope, and known limitations.
- [Evaluation protocol](docs/EVALUATION_PROTOCOL.md): conditions, prompts, pairing, metrics, and reporting rules.
- [Reproduction guide](docs/REPRODUCTION.md): offline checks, a one-case live probe, full runs, and formal-table boundaries.
- [Results summary](docs/RESULTS.md): the formal table and the evidence that is and is not included.
- [Security and licensing](docs/SECURITY_AND_LICENSING.md): credentials, private trace policy, and licenses.
- [Release record](docs/RELEASE_RECORD.md): verification environment, results, and evidence scope.
- [Changelog](CHANGELOG.md) and [maintainer guide](CONTRIBUTING.md): version policy, change boundaries, and the release checklist.

## Package layout

```text
data/
  dataset.csv                 Frozen 200-case benchmark (UTF-8 BOM + CRLF)
  dataset_guide_zh.md         Construction guide and field-level semantics (Chinese)
  attachment_index/           Case-to-file index, no answer material
attachments/files/id_<N>/    321 synthetic office files for 128 cases
code/
  runner/                     Harness adapters, execution, and question/judging chain
  scripts/check_dataset.py    Dataset and attachment structural checks
  scripts/build_master_analysis.py
  verify_release.py           Offline package verification
  tests/                      Offline contract tests
requirements-live.txt         Dependencies for live runs and C3 MCP
results/formal/               Seven formal result CSVs and seed provenance
audit/human_review/           40-case human review report, records, and metrics
reproduction/                 Reproduction logs; generated outputs stay out of formal/
```

## Quick verification

No model API key or external service is needed. From the repository root:

```bash
python verify_release.py
python -B -m code.scripts.check_dataset
python -B -m unittest discover -s code/tests -v
python -B run.py runner.par_batch --cases 1 --conditions NoMem --agent codex --check --jobs 1
```

The fourth command only prints the configuration fingerprint and planned unit count; it does not call a model. GitHub publishing and release instructions are in [GITHUB_PUBLISHING.md](docs/GITHUB_PUBLISHING.md).

For a live run, install `requirements-live.txt`, configure the control endpoint and one harness, then run the configuration probe before a benchmark unit. See [Quickstart](docs/QUICKSTART.md). The repository never auto-loads `.env`; use the process environment or `python run.py --env-file private.env ...`. Keep run output outside the Git tree with `EXP_ROOT` and `EXP_CACHE_DIR`.

The formal results are the files in `results/formal/`. A rerun of the analysis script defaults to writing under `reproduction/generated/actual/` because raw model traces are intentionally not distributed. See [Reproduction guide](docs/REPRODUCTION.md) before attempting a live rerun.

## Benchmark at a glance

| Item | Value |
|---|---:|
| Cases | 200 |
| Ambiguity points | 1,023 (M 360 / I 663) |
| Memory records | 1,152 (P 360 / N 394 / I 398) |
| Cases with attachments | 128 |
| Attachment files | 321 |
| Task categories | 7 first-level / 31 second-level |
| Human-reviewed subset | 40 cases (targeted, not random) |

The dataset is synthetic and intended for relative comparisons under a fixed protocol. It is not a sample of real-user clarification behavior.

## What the release contains

The public tree is maintained; the reviewed raw evidence is not. It includes the frozen evaluation data, synthetic attachments, the live-run code path, seven formal result tables, a 40-case human audit, and provenance identities. It excludes private raw model traces, historical run caches, internal source mappings, and deployment credentials.

The formal table is evidence from one recorded run per observed cell, not a new leaderboard. It includes 33 condition rows and 1,510 formal selection cells; 19 treatment cells use harness-local NoMem substitution and are disclosed in [Results Summary](docs/RESULTS.md). A reviewer-only package additionally preserves trace-level evidence, router calibration, and fixed-subset repetition results. Public integrity checks therefore verify data, attachment, table-shape, binding, human-review, and manifest contracts; they do not pretend to rebuild the formal table from withheld traces.

## Reproduce a new evaluation

Use the quickstart and output contract to run a new harness or model. A changed model, harness version, sandbox, or delivery path is a new evaluation. Preserve its configuration fingerprint and trace evidence, report it separately, and keep it out of `results/formal/` unless you deliberately create a new benchmark release. The public code supports live execution; reproducing exact original model outputs would require the original service and harness state, which is not public.

## Citation

Use [CITATION.cff](CITATION.cff). Cite the associated manuscript separately when it becomes available; the CFF intentionally does not invent an unpublished manuscript title.

## License

Dataset content and synthetic attachments are released under CC BY 4.0. Software is released under the MIT License. See [SECURITY_AND_LICENSING.md](docs/SECURITY_AND_LICENSING.md) for the exact scope.
