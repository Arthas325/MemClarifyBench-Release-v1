# Results Summary

The formal result CSVs in `results/formal/` are the authoritative numeric output for this release. This note highlights the main table and its limits; it does not replace the manuscript or the full Chinese analysis file.

## 1. Formal table

Rates are pooled counts within each condition; mean question count is the case-level mean. `Q` denotes mean questions per case, `Eff.` effective question rate, `Red.` redundant question rate, `M-dig.` M digestion, `I-hold` I retention, and `I-rec.` I recovery.

| Harness | Channel | NoMem Q | NoMem Eff. | NoMem Red. | Oracle-P Q | Oracle-P Red. | Oracle-P M-dig. | Oracle-P I-hold | Oracle-P I-rec. | AllMem Q | AllMem Red. | AllMem M-dig. | AllMem I-hold | AllMem I-rec. |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Codex | Prompt | 10.89 | 57.48% | 1.29% | 9.945 | 21.92% | 27.27% | 76.59% | 36.32% | 8.6475 | 23.42% | 22.91% | 74.09% | 29.60% |
| Codex | Native | 10.89 | 57.48% | 1.29% | 9.645 | 25.30% | 19.27% | 77.50% | 33.63% | 10.2775 | 23.89% | 13.82% | 79.55% | 36.77% |
| Codex | MCP | 10.89 | 57.48% | 1.29% | 7.585 | 20.63% | 35.27% | 72.73% | 35.87% | 8.0675 | 23.50% | 26.91% | 70.68% | 30.94% |
| OpenCode | Prompt | 7.30 | 61.71% | 0.27% | 6.81 | 22.76% | 32.14% | 68.18% | 32.96% | 8.22 | 22.87% | 24.60% | 73.99% | 38.95% |
| OpenCode | Native | 7.30 | 61.71% | 0.27% | 8.05 | 19.32% | 15.87% | 80.30% | 30.34% | 8.2125 | 22.82% | 11.51% | 76.26% | 35.21% |
| OpenCode | MCP | 7.30 | 61.71% | 0.27% | 6.80 | 19.78% | 34.52% | 66.67% | 32.21% | 6.41 | 24.12% | 33.73% | 59.34% | 28.46% |
| Claude | Prompt | 7.13 | 63.02% | 0.28% | 6.03 | 16.76% | 49.19% | 74.06% | 32.44% | 5.85 | 17.52% | 47.56% | 76.56% | 27.48% |
| Claude | Native | 7.13 | 63.02% | 0.28% | 6.0075 | 18.07% | 47.15% | 76.31% | 32.44% | 6.35 | 18.68% | 45.12% | 72.82% | 32.82% |
| Claude | MCP | 7.13 | 63.02% | 0.28% | 5.30 | 15.19% | 54.47% | 71.57% | 31.30% | 5.21 | 16.62% | 55.69% | 70.32% | 32.82% |
| OpenClaw | Prompt | 5.37 | 68.16% | 0.37% | 4.75 | 20.32% | 45.93% | 65.07% | 35.07% | 4.58 | 25.00% | 33.74% | 65.60% | 29.17% |
| OpenClaw | Native | 5.37 | 68.16% | 0.37% | 5.07 | 25.15% | 30.08% | 65.33% | 36.46% | 5.01 | 28.24% | 26.42% | 64.80% | 30.21% |
| OpenClaw | MCP | 5.37 | 68.16% | 0.37% | 4.83 | 19.88% | 50.41% | 61.60% | 33.33% | 4.96 | 22.88% | 36.99% | 64.80% | 32.29% |
| Tac | Prompt | 5.08 | 65.85% | 0.39% | 4.13 | 17.68% | 59.05% | 68.47% | 28.79% | 4.25 | 16.12% | 60.48% | 66.97% | 32.73% |
| Tac | MCP | 5.08 | 65.85% | 0.39% | 4.28 | 16.61% | 58.57% | 63.96% | 31.21% | 4.3375 | 18.34% | 52.86% | 67.27% | 33.03% |

The exact table, including effective rates for treated conditions and original counts, is [主表_宽表.csv](../results/formal/主表_宽表.csv). See [主表_按行.csv](../results/formal/主表_按行.csv) for numerators, denominators, observation counts, and imputation counts.

## 2. What the released numbers support

1. Across all five harnesses, adding P memory is associated with at least some reduction in questions about M points, but the reduction is far below complete: formal M digestion ranges from 11.5% to 60.5%.
2. Every treated row has a higher redundancy rate than its harness's NoMem baseline. The formal treated rows range from 14.06% to 28.24%. This means memory often changes a fresh question into a confirmation or a re-ask rather than eliminating the topic.
3. I points show both loss and recovery relative to NoMem. Formal I retention is 59.3%-80.3%, and I recovery is 27.5%-38.9%. Report both directions.
4. Delivery channel effects are heterogeneous. For example, Codex and Claude MCP rows ask fewer questions than their prompt counterparts in their respective paired comparisons, while OpenClaw and Tac do not show a consistent channel advantage.
5. There is no single winning channel or harness. The environment and tool surfaces differ across rows, especially for Codex MCP (wider sandbox), OpenClaw (native tools disabled), and Tac (fixed route-B prefetch).

## 3. Paired evidence

The formal analysis also includes 28 paired question-count comparisons. For example, Codex MCP Oracle-P changes mean question count by -3.31 relative to its NoMem baseline across all pairs; Claude MCP AllMem changes it by -1.92. OpenCode native Oracle-P is the clearest opposite direction at +0.75. These are exploratory two-sided Wilcoxon results without multiple-comparison correction and must not be repackaged as a universal mechanism ranking.

See [主表_配对.csv](../results/formal/主表_配对.csv), [注入方式配对.csv](../results/formal/注入方式配对.csv), and [率指标_case_bootstrap.csv](../results/formal/率指标_case_bootstrap.csv).

For the complete-case sensitivity, OpenCode native is the most affected row: Oracle-P has 152 paired cases and AllMem has 166. Use the complete-case values rather than claiming robustness for the 200-case imputed values. The formal analyses are explained in [analysis_zh.md](../results/formal/analysis_zh.md).

## 4. What the release does not support

The data do not support these claims:

- "Tac or OpenClaw is intrinsically the best harness."
- "Our MCP memory mechanism is superior or non-inferior to prompt/native memory."
- "Memory makes agents ask fewer questions overall."
- "A final artifact would be correct" (no gold deliverables were scored).
- "The benchmark measures real user prevalence" (it is synthetic and single-domain).
- "The dataset has no missing ambiguity points" (the 40-case audit finds 114/118 human points accommodated, with four new candidates).

## 5. Evidence boundary

The release contains all seven formal CSVs, the 40-case human review, and a publication-safe seed provenance record. It does **not** contain the human router calibration, the Codex three-repeat reliability package, raw per-case model traces, or secret deployment configuration. The seed provenance file retains archive identities and condition rows but strips raw trace selections.

Independent numeric regeneration of the formal CSVs requires the private trace checkout and the opt-in environment variable described in [REPRODUCTION.md](REPRODUCTION.md). New live runs are created through the configuration and scoring sequence in [QUICKSTART.md](QUICKSTART.md). Public verification proves the package's data, table shapes, binding counts, audit evidence, and manifests; it does not pretend that the private trace selection can be reconstructed from public files.
