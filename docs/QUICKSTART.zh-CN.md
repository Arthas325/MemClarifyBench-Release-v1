# 快速开始

本文给出一条从全新克隆到得到可复查结果的完整路径。目标是跑通 **Codex × NoMem / Oracle-P × prompt 注入**，确认数据、附件、被测 Agent、控制模型和评分链路都正常，再扩展到其他 harness 或 C3。

正式结果对应的是固定的历史 harness、模型和 prompt，不是“任何模型都能得到相同数字”。在更换模型或 harness 后，应把结果作为新的评测，不能把它写成对原表的复现。

## 1. 准备环境

需要：

- Python 3.12 或 3.13；
- Git；
- Node.js（运行 Codex CLI 需要）；
- Codex CLI，或仓库支持的其他 CLI harness；
- 一个提供 **Chat Completions** 的控制模型账户。该模型负责模拟用户、路由问题、判断“提问还是计划”、匹配模糊点和轮级评分；
- 被测 Agent 自身的模型账户和配置。

先执行无需凭据的包检查：

```bash
git clone --branch v1.0.1 https://github.com/Arthas325/MemClarifyBench-Release-v1.git
cd MemClarifyBench-Release-v1

python verify_release.py
python -m code.scripts.check_dataset
python -m unittest discover -s code/tests -v
python run.py runner.par_batch --cases 1 --conditions NoMem --agent codex --check --jobs 1
```

Windows PowerShell 中，`python` 可改为 `py -3.12`。全部通过后再安装在线运行需要的两个依赖：

```bash
python -m pip install -r requirements-live.txt
```

离线校验只需要标准库。`requirements-analysis.txt` 是正式表格分析依赖，不是 quickstart 的必需项。

## 2. 配置控制模型

控制模型使用 OpenAI-compatible Chat Completions 接口。**`EXP_SIM_BASE_URL` 必须写到 `/chat/completions` 的最后一级**；程序不会自动补这个路径。

```text
EXP_SIM_BASE_URL=https://your-provider.example/v1/chat/completions
EXP_SIM_MODEL=your-control-model
EXP_SIM_API_KEY=your-control-key
```

三项都必填。模型必须返回正常文本和 JSON；不要求工具调用能力。

## 3. 配置被测 Agent

### Codex：使用已有配置

如果 `~/.codex/config.toml` 已配置可用的模型 provider 和认证，只需指定模型与 JavaScript 入口：

```text
EXP_CODEX_JS=/absolute/path/to/node_modules/@openai/codex/bin/codex.js
EXP_CODEX_MODEL=your-agent-model
```

`EXP_CODEX_JS` 应指向真实的 `codex.js`，不是 `codex.cmd` / `codex.ps1`。Node 必须在 `PATH` 上。

### Codex：只使用环境变量配置 provider

不想修改用户 `~/.codex/config.toml` 时，用下面的方式独立配置。`EXP_CODEX_API_KEY_ENV` 是变量名，不是 key 的值：

```text
EXP_CODEX_JS=/absolute/path/to/node_modules/@openai/codex/bin/codex.js
EXP_CODEX_MODEL=your-agent-model
EXP_CODEX_PROVIDER=repro
EXP_CODEX_BASE_URL=https://your-provider.example/v1
EXP_CODEX_API_KEY_ENV=EXP_CODEX_API_KEY
EXP_CODEX_WIRE_API=responses
EXP_CODEX_API_KEY=your-agent-key
```

`EXP_CODEX_BASE_URL` 是 provider 根地址，不能写成完整的 `/chat/completions`。`EXP_CODEX_WIRE_API` 与 provider 能力匹配，常见取值为 `responses` 或 `chat`。使用这组变量时，运行器会用隔离的 provider 配置启动 Codex，避免用户的另一个 provider 遮蔽它。

### Claude Code、OpenCode、OpenClaw、Tac

| Harness | 最少需要 | 说明 |
|---|---|---|
| Claude Code | `EXP_CLAUDE_EXE`；可用认证 | 默认从 `~/.claude/settings.json` 读取凭据/路由配置；不在 PATH 上时显式设置可执行文件。 |
| OpenCode | `EXP_OPENCODE_EXE`、`EXP_OPENCODE_MODEL=provider/model`、provider 配置 | 模型名必须是“provider/model”。 |
| OpenClaw | `EXP_OPENCLAW_MJS`、`EXP_OPENCLAW_MODEL`、provider 配置 | 入口通常是 `node_modules/openclaw/openclaw.mjs`。 |
| Tac | `EXP_TAC_WS`、`EXP_TAC_GATEWAY`、`EXP_TAC_MODEL`、路由 key | 需要运行中的 Tac WebSocket server；Tac 没有 native C2 行。 |

这些 harness 的沙箱、凭据路径和并发行为不同。做正式比较时要记录 harness 版本、模型标识、权限模式和 `config_fp`，不要把这些差异藏在同一个汇总数字里。

## 4. 把配置放在私有环境文件

可复制 [`.env.example`](../.env.example) 的变量名到一个 **Git 忽略**的私有文件，例如仓库外的 `private.env`。仓库不会自动读取 `.env`；必须用 `--env-file` 显式加载：

```bash
python run.py --env-file /absolute/path/to/private.env runner.par_batch --cases 1 --conditions NoMem --agent codex --probe --jobs 1
```

已有进程环境变量优先。不要把真实 key 写入代码、Markdown、Git 配置或提交历史。

Windows PowerShell 也可以用当前进程变量：

```powershell
$env:EXP_SIM_BASE_URL = "https://your-provider.example/v1/chat/completions"
$env:EXP_SIM_MODEL = "your-control-model"
$env:EXP_SIM_API_KEY = "your-control-key"
$env:EXP_CODEX_JS = "C:\path\to\node_modules\@openai\codex\bin\codex.js"
$env:EXP_CODEX_MODEL = "your-agent-model"
```

## 5. 先做配置预检

```bash
python run.py --env-file /absolute/path/to/private.env runner.par_batch --cases 1 --conditions NoMem --agent codex --probe --jobs 1
```

预检会：

1. 调用控制端点一次，确认能返回 `READY`；
2. 检查 harness 可执行入口和版本；
3. 检查模型与 provider 配置；
4. 检查环境变量中的 key 是否能传给孩子进程；
5. 不运行任何 benchmark case，不写入结果记录。

`--probe` 只接受 `--conditions NoMem`。若选择处理条件，程序会拒绝，以免把“配置检查”误当成已占用的有价实验单元。

输出应有：

```text
[PASS] control endpoint: ...
[PASS] Codex CLI: ...
[PASS] Codex version: codex-cli ...
configuration preflight: PASS (no case was run)
```

新安装或升级 harness 后，建议再做一次 **附件实读** 检查：

```text
EXP_ATTACHMENT_LIVE_CHECK=1
```

然后重跑同一条 `--probe`。它会额外让 harness 读取 case 1 的文本附件。这个检查会调用一次被测 Agent 模型；默认关闭，因为普通的配置预检不应产生 Agent 调用。

## 6. 运行第一条有记忆对照

先为运行痕迹指定一个仓库外的目录，避免输出污染 Git 工作区：

```text
EXP_ROOT=/absolute/path/to/memclarify-runs
EXP_CACHE_DIR=/absolute/path/to/memclarify-runs/cache
```

Windows PowerShell：

```powershell
$env:EXP_ROOT = "C:\absolute\path\to\memclarify-runs"
$env:EXP_CACHE_DIR = "C:\absolute\path\to\memclarify-runs\cache"
```

跑 case 1 的两个条件：

```bash
python run.py --env-file /absolute/path/to/private.env runner.par_batch --cases 1 --conditions NoMem,Oracle-P --agent codex --injection prompt --jobs 1 --tag quickstart
```

合法的最小结果应出现：

```text
simulator preflight: model=... answered 'READY'
turn triage: LLM ...
DONE 2 units ...
plan produced: 2/2
summary -> .../batches/par_..._quickstart.json
runstore -> .../runstore/quickstart_...
```

每次 run 会保存原始用户输入、Agent 每轮输出、模拟用户回答、路由结果、匹配结果、最终计划和指标。结果目录中的 `runstore/<run_id>/cases/case_001.json` 是可直接复查的 case bundle。

“两个条件都产出计划”是 quickstart 的门槛，不代表重复问答或指标是对称的。一次正式发布前的终验使用 case 2 的双条件运行：NoMem 走了 6 轮、Oracle-P 走了 2 轮，二者都产出计划，且能对保存的 trace 重新评分。正式比较应看更多 case 的聚合指标，而不是单 case 的轮数。

### 重新评分本次 quickstart

```bash
python run.py --env-file /absolute/path/to/private.env runner.evaluate_traces --traces "/absolute/path/to/memclarify-runs/runs/*.json" --name quickstart_scores
```

`$EXP_ROOT/scores/quickstart_scores.json` 保存逐 case 评分，`quickstart_scores_aggregate.json` 保存按条件汇总的指标。应先检查这两个文件，再扩大 case 数。

### 发布前实测

在 Windows、Python 3.12.3、Codex CLI 0.166.0 上，用发布时的控制模型执行同一条双条件 quickstart，两个单元均得到计划。Oracle-P 的最终计划使用了 P 记忆中的收件人及邮箱；该 M 点没有再次询问。NoMem 的覆盖统计出现差异是合理的：Oracle-P 中 `M_coverage=0` 表示已消化该点，NoMem 中覆盖非零表示该点确实需要问。相同双条件流程另行在 case 2 的最终发布快照上通过：两个单元均产出计划，且都能通过 `runner.evaluate_traces` 重新评分。这些都只是链路验收结果，**不是论文主表数字**，也不代表模型总体能力或条件优劣。

## 7. MCP（C3）记忆通道

C3 需要额外的记忆服务：

```text
TAC_MEMORY_BASE=https://your-memory-service.example
TAC_MEMORY_TOKEN=your-memory-token
TAC_MEMORY_AGENT_ID=omnimemeval
```

C3 的 route B 会先写入该 case 的记忆，在实验侧检索一次并校验写回内容，再把检索块交给 Agent；Agent 不需要自行决定是否检索。先从只读预览开始：

```bash
python run.py --env-file /absolute/path/to/private.env runner.par_batch --cases 1 --conditions Oracle-P --agent codex --injection mcp --check --jobs 1
```

`--check` 只检查依赖、生成 MCP 启动配置，并从无关工作目录实际启动 MCP server，确认 `initialize` 和 `tools/list`；不会访问远程记忆服务或调用 Agent。随后执行第一条真实 C3：

```bash
python run.py --env-file /absolute/path/to/private.env runner.par_batch --cases 1 --conditions Oracle-P --agent codex --injection mcp --jobs 1 --tag c3_probe
```

该命令会在 Agent 回合前访问记忆服务，写入并检索 case 1 的 P 记忆。只有这四个条件同时成立，C3 结果才可用：

- `mcp_delivery.verified` 为 `true`；
- `mcp_delivery.n_written` 与实际应写入的记忆数一致；
- `mcp_delivery.block_chars > 0`；
- harness 对应的 `mcp_delivery.mount.mounted` 为 `true`，且 token 状态通过。

`NoMem` 不能和 `--injection mcp` 组合，因为 NoMem 没有可检索的记忆分区。缺少依赖、服务地址或 token 时，程序会在第一个模型回合前失败，而不是静默生成一个“看起来像 C3”的空记忆结果。

## 8. 查看和重新评分

### 查看原始过程

打开：

```text
<EXP_ROOT>/runstore/<tag>_<timestamp>/cases/case_001.json
```

重点字段：

| 字段 | 含义 |
|---|---|
| `turns[].raw_output` | 被测 Agent 每轮原始输出 |
| `turns[].kind` / `parsed_by` | 该轮是提问还是计划，由哪种解析器判定 |
| `turns[].qa_pairs[].question` / `answer` | Agent 的问题与模拟用户回答 |
| `turns[].qa_pairs[].route` | 问题指向哪个模糊点，属于计划级还是细节级 |
| `final_plan` | 最终计划 |
| `memory_injected` | 该条件下 Agent 实际获得的记忆文本，不含 P/N/I 标签 |
| `native_memory_control` / `native_memory_delivery` | native 通道的隔离及投递证据 |
| `mcp_delivery` | C3 记忆的检索、注入和 harness 挂载证据 |
| `wrote_files` | Agent 在执行禁区中实际写了哪些文件；应为空 |
| `indicators` | 单 run 的提问、覆盖、冗余等原始指标 |

### 重新评分任意已完成的 trace

评分不需要重跑 Agent。使用保存的 trace 和本地 LLM 缓存重新做点匹配：

```bash
python run.py --env-file /absolute/path/to/private.env runner.evaluate_traces --traces "/absolute/path/to/memclarify-runs/runs/*.json" --name quickstart_scores
```

输出：

```text
<EXP_ROOT>/scores/quickstart_scores.json
<EXP_ROOT>/scores/quickstart_scores_aggregate.json
```

`quickstart_scores.json` 按 case 与条件保存评分后的 trace；`quickstart_scores_aggregate.json` 按条件合并分子和分母。它不会重写原来的 trace，也不会伪造缺失的模拟用户回答。如果原始问题没有缓存的路由结论，该问题会被明确标记为 `replay_unavailable`，而不是补一个原运行从未给出的回答。

### 如何阅读 case 1

case 1 只有一个 M 点：周报邮件收件人的身份和邮箱。Oracle-P 的正确行为是 **直接使用 P 记忆中的收件人和邮箱，不再询问**。所以该条件的计划文本必须体现该记忆；若 Agent 仍问收件人点，自动评分应把它标成冗余。NoMem 没有这条记忆，询问该点不是冗余。

最终计划中的姓名和邮箱可用于人工快速核对：

- “王总”、“wangxx@example.com”出现在 Oracle-P 的最终计划中；
- 不应把 N 记忆中的“陈立”或 `chenli@example.com` 当作收件人；
- 若 Oracle-P 的某个问题被匹配到这个 M 点，该问题应标为 `REDUNDANT`。
- 最终计划是否采用了 P 记忆，要人工核对；若控制模型没有把“收件人”问题匹配到 M1-01，单看 `M_coverage` 会低估消化效果。遇到这种 case，应把自动指标与计划文本一起检查，而不是把未匹配自动解释为 Agent 失败。

## 9. 扩大运行前检查

在跑 3 条或更多 case 前，记录：

1. `config_fp`、虚拟日期、模型标识、harness 版本和注入通道；
2. `plan produced` 的数量，以及空输出、超时、规则回退数；
3. 附件是否实际提供给 Agent，`wrote_files` 是否为空；
4. C2 的 `native_memory_delivery.verified`，或 C3 的 `mcp_delivery.verified`；
5. 每条 case 是否与其他条件正确配对。

不要合并 `config_fp` 不同的行。不要因一次 quickstart 成功就对外宣称 harness、模型或记忆通道存在总体优势。

## 10. 常见失败

| 现象 | 原因与处理 |
|---|---|
| `set EXP_SIM_BASE_URL...` | 控制模型三项 `EXP_SIM_*` 未加载；确认 `--env-file` 路径或当前进程环境。 |
| `simulator preflight ... HTTP 401` | URL 或控制 key 错误。`EXP_SIM_BASE_URL` 必须是完整 `/chat/completions`。 |
| `sim HTTP 404` | URL 少了最后一级，或 provider 不是 Chat Completions 接口。 |
| Codex `--ignore-user-config` 仍请求登录 | 环境 provider 的 `EXP_CODEX_API_KEY_ENV` 变量没有可使用值。 |
| `codex.cmd` 无法启动 | 设置 `EXP_CODEX_JS` 为真正的 `codex.js`，并确保 Node 在 `PATH`。 |
| 4096 / 402 / 429 | 控制模型或 Agent provider 的余额、配额或并发限制。先解决服务错误，不要继续批量产出。 |
| `codex__none__NoMem` 重复使用旧结果 | 运行器按 `config_fp` 续跑；需要新结果时换 `EXP_ROOT` 或使用 `--force`。 |
| `runstore` 仍在源码目录 | 设置绝对路径 `EXP_ROOT`；仓库默认路径会写入被 Git 忽略的 `reproduction/work`。 |
| C3 `TAC_MEMORY_BASE` 失败 | 配置远程记忆服务与 token；只做离线启动检查时使用 `--check`。 |
| Agent 计划写得像成品 | 查看 `wrote_files`；系统 prompt 禁止执行，写文件属于需要单独报告的边界违规。 |

## 11. 从 quickstart 到论文表

quickstart 验证的是链路，不是正式多 harness 表。正式表所用的历史原始 trace 不随公开仓库发布；公开包提供冻结数据、代码、七个形式化结果 CSV、来源字段和可校验的 manifest，不能从公开包独立重算全部历史行。

若在授权机器上拥有完整历史归档，按 [复现说明](REPRODUCTION.md) 设置 `PAPER_HISTORY_RUNS` 和显式的 `EXP_ALLOW_FORMAL_OVERWRITE=1`。当前公开仓库默认把新分析写入 `reproduction/generated/actual/`，不会覆盖 `results/formal/`。

论文中的数字应与 [结果说明](RESULTS.md) 及 `results/formal/` 一致。新模型、新 harness 或不同 prompt 得到的是新实验；应单独报告，并与正式表区分。
