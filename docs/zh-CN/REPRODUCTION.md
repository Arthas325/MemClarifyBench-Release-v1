# 深度复现说明

本文面向已完成 [快速开始](../QUICKSTART.zh-CN.md)、并希望扩展 harness、条件、case 数与评分流程的使用者。所有命令均从仓库根目录运行。

**定位：**当前公开版本是 `v1.0.1`，其 Release ZIP 是逐字节分发的固定工件；`main` 是后续维护的源码线，不会移动已发布 tag。

## 1. 三层证据要分清

公开仓库提供三层证据：

1. **离线包校验**：证明登记数据、附件、正式表结构与 manifest 未被篡改；不调用模型。
2. **新 live run**：配置好控制模型和 harness 后，生成并保存一份新的逐轮轨迹；证明运行链路可执行，不代表已重现正式历史结果。
3. **历史正式表重建**：需要不随公开仓库发布的完整历史 run 归档；只在授权机器上可做。

不能把第 1 层或单 case 的第 2 层说成“已从公开材料完整重建主表”。

## 2. 离线检查

Python 3.12 或 3.13，先执行：

```bash
python verify_release.py
python -m code.scripts.check_dataset
python -m unittest discover -s code/tests -v
python run.py runner.par_batch --cases 1 --conditions NoMem --agent codex --check --jobs 1
```

`--check` 是只读预览：打印 config 指纹和计划单元数，不调用 Agent，也不向运行目录写入 claim。C3 的只读预览还会从外部工作目录实际启动一次本地 MCP server，完成 `initialize` / `tools/list`，但不访问远程记忆服务。

预期：

- 数据 200 case、1,023 点、1,152 条记忆；
- 附件 321 个文件、128 个带附件 case；
- 人工审阅 40 case、152/198、114/118、60/61；
- 7 个形式化结果表和 33 个 seed-provenance 条件行；
- manifest 的每一个登记文件哈希通过；
- 离线契约测试全部通过。

## 3. 新 live run 的环境

### 控制模型

`EXP_SIM_BASE_URL`、`EXP_SIM_MODEL`、`EXP_SIM_API_KEY` 是所有需 LLM 的评分与控制组件共用的配置。URL 是完整 Chat Completions endpoint，例如 `/v1/chat/completions`，由 provider 决定。

### 虚拟日期

默认 **2026-10-23**，Agent、模拟用户和 trace 须一致。`EXP_TODAY=YYYY-MM-DD` 可显式改变；但这构成新协议，改变后不能与正式行共用一个表。新运行建议另设 `EXP_ROOT` 和 `EXP_CACHE_DIR`。

### 运行目录

```text
EXP_ROOT=/absolute/path/to/memclarify-runs
EXP_CACHE_DIR=/absolute/path/to/memclarify-runs/cache
```

`EXP_DATA_CSV` 可以指向另一份不变的 CSV 快照，但不得用修改后的数据冒充 v1.0。`EXP_ROOT` 为所有 run、work 目录、runstore、批次摘要和预设缓存提供根路径。新结构下，runstore 也在 `EXP_ROOT/runstore`。

## 4. 状态和续跑

`par_batch` 一次可以跑多个 case × 条件：

```bash
python run.py --env-file private.env runner.par_batch \
  --cases 1-3 --conditions NoMem,Oracle-P,AllMem \
  --agent codex --injection prompt --jobs 2 --tag smoke_prompt
```

默认按 `config_fp` 与已完成 trace 续跑，不会因为换了某个“看起来无关”的 prompt 而错误复用旧结果。相关注意事项：

- NoMem 是共享基线，按 harness 和 case 只运行一次；
- 想在同一 `EXP_ROOT` 重跑同一配置，使用 `--force`；更干净的做法是新建 `EXP_ROOT`；
- 不同 `config_fp` 不能合并；记录每个条件的指纹；
- C2 的 native 记忆投递、C3 的 MCP 投递都有单独的 `verified` 字段；
- 基础设施失败可有限重试，行为失败不能“重试到好看为止”。

## 5. 可读结果字段

`runstore/<run_id>/cases/case_NNN.json` 的每种条件 trace 包含：

| 字段 | 用途 |
|---|---|
| `agent`、`model`、`condition`、`injection` | 区分实验行 |
| `config_fp`、`protocol`、`virtual_today` | 证明配置与协议 |
| `attachments_provided` | Agent 实际看见的文件名 |
| `memory_injected` | Prompt 行实际呈现的记忆内容 |
| `turns[]` | 原始输出、解析结果、问题与回答、route、匹配 |
| `simulator` | 模拟用户模型与回答材料设置；正常事实来自命中点的参考材料 |
| `native_memory_delivery` / `native_memory_control` | C2 投递与隔离证据 |
| `mcp_delivery` | C3 检索、块长度、harness 挂载 |
| `wrote_files` | 边界检查中发现的 Agent 写入 |
| `final_plan`、`terminated_by` | 最终计划及结束原因 |
| `indicators` | 单 run 的分子、分母、率 |

若一个 run 有 `error`、`answers_unusable`、`mcp_unverified` 或未核验的 C2/C3 投递，不应把它当作模型行为的正常观测。

## 6. 重新评分

`runner.evaluate_traces` 从已存 trace 重新计算点匹配、覆盖、冗余和聚合。它不会再次运行被测 Agent，也不会给缺失问题编造模拟回答：

```bash
python run.py --env-file private.env runner.evaluate_traces \
  --traces "/absolute/path/to/memclarify-runs/runs/*.json" \
  --name rescored
```

也可针对 runstore bundle：

```bash
python run.py --env-file private.env runner.evaluate_traces \
  --bundle /absolute/path/to/memclarify-runs/runstore/<run_id> \
  --name rescored
```

输出包括 `$EXP_ROOT/scores/<name>.json` 和 `<name>_aggregate.json`。若原 trace 没有保留某个问题的 route、本地缓存也没有完全相同的输入，则记为 `replay_unavailable`，不能把那道题看成“原回答可用”。

`--matcher rule` 只做词面控制，不应替代主 LLM 匹配结果。它适合诊断缓存缺失或对比语义匹配敏感性，不是正式结论的快捷替代。

## 7. C2 原生记忆和 C3 MCP

### C2

C2 要求 harness 自己接收记忆，而不是把记忆块放在 prompt 中。每个 adapter 都要满足投递证明约束：

- Codex/OpenCode 使用隔离工作目录中的 `AGENTS.md`；
- Claude 使用 `CLAUDE.md`；
- OpenClaw 使用其原生 context 通道；
- 没有原生 C2 的 Tac 不运行该行。

复制或改写后，`native_memory_delivery.verified=true` 与 `n_delivered=n_memories` 是行可用的前置条件。若失败，这条 trace 是“没有收到记忆的 C2”，不是有效的 C2 观测。

### C3

C3 必须额外设置：

```text
TAC_MEMORY_BASE=https://your-memory-service.example
TAC_MEMORY_TOKEN=your-memory-token
TAC_MEMORY_AGENT_ID=omnimemeval
```

route B 流程是：写 case 记忆到独立分区，实验侧检索 top-k 5，核对写入内容与检索结果，生成注入块，通过 harness 的 MCP 挂载暴露该记忆工具。它不是“Agent 自己决定检索”的自由工具行。

先用只读启动预览：

```bash
python run.py --env-file private.env runner.par_batch \
  --cases 1 --conditions Oracle-P --agent codex \
  --injection mcp --check --jobs 1
```

它会从任意外部 cwd 启动 MCP server 并完成 `initialize` / `tools/list`，不访问远程记忆服务。真实第一条 C3：

```bash
python run.py --env-file private.env runner.par_batch \
  --cases 1 --conditions Oracle-P --agent codex \
  --injection mcp --jobs 1 --tag c3_probe
```

C3 合格条件：`mcp_delivery.verified=true`、`n_written` 正确、`block_chars>0`，以及挂载记录（如 `mount.mounted` 和 token 存在）通过。服务不可达、检索降级或挂载失败必须在模型批次前中止。

C3 的不同 harness 有不同限制：Codex MCP 使用 `danger-full-access` sandbox；Claude 使用严格 MCP 配置；OpenCode 需要配置文件隔离；OpenClaw 要禁用原生 human tools、清理 bootstrap 文件，并串行使用 Gateway；Tac 采用 route-B 预取。不要把它们的数字当作同一固定工具面的直接优劣排名。

## 8. 正式结果表

### 公开包默认

新生成的分析不应覆盖正式快照：

```bash
python code/run.py scripts.build_master_analysis
```

在不设完整历史归档时，脚本会明确写到一个独立生成目录。公开包没有完整的正式历史 trace，因此不应期待在没有 `PAPER_HISTORY_RUNS` 和匹配归档结构时重建全部正式表。

### 授权机器

在包含相应历史的授权机器上：

```bash
python -m pip install -r requirements-analysis.txt
export PAPER_HISTORY_RUNS=/absolute/path/to/private/historical/runs
export EXP_ALLOW_FORMAL_OVERWRITE=1
python code/run.py scripts.build_master_analysis
```

PowerShell 写法：

```powershell
$env:PAPER_HISTORY_RUNS = "C:\absolute\path\to\private\historical\runs"
$env:EXP_ALLOW_FORMAL_OVERWRITE = "1"
python code\run.py scripts.build_master_analysis
```

只有显式开关打开时才会输出到 `results/formal/`。历史归档结构不完整时，脚本应失败/报告归档问题，而不是生成一个看似正常的表。不得把原的历史轨迹公开来换取“可复算”；若未来发布轨迹，需要单独脱敏、审阅、生成 manifest，并明确它不含私有路径和无关模型输出。

## 9. 从 quickstart 到可报告实验

至少准备：

- 至少 3 个 case，包含带附件与无附件 case；
- 同一 harness 的 NoMem 与目标条件；
- 正确的附件、模型、日期与 `config_fp`；
- 没有 C2/C3 投递失败，`wrote_files` 被单独记录；
- 用完整 case 与配对统计，而非只看总体平均；
- 对新的 harness/模型结果单独成表，不冒称历史正式行。

正式结果的统计方法、指标定义和不能下的结论见[评测协议](EVALUATION_PROTOCOL.md)与[结果说明](RESULTS.md)。
