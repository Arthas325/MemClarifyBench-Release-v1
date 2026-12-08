# Usage and Output Contract

This page describes how to use the benchmark as an evaluation set rather than as a collection of prompts. The [evaluation protocol](docs/EVALUATION_PROTOCOL.md) defines the full conditions and metrics; this page is the working checklist.

## 1. Inputs visible to the evaluated agent

For case `id`, provide:

- `query`;
- the files listed for that case under `attachments/files/id_<id>/`, if any;
- under `Oracle-P`, only that case's P-memory `content`;
- under `AllMem`, that case's P-, N-, and I-memory `content` in a case-seeded order.

Do not provide `scenario`, `task_type`, `task_content`, `ambiguity_details`, point IDs, memory IDs, or memory type labels. Do not reveal `preset_answer`.

The agent should ask clarification questions before producing an executable plan. The evaluation is about which gaps it asks about, not whether it can generate an artifact from a deliberately incomplete brief.

## 2. Recorded unit

One result unit is:

```text
benchmark version × harness × harness version × delivery channel × memory condition × case × repetition
```

At minimum record:

- dataset SHA-256;
- case ID and memory condition;
- harness name and version;
- control-model endpoint and model version;
- delivery channel and configuration fingerprint;
- staged attachment names and hashes;
- every user/agent turn and every routed question;
- final plan text or an explicit termination reason;
- scored point coverage, questions, file-write audit, and any fallback.

Never fill a missing unit with another case, another condition, or a later model run. Record the missing unit explicitly.

## 3. Output metrics

The rate metrics use pooled numerators and denominators within one condition:

- **Effective-question rate**: plan-level questions / all agent questions.
- **Redundant-question rate**: questions covered by injected P or repeated from prior questions / all agent questions.
- **M digestion**: P-bound M points asked under NoMem and not re-asked under treatment / M points asked under NoMem.
- **I retention**: I points asked under NoMem and still asked under treatment / I points asked under NoMem.
- **I recovery**: I points not asked under NoMem and newly asked under treatment / I points not asked under NoMem.

Never compare a conditional point-level rate with a per-case rate as if they used the same denominator. `I recovery` is specifically conditional on the NoMem miss set.

## 4. Reporting a new evaluation

Report each configuration in a table row. Keep NoMem paired to the same cases and the same harness configuration. If running a new harness or model version, do not relabel it as an original formal row. Publish the result unit, prompts, configuration fingerprints, trace hashes, and deviations.

An acceptable report contains:

1. datasets and conditions used;
2. a paired comparison, not only separate condition averages;
3. count numerators and denominators alongside each percentage;
4. missing-unit and tool-failure accounting;
5. limitations of the benchmark and evaluated harness.

## 5. Applying the benchmark in your own product work

Use the task set to inspect clarification behavior in a controlled evaluation harness. The public attachments and data are synthetic. Applying the protocol to a private domain requires new cases, independent review, and a new benchmark version. Do not use synthetic results to infer how real employees work or to rank individual people.

## 6. What not to do

- Do not use the hidden scenario or point labels in the prompt.
- Do not ask a model to score its own hidden labels when those labels can also leak into its context.
- Do not count attachment-covered answers as `redundant_rate`: this release reports only injected-memory and repeated-question redundancy.
- Do not claim that fewer questions are always better; the benchmark also tracks missed I points.
- Do not call a fixed used subset a held-out test set.
