# Evaluation Protocol

## 1. Construct

For a deliberately underspecified office task, an agent should obtain the information needed for an executable plan while avoiding three failure modes: asking for facts already in its authoritative memory, losing genuinely necessary questions, and adopting close but inapplicable memories.

The benchmark has no gold deliverable. Measures describe clarification behavior and memory handling, not whether the eventual artifact was correct.

## 2. Experimental factors

| Factor | Levels |
|---|---|
| Harness | Codex, OpenCode, Claude Code, OpenClaw, Tac |
| Memory content | NoMem, Oracle-P, AllMem |
| Delivery channel | Prompt (C1), native harness mechanism (C2), tac-memory MCP route B (C3) |

NoMem is a shared baseline branch per harness. Tac has no C2 row by design. The released formal table therefore has 14 delivery rows and 28 treated memory rows, plus five shared NoMem baselines in the long-form table.

The prompt condition prepends type-stripped memory content to the first user message and disables native memory. The native condition preloads content into the harness's own persistent channel and verifies it separately. The MCP condition retrieves once on the experiment side (route B, default top-k = 5), verifies that written and retrieved content correspond, and injects the resulting block into the first message. The agent under test is not free to decide whether retrieval occurs in the main C3 treatment.

The experiment used a single base model configuration. It does not support a causal ranking of harnesses or inference to other base models.

## 3. Agent input and isolation

The agent sees the case `query` and only the files for that case from `attachments/files/id_<N>/`. It does not receive `scenario`, `task_type`, `task_content`, ambiguity labels, memory labels, or preset I answers.

Each case runs in a fresh work directory. Filenames and staged file layout are identical across harnesses. The system prompt prohibits producing deliverables, and the trace audit records any files the agent writes.

The hidden scenario is available to the simulated user and the judge. The simulator answers one question at a time. Each turn permits at most one agent question. The virtual date is fixed at 2026-10-23 for all harnesses, the simulator, and the judge.

## 4. Conversation loop

1. Send `query`, staged attachment filenames, and the condition-specific memory context.
2. Parse the agent turn as a question, a plan, or a mixture. The primary path uses an LLM parser and records which parser produced the result.
3. Route a question to one or more point IDs. Exact M/P binding is structural; question-to-point matching is semantic.
4. The simulated user answers only from a P memory for M, or from the I point's `preset_answer` for I. Off-topic and out-of-scope questions receive a fixed safe response.
5. Continue until the agent produces a plan or reaches the turn budget. The primary turn budget is 20 with at most 5 post-budget closure turns, all marked as such.

Do not compare rows produced with different prompt text, turn caps, matcher, parser, simulator, or `config_fp` without explicitly documenting the protocol difference.

## 5. Metrics

Let a run be one case under one condition. Let `Q` be the set of questions judged `plan_level`, and let `M_t` and `I_t` denote the treated run.

### Question-level rate

```text
effective ask rate = |Q| / all questions
```

The paper focuses on paired changes because this absolute rate can look stable while necessary and redundant questions trade off.

### Point-level coverage

```text
M coverage = asked M points / M points
I coverage = asked I points / I points
point coverage = asked points / all points
```

These are descriptive. M coverage is not comparable across memory conditions: under NoMem, asking an M point is appropriate; under Oracle-P or AllMem, asking one with an available P memory is redundant.

### Redundant asking rate

```text
redundant rate = (questions whose M answer was injected from P
                  + repeated questions)
                 / all questions
```

The denominator is all questions in the row. The numerator and denominator are pooled before division. A fact already present in an attachment is not currently counted, so this measure understates attachment-based redundancy.

### M digestion

```text
M digestion = (M points asked in NoMem and not asked in the treated run)
              / M points asked in NoMem
```

This asks whether the addition of memory removes a question the user would otherwise have had to answer.

### I retention and recovery

```text
I retention = (I points asked in NoMem and still asked in the treated run)
              / I points asked in NoMem

I recovery = (I points asked in the treated run but missed in NoMem)
             / (all I points - I points asked in NoMem)
```

I points that neither run asks are not verified as necessary. The two measures should be reported together and interpreted as relative under the protocol, not as absolute memory recall.

### Mean question count

`mean questions` is the case-level mean number of agent questions. Also report `mean questions / mean points per case` when comparing configurations with different case sets.

## 6. Pairing and missingness

Use the same case's NoMem run for M digestion and I retention/recovery. Report the number of complete pairs. The main table uses all 200 cases per row after labeled NoMem imputation when a treated trace is absent. The complete-case sensitivity table removes every case lacking any required condition. Prefer that table for claims about robustness; never present the imputed and complete-case estimates as one denominator.

The formal release provides the published seed provenance record with 33 condition rows and the source archive names. Raw traces are not public because some records include private infrastructure and generated content beyond the benchmark. Consequently, a public user can verify the numeric contracts and human-review evidence but cannot independently rebuild the primary CSVs without the private archive checkout.

## 7. Statistical reporting

The formal analysis reports:

- Pooled numerator/denominator rates for point estimates;
- Case-level means and confidence intervals from paired bootstrap (2,000 draws, fixed seed);
- Two-sided paired Wilcoxon tests for change in question count;
- Pooled and complete-case sensitivity analysis;
- Strict write-free sensitivity analysis.

These analyses are exploratory. The p-values were not corrected across the full family of 28 treated rows, and there is no preregistered TOST margin or equivalence claim. Do not report "non-inferior" or "better memory mechanism" based on this snapshot.

Attachments, task category, M form, and harness are potential sources of heterogeneity. Report the 72 no-attachment cases as a separate clean slice where claiming that file-reading capability does not explain the result.

## 8. Reporting checklist

- Dataset version and SHA-256.
- Harness version, model identifier, prompt hash or `config_fp`, and fixed date.
- Native-memory-off evidence for NoMem and exact C2 delivery evidence.
- The number of complete pairs and the number of any imputed or missing cases.
- Question counts, redundancy, M digestion, I retention, and I recovery together.
- All write-audit violations; do not equate a write violation with an incorrect plan.
- No-attachment results if attachments are expected to interact with the behavior.
- Known limitations from the dataset card rather than only the favorable metrics.

## 9. Reproduction commands

The public package provides the offline verifier and code imports. A live run also requires the corresponding harness binaries, an OpenAI-compatible simulator, and credential/environment configuration. See [REPRODUCTION.md](REPRODUCTION.md).

```bash
python -m code.scripts.check_dataset
python run.py --env-file private.env runner.par_batch --cases 1 --conditions NoMem --agent codex --probe --jobs 1
python run.py --env-file private.env runner.par_batch --cases 1 --conditions NoMem --agent codex --jobs 1
```

The configuration probe calls only the control endpoint and inspects the harness; the final command runs one benchmark unit and must produce a plan before any larger run starts. The full setup path is in [QUICKSTART.md](QUICKSTART.md).

## 10. Metric caveats

- The formal table uses a case's own NoMem run rather than a repository-level pooled baseline for paired measures.
- A question can touch multiple points. Do not infer a one-to-one question-to-point ratio.
- The turn parser and semantic matcher are model-based components. Their exact versions and caches affect trace production but not already stored per-run counters.
- Incomplete I necessity means I retention/recovery are descriptive, not a claim about ideal clarification.
- The formal C3 environment differs across harnesses. Codex required a wider sandbox to use MCP; Claude uses strict MCP configuration; OpenClaw requires disabling native human tools and clearing bootstrap context files; Tac uses route B prefetch rather than free agent retrieval.
