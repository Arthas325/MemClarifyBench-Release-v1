# Quickstart

This guide takes a new user from a clean clone to a scored, reproducible live run. The fully annotated setup, Windows commands, failure diagnosis, and C3 details are in the [Chinese quickstart](QUICKSTART.zh-CN.md).

The published `v1.0.0` tag remains the initial frozen archive. The planned `v1.0.1` maintenance release adds the runnable live path, bilingual documentation, and stricter integrity checks while retaining the same dataset bytes. See the [release record](RELEASE_RECORD.md) before citing a repository snapshot.

## 1. Check the package locally

```bash
python --version
python verify_release.py
python -m code.scripts.check_dataset
python -m unittest discover -s code/tests -v
python run.py runner.par_batch --cases 1 --conditions NoMem --agent codex --check --jobs 1
```

Use Python 3.12 or 3.13. These four commands require no API key or model call. For live runs:

```bash
python -m pip install -r requirements-live.txt
```

## 2. Configure the simulator and Codex

The simulator, question router, turn parser, matcher, and round judge use one OpenAI-compatible Chat Completions endpoint. `EXP_SIM_BASE_URL` is the **complete** endpoint.

```text
EXP_SIM_BASE_URL=https://provider.example/v1/chat/completions
EXP_SIM_MODEL=control-model-id
EXP_SIM_API_KEY=control-key
```

For the agent under test, either use the provider already configured in `~/.codex/config.toml`, or set the environment-only provider below. A Responses-compatible endpoint is expected by default.

```text
EXP_CODEX_JS=/absolute/path/to/node_modules/@openai/codex/bin/codex.js
EXP_CODEX_MODEL=agent-model-id
EXP_CODEX_PROVIDER=repro
EXP_CODEX_BASE_URL=https://provider.example/v1
EXP_CODEX_API_KEY_ENV=EXP_CODEX_API_KEY
EXP_CODEX_API_KEY=agent-key
```

Keep keys in a secret manager or an untracked file. `--env-file` is explicit; the runner never auto-loads a `.env`.

## 3. Prove the configuration

```bash
python run.py --env-file private.env runner.par_batch --cases 1 --conditions NoMem --agent codex --probe --jobs 1
```

The probe is intentionally limited to `NoMem`; asking for a treated row would also reserve a priced experimental unit. It calls the simulator once and checks the CLI, version, model, provider, and credential wiring. It does not call the agent under test or consume a benchmark trace.

To additionally prove that the CLI can read the attachment's exact bytes:

```text
EXP_ATTACHMENT_LIVE_CHECK=1
```

Then run the same probe. Treat this as a required installation check for a new harness version, because a harness that cannot read the synthetic files produces attachment-free data under an otherwise valid row label.

## 4. Run the first treated pair

Use a clean, ignored output directory. An absolute path is safest:

```text
EXP_ROOT=/absolute/path/to/memclarify-runs
EXP_CACHE_DIR=/absolute/path/to/memclarify-runs/cache
```

```bash
python run.py --env-file private.env runner.par_batch --cases 1 --conditions NoMem,Oracle-P --agent codex --injection prompt --jobs 1 --tag quickstart
```

A valid pair must print `plan produced: 2/2`. The `runstore -> ...` line identifies the archived bundle. Each plan is parsed by the control model; coverage is attached to the trace and the case bundle contains the full question/answer transcript.

## 5. Score and inspect

```bash
python run.py --env-file private.env runner.evaluate_traces --traces "/absolute/path/to/memclarify-runs/runs/*.json" --name quickstart_scores
```

The command writes `quickstart_scores.json` and `quickstart_scores_aggregate.json` under `$EXP_ROOT/scores`. Case 1 has one M point. An `Oracle-P` trace's `M_coverage` is **not** a success criterion: valid M behavior is to use the P memory without asking. The final plan should contain the P recipient and address; asking about it makes that question `REDUNDANT`. Under `NoMem`, asking the same point is not redundant.

For a larger run, inspect all of the following before comparing rows:

- Run name, model, harness version, delivery channel, and `config_fp`.
- Number of plans produced, malformed/empty turns, and rule fallbacks.
- Attachment staging and `wrote_files`.
- `mcp_delivery.verified` and mount evidence for every C3 unit.

Do not put two `config_fp` values, different simulator models, or different virtual dates in one result table.

## 6. Harness notes

| Harness | Agent configuration | First choice |
|---|---|---|
| Codex | `EXP_CODEX_*`, or configured `~/.codex/config.toml` | Use the quickstart above. |
| Claude Code | Installed CLI and valid `~/.claude/settings.json` credentials/route | Set `EXP_CLAUDE_EXE` if it is not on PATH. |
| OpenCode | `EXP_OPENCODE_EXE`, `EXP_OPENCODE_MODEL=provider/model`, provider config | Confirm the provider before a batch. |
| OpenClaw | `EXP_OPENCLAW_MJS`, model and provider config | Start with one case and one job. |
| Tac | WebSocket server, model gateway, model and route key | No native C2 row; use prompt or MCP. |

C3 also needs `TAC_MEMORY_BASE` and `TAC_MEMORY_TOKEN`; see the [Chinese quickstart](QUICKSTART.zh-CN.md#7-mcp-c3-记忆通道). `NoMem` is invalid with `--injection mcp`. These constraints are checked at startup rather than after an expensive first model turn.

The formal table came from one base-model configuration. A new harness/model run is a new evaluation, not a recreation of the published row. Report it separately and preserve the settings above.

## 7. Troubleshooting and scope

| Symptom | Check first |
|---|---|
| `verify_release.py` reports a manifest mismatch | Use a clean checkout of the cited tag; do not regenerate manifests while investigating. |
| A live probe fails before a model call | Confirm the endpoint, model ID, executable path, and environment-file spelling. Do not paste a key into an issue. |
| The agent produces plans but reads no attachment | Rerun the probe with `EXP_ATTACHMENT_LIVE_CHECK=1`; inspect staging and `wrote_files`. |
| A new run has a different `config_fp` | Treat it as a separate result; never merge it into `results/formal/`. |
| Reviewing the formal result traceability | Public provenance identifies source archives but intentionally omits raw traces. The controlled reviewer package contains the trace-level evidence. |

The benchmark evaluates clarification behavior under recorded harness configurations and conditions. It is not a ranking of products or models, a measure of final-document quality, or a sample of real-user prevalence.
