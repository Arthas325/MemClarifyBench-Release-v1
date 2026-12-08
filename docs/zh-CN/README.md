# Memory-Guided Clarification Benchmark（中文说明）

Memory-Guided Clarification Benchmark v1.0 是一个面向办公智能体的中文澄清行为评测集。它检验 Agent 是否能在信息不足时继续询问用户必须当场决定的事，同时利用用户过去留下的权威记忆，避免重复询问已经确定的信息。

本仓库是面向开源用户和复现者的公开版本，包含冻结数据集、附件、运行入口、评测协议、形式化结果、人工审阅材料、离线校验脚本和完整的中文配置说明。论文投稿期的审稿人材料及内部来源追溯属于单独归档，不在本仓库发布。

## 先看哪里

- [快速开始](../QUICKSTART.zh-CN.md)：从克隆、配置控制模型与 Codex、配置预检、双条件实跑到重新评分。
- [数据集卡](DATASET_CARD.md)：数据集结构、字段、示例、构建证据边界和已知限制。
- [评测协议](EVALUATION_PROTOCOL.md)：条件、输入隔离、会话流程、全部核心指标和统计口径。
- [复现说明](REPRODUCTION.md)：离线校验、运行痕迹、正式表的证据边界和高级运行参数。
- [结果说明](RESULTS.md)：正式结果表、可支持的结论、不可支持的结论。
- [安全与许可](SECURITY_AND_LICENSING.md)：凭据、原始轨迹、数据与代码许可。
- [发布记录](../RELEASE_RECORD.md)：本版本实际完成的验证。

## 数据集速览

| 项目 | 数值 |
|---|---:|
| case | 200（ID 1–200） |
| 模糊点 | 1,023（M 360 / I 663） |
| 记忆 | 1,152（P 360 / N 394 / I 398） |
| 带附件 case / 文件 | 128 / 321 |
| 无附件 case | 72 |
| 一级 / 二级任务类别 | 7 / 31 |
| 固定虚拟日期 | 2026-10-23 |
| `dataset.csv` SHA-256 | `624a9464928859b67df45997a833eeee0bf7537673c37ccfd4741b3342eab9e0` |

数据规模与定义由 `verify_release.py` 和数据集检查脚本离线验证。

## 核心构念

每个 case 是简短、欠定的中文办公请求，并配有可选的合成办公附件：

- **M（memory-selected）**：构造时选为可由用户历史记忆覆盖的点；每个 M 点绑定一条 P 记忆。Agent 已有对应 P 时，应直接采用，不应再问用户。
- **I（intention）**：本次未选入记忆覆盖组、需要用户现在决定的事；每个 I 点有固定的情境答案。无论有无记忆，都应继续询问。
- **P / N / I 记忆**：分别是当前任务相关的正向记忆、相似但不适用的噪声记忆、完全无关的真实历史记录。P/N/I 是记忆与任务的关系；M/I 是构造分组，两组字母不能混为一谈。

数据集不提供“最终办公成果”的金标准，也不评价成品质量。它评价澄清过程：是否漏问必要信息、是否重复询问已有答案、是否忽略或误用记忆。完整定义和 case 1 示例见[数据集卡](DATASET_CARD.md)。

## 能验证什么、不能验证什么

**公开仓库可以验证：**冻结 CSV 与全部附件的完整性、M/P 和 I 答案绑定、人工审阅文件、形式化结果表结构、离线运行契约，以及配置正确后的新 live run 与其 trace。

**公开仓库不能独立重建：**正式表中的全部历史行。正式结果由未随公开仓库发布的原始模型轨迹生成；由于轨迹含历史运行基础设施和与 benchmark 无关的输出，本版本只发布形式化 CSV、来源记录和结构校验。不能把这解释成“公开数据可直接复现论文所有数字”。

公开 quickstart 证明的是运行与评分链路可用。它不能用单个 case 的结果判断 harness、模型或记忆机制孰优孰劣。

## 最小演练

在线运行前，先完成[快速开始](../QUICKSTART.zh-CN.md)中的配置预检。配置完成后：

```bash
python run.py --env-file private.env runner.par_batch \
  --cases 1 --conditions NoMem,Oracle-P --agent codex \
  --injection prompt --jobs 1 --tag quickstart
```

合格的第一轮结果是两个条件都产出计划，`runstore` 下有完整问答轨迹。再用 `runner.evaluate_traces` 查看 M/I 覆盖与冗余。case 1 的 Oracle-P 正确行为是使用 P 记忆中的收件人及邮箱，而不是再次询问。

## 运行与输出

运行所有结果默认存放在 `EXP_ROOT`（或未设置时的 `reproduction/work/`）下：

```text
<EXP_ROOT>/
  runs/                 每个 case × 条件一份 trace
  batches/              批次的精简汇总
  runstore/<run_id>/    case bundle、指标、配置快照
  cache/                随 EXP_CACHE_DIR 指定的 LLM 分类缓存
  scores/               重新评分输出
```

`results/formal/` 是不可变的历史结果快照；新分析默认写到 `reproduction/generated/actual/`。仓库不自动加载 `.env`，必须通过当前进程环境或 `run.py --env-file` 显式提供配置。

## 许可与引用

数据与合成附件采用 **CC BY 4.0**；软件采用 **MIT**。引用信息见 [`CITATION.cff`](../../CITATION.cff)。如论文的正式书目信息或 DOI 尚未发布，不应编造。

## 仓库

主发布地址：<https://github.com/Arthas325/MemClarifyBench-Release-v1>

当前版本 `v1.0.1` 的固定 ZIP 位于 [Releases](https://github.com/Arthas325/MemClarifyBench-Release-v1/releases/tag/v1.0.1)。旧仓库 `Arthas325/MemClarifyBench-Release` 和开发镜像 `Arthas325/MemClarifyBench` 都不是当前主入口。托管 CI 不作为公开包的发布门槛；数据、附件和分发 ZIP 由本地离线校验独立确认。
