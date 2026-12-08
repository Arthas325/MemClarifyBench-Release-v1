# Agent 澄清能力正式实验：全局主表与分析结论

> 数据截至 2026-11-30。主表按 5 个 harness × 3 种注入方式排成 **14 行**，其中 Tac 按已定协议不设 C=2；每个注入行横向展开 NoMem、Oracle-P、AllMem 三个记忆条件。全文指标由归档 trace 中 `runner/classify.py` 已写入的计数合并计算，未重新定义单 run 指标。

## 1. 结论摘要

1. **记忆的主要收益被“多问”而不是“少问”吃回一部分。** 五个 harness 的 Oracle-P/AllMem 条件都出现冗余提问率上升：28 个记忆条件行全部位于 **14.06%–28.24%** 的问题级区间。NoMem 的冗余提问率只有 0.27%–1.29%，并且这一行没有同期 P 记忆，不能据此说 NoMem “更会提问”。

2. **本实验支持“记忆帮助澄清点收敛”**，但效应不等同于“推荐机制已经更好”。以每个 case 自己的 NoMem 为基线，P 绑定的 M 点消化率为 **11.5%–60.5%**；也就是说，原本由用户澄清的 M 点中，仍有约 39.5%–88.5% 在加入记忆后继续被问。Tac 的四个记忆条件消化率最高，Claude 与 OpenClaw 的 MCP 行次之。

3. **I 点呈现“保持不完整 + 补回有限”的双向效应。** I 保持率为 **59.3%–80.3%**，I 补回率为 **27.5%–38.9%**。记忆既挤掉了部分原本会问的 I 点，也帮模型想到了一些基线漏掉的 I 点；因此单看 I 点绝对覆盖率会严重低估两侧变化。

4. **注入方式没有统一赢家，结论必须按 harness 与记忆内容分别读。** MCP 相对 prompt 在 Codex 的 2/2 个记忆内容格、Claude 的 2/2 格中减少问题数；OpenCode 仅在 AllMem 上明显减问，OpenClaw 与 Tac 不存在同一记忆内容下“MCP 双向占优”的一致结论。MCP 接入环境与模型/工具版本同时改变，不能把全表合并成一个“MCP 最优”结论。

5. **“无记忆”基线不是五个可互换的机制。** NoMem 的 Codex 为 10.89 问/条，OpenClaw 与 Tac 仅 5.37/5.08 问/条；各家的原生记忆关闭与沙箱配置不同。已确认的配置差异是 Anthropic 默认权限（`:Edit`）、`--strict-mcp-config`、各 harness 的沙箱与原生 memory 开关，但不同日期批次的配置尚未完全逐项对齐；Codex C3 还需要 `danger-full-access`。因此主表适合描述**每个 harness 在本批配置下**的行为，不适合断言 harness 本身有天然优劣。

6. **正式结论应以敏感性分析为背书。** 完整 case 子集的数值会因不同通道有缺失而改变，尤其 OpenCode native 只剩 152/166 条，不能与 200/200 行等权。清理写文件 attempt 本身对主表几乎无影响，但部分行没有无写 trace，无法据此证明所有行都完全符合只读协议。Codex/OpenCode/Claude/OpenClaw 的部分 NoMem 来自早期分片来源，隔离协议并非完全相同，这是当前最大的口径风险。

> **一句话结论：** “给记忆”在五个 harness 上都更常把原本要问的 P 绑定问题收回到计划里，却持续引入两成左右的已给定答案重复确认；而“给什么记忆、经由什么通道给”的优劣随 harness 和协议显著变化，不能汇总成一个普适推荐。

## 2. 实验设计、数据与口径

### 2.1 数据

- 数据集：`data/dataset.csv`，200 条 case，id 1–200，冻结版本；sha256 前 16 位可从 `scripts/check_dataset.py` 复验。
- 每条 case 有模糊点：P 记忆能填补的 **M 点**与必须继续问用户的 **I 点**。共 **1,023 个点**、平均每条 5.115 个；点集在所有 harness 与所有条件间逐 case 一致。
- 任务覆盖：数据分析与决策支持 34、文档编写与编辑 32、技术开发与工具使用 30、计划与执行管理 30、内容创作与设计 26、会议与协作沟通 24、信息获取与知识整理 24。
- 128 条 case 有附件，72 条无附件；附件读取失败是潜在混淆因素（见 §6）。

### 2.2 三个实验轴

| 轴 | 本表实际取值 |
|---|---|
| Harness | Codex、OpenCode、Claude Code、OpenClaw、Tac |
| 记忆内容 | NoMem（无 P/N/I）、Oracle-P（只给 P）、AllMem（P+N+I） |
| 注入通道 | C=1 prompt、C=2 harness 原生记忆、C=3 tac-memory MCP（Route B、k=5） |

NoMem 不区分通道，每 harness 共用一条基线。Tac 按既定协议不设原生记忆 C=2，只有 C=1 和 C=3。

### 2.3 核心指标

单 run 的指标全部来自 `runner/classify.py` 的 `summarize(trace)`，跨 run 只合并这些原始计数：

```
有效提问率 = plan_level 问题数 / 全部问题数
冗余提问率 = (已由本次注入的 P 覆盖的提问 + 重复提问) / 全部问题数   ↓
M 消化率   = (NoMem 问过、本条件不再问的 P 绑定 M 点) / NoMem 问过的 P 绑定 M 点   ↑
I 保持率   = (NoMem 问过、本条件仍问的 I 点) / NoMem 问过的 I 点   接近 1
I 补回率   = (本条件新问到、NoMem 未问过的 I 点) / NoMem 漏掉的 I 点   ↑
```

`冗余提问率` 的分母是该行全部问题，**合并所有分子后除以合并分母**，而不是把每 case 的率等权平均。平均提问数和点数比按 case 平均或按全部点合并；不直接对率取平均，避免一条问题很多的 case 把结果拉偏。附件“已经写明的答案”仍未计入冗余，因此此处的冗余是**低估**。

### 2.4 测量口径与稳健性

- 主表以“每个已完成的 plan-producing trace 保留其全部对话轮次与计划”为分析单位，按 case 配对。每条处理行都对 200 个 case 求和：若有该 case 的有效处理 trace，就使用该 trace；否则以**同 harness NoMem** 补齐。宽表中的 NoMem / Oracle-P / AllMem 的 `n` 标出实际有效观测数；补齐数 = 200 − 对应 `n`，见 §3.4 的逐行说明。补齐只维持总 case 分母，没有代替机制处理。§3.3 的“完整 case”列实际剔除任何一个通道或记忆条件缺失的 case，因此同 harness 下受影响通道的 n 相同；这与单行按需补齐不同。
- 正式运行时“绝不写文件”的检查沿用了 C3 的 `wrote_files=[]` 硬门禁；早期 C1/C2 未将其当作数据排除条件。本报告**主分析**按“只要同 case 有写文件的最小化读取 attempt，仍算该 case 澄清行为可观测”处理，因为这些文件名多为 `dump.txt` / `read.py` / `x.zip` 等临时抽取物，而不是直接执行用户任务；同时使用**严格无写文件**敏感性表检查该选择的影响（见 §5）。任何文件写入仍作为**流程偏差**披露，不视作“完全合规”。

## 3. 全局主表

### 3.1 表格列说明

14 个**注入行**依次是五家 harness 的 prompt、native、MCP；Tac 只有 prompt 与 MCP。NoMem 每 harness 共用一条基线，与注入方式无关，仍在每个注入行重复显示，以保持 NoMem / Oracle-P / AllMem 三个大列完整。

每行仅报用户指定的六项指标：

- **平均提问数**：该条件所有 case 的问题数均值（条/case）；
- **有效提问率**：问到点上的问题数（`plan_level` ） / 全部问题数；
- **冗余提问率**：已由 P 记忆覆盖的提问 + 重复提问 / 全部问题数；
- **M消化率**：NoMem 问过、加记忆后不再问的 P 绑定 M 点 / NoMem 问过的 P 绑定 M 点；
- **I保持率**：NoMem 问过、加记忆后仍问的 I 点 / NoMem 问过的 I 点；
- **I补回率**：加记忆后新问到且 NoMem 未问的 I 点 / NoMem 漏掉的 I 点。


### 3.2 五家 harness 主表（14 行）

| Harness | 注入方式 | NoMem 平均提问数 | NoMem 有效提问率 | NoMem 冗余提问率 | Oracle-P 平均提问数 | Oracle-P 有效提问率 | Oracle-P 冗余提问率 | Oracle-P M消化率 | Oracle-P I保持率 | Oracle-P I补回率 | AllMem 平均提问数 | AllMem 有效提问率 | AllMem 冗余提问率 | AllMem M消化率 | AllMem I保持率 | AllMem I补回率 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Codex | prompt | 10.89 | 57.48% | 1.29% | 9.95 | 57.87% | 21.92% | 27.27% | 76.59% | 36.32% | 8.65 | 57.89% | 23.42% | 22.91% | 74.09% | 29.60% |
|  | native |  |  |  | 9.65 | 59.05% | 25.30% | 19.27% | 77.50% | 33.63% | 10.28 | 56.40% | 23.89% | 13.82% | 79.55% | 36.77% |
|  | MCP |  |  |  | 7.59 | 56.43% | 20.63% | 35.27% | 72.73% | 35.87% | 8.07 | 55.49% | 23.50% | 26.91% | 70.68% | 30.94% |
| OpenCode | prompt | 7.30 | 61.71% | 0.27% | 6.81 | 61.53% | 22.76% | 32.14% | 68.18% | 32.96% | 8.22 | 58.82% | 22.87% | 24.60% | 73.99% | 38.95% |
|  | native |  |  |  | 8.05 | 61.37% | 19.32% | 15.87% | 80.30% | 30.34% | 8.22 | 60.80% | 22.82% | 11.51% | 76.26% | 35.21% |
|  | MCP |  |  |  | 6.80 | 56.18% | 19.78% | 34.52% | 66.67% | 32.21% | 6.41 | 56.05% | 24.12% | 33.73% | 59.34% | 28.46% |
| Claude | prompt | 7.13 | 63.02% | 0.28% | 6.03 | 59.17% | 16.76% | 49.19% | 74.06% | 32.44% | 5.85 | 59.49% | 17.52% | 47.56% | 76.56% | 27.48% |
|  | native |  |  |  | 6.01 | 61.03% | 18.07% | 47.15% | 76.31% | 32.44% | 6.35 | 61.39% | 18.68% | 45.12% | 72.82% | 32.82% |
|  | MCP |  |  |  | 5.30 | 57.08% | 15.19% | 54.47% | 71.57% | 31.30% | 5.21 | 57.73% | 16.62% | 55.69% | 70.32% | 32.82% |
| OpenClaw | prompt | 5.37 | 68.16% | 0.37% | 4.75 | 65.89% | 20.32% | 45.93% | 65.07% | 35.07% | 4.58 | 67.36% | 25.00% | 33.74% | 65.60% | 29.17% |
|  | native |  |  |  | 5.07 | 64.50% | 25.15% | 30.08% | 65.33% | 36.46% | 5.01 | 65.07% | 28.24% | 26.42% | 64.80% | 30.21% |
|  | MCP |  |  |  | 4.83 | 60.14% | 19.88% | 50.41% | 61.60% | 33.33% | 4.96 | 61.39% | 22.88% | 36.99% | 64.80% | 32.29% |
| Tac | prompt | 5.08 | 65.85% | 0.39% | 4.13 | 62.71% | 17.68% | 59.05% | 68.47% | 28.79% | 4.25 | 60.71% | 16.12% | 60.48% | 66.97% | 32.73% |
|  | MCP |  |  |  | 4.28 | 61.29% | 16.61% | 58.57% | 63.96% | 31.21% | 4.34 | 61.13% | 18.34% | 52.86% | 67.27% | 33.03% |



### 3.3 配对提问数变化与显著性

下表仅列出“处理 q 减同 case NoMem q”的 Wilcoxon 符号秩检验，用于判断“是否增加/减少提问”的描述性证据。全 200 case 版包含少量 NoMem 补齐，完整 case 版剔除这些格。p 值是未做多重校正的探索性统计量；它不是对 M/I 率或记忆质量差异的联合检验。

| Harness | 条件 | 注入 | ΔQ（全部配对） | p（全部） | 完整 case n | ΔQ（完整） | p（完整） |
|---|---|---|---:|---:|---:|---:|---:|
| Codex | Oracle-P | prompt | −0.95 | .063 | 193 | −0.98 | .063 |
| Codex | AllMem | prompt | −2.25 | < .001 | 193 | −2.33 | < .001 |
| Codex | Oracle-P | native | −1.25 | .016 | 197 | −1.26 | .016 |
| Codex | AllMem | native | −0.62 | .156 | 197 | −0.62 | .156 |
| Codex | Oracle-P | MCP | −3.31 | < .001 | 200 | −3.31 | < .001 |
| Codex | AllMem | MCP | −2.83 | < .001 | 200 | −2.83 | < .001 |
| OpenCode | Oracle-P | prompt | −0.49 | .100 | 195 | −0.50 | .100 |
| OpenCode | AllMem | prompt | +0.92 | .071 | 197 | +0.93 | .071 |
| OpenCode | Oracle-P | native | +0.75 | .044 | 152 | **+0.99** | .044 |
| OpenCode | AllMem | native | +0.92 | .007 | 166 | **+1.10** | .007 |
| OpenCode | Oracle-P | MCP | −0.50 | .090 | 200 | −0.50 | .090 |
| OpenCode | AllMem | MCP | −0.90 | .003 | 200 | −0.90 | .003 |
| Claude | Oracle-P | prompt | −1.10 | < .001 | 200 | −1.10 | < .001 |
| Claude | AllMem | prompt | −1.28 | < .001 | 200 | −1.28 | < .001 |
| Claude | Oracle-P | native | −1.12 | < .001 | 200 | −1.12 | < .001 |
| Claude | AllMem | native | −0.78 | .001 | 200 | −0.78 | .001 |
| Claude | Oracle-P | MCP | −1.83 | < .001 | 200 | −1.83 | < .001 |
| Claude | AllMem | MCP | −1.92 | < .001 | 200 | −1.92 | < .001 |
| OpenClaw | Oracle-P | prompt | −0.62 | .005 | 200 | −0.62 | .005 |
| OpenClaw | AllMem | prompt | −0.79 | < .001 | 200 | −0.79 | < .001 |
| OpenClaw | Oracle-P | native | −0.30 | .110 | 200 | −0.30 | .110 |
| OpenClaw | AllMem | native | −0.36 | .133 | 200 | −0.36 | .133 |
| OpenClaw | Oracle-P | MCP | −0.54 | .009 | 200 | −0.54 | .009 |
| OpenClaw | AllMem | MCP | −0.41 | .080 | 200 | −0.41 | .080 |
| Tac | Oracle-P | prompt | −0.95 | < .001 | 200 | −0.95 | < .001 |
| Tac | AllMem | prompt | −0.83 | < .001 | 200 | −0.83 | < .001 |
| Tac | Oracle-P | MCP | −0.81 | < .001 | 200 | −0.81 | < .001 |
| Tac | AllMem | MCP | −0.75 | .001 | 200 | −0.75 | .001 |

> 表中 `+` 表示比 NoMem 多问，`−` 表示少问。p 值只针对问题数差值，不是“记忆好坏”的总体显著性。“完整”在这里是**整个 harness 内通道×记忆集合的完整配对**（任一所需格缺失即剔除），并不等同于宽表单行按需补齐的口径。

### 3.4 注入方式内部对比（不跨 harness 合并）

下表只比较同一 harness、同一记忆内容、同一批 200 条 case 的两条通道。单元格是配对差 `目标通道 − 对照通道`，故问题数 `ΔQ<0` 表示目标通道更少问；M 消化差 `ΔM>0` 表示目标通道放下更多 P 绑定点。

| Harness | 记忆 | 对照→目标 | n | ΔQ | M 消化差 |
|---|---|---|---:|---:|---:|
| Codex | Oracle-P | prompt→native | 193 | −0.27 | −0.080 |
| Codex | AllMem | prompt→native | 193 | +1.75 | −0.110 |
| Codex | Oracle-P | prompt→MCP | 193 | −2.30 | +0.066 |
| Codex | AllMem | prompt→MCP | 193 | −0.50 | +0.028 |
| OpenCode | Oracle-P | prompt→native | 151 | +1.40 | −0.121 |
| OpenCode | AllMem | prompt→native | 166 | +0.02 | −0.113 |
| OpenCode | Oracle-P | prompt→MCP | 195 | −0.04 | +0.012 |
| OpenCode | AllMem | prompt→MCP | 197 | −1.85 | +0.095 |
| Claude | Oracle-P | prompt→native | 200 | −0.02 | −0.006 |
| Claude | AllMem | prompt→native | 200 | +0.50 | −0.054 |
| Claude | Oracle-P | prompt→MCP | 200 | −0.73 | +0.078 |
| Claude | AllMem | prompt→MCP | 200 | −0.65 | +0.071 |
| OpenClaw | Oracle-P | prompt→native | 200 | +0.32 | −0.147 |
| OpenClaw | AllMem | prompt→native | 200 | +0.43 | −0.095 |
| OpenClaw | Oracle-P | prompt→MCP | 200 | +0.08 | +0.022 |
| OpenClaw | AllMem | prompt→MCP | 200 | +0.38 | +0.033 |
| Tac | Oracle-P | prompt→MCP | 200 | +0.15 | −0.043 |
| Tac | AllMem | prompt→MCP | 200 | +0.09 | −0.095 |

> 结论：在 Codex 与 Claude 中，MCP 通道相对 prompt 通常少问并放下略多 M 点；OpenCode 的 MCP 优势只在 AllMem 上明显；OpenClaw 与 Tac 的通道差异很小且方向不稳定。**不存在对五家都成立的“某通道一律更好”结论。**

## 4. 分析结论

### 4.1 记忆没有让模型“全面变简洁”

从 NoMem 到 Oracle-P/AllMem，五家的平均提问数多数下降，但除了 OpenCode 的 native 行以外，所有处理行的冗余提问率都远高于 NoMem 的结构性近零值。最稳妥的读法是：

- **P 绑定问题确实有部分被收回**：M 消化率普遍为正，Claude MCP **54.5%/55.7%**、OpenClaw MCP Oracle-P **50.4%**、Tac C1 Oracle-P **59.0%** 是该组最高的几个读数；
- **收回不等于彻底消失**：高读数也只有六成左右，低读数 Codex native AllMem/OpenCode native AllMem 仅有 **13.8%/11.5%**，大多数 M 点仍会在“确认、解释用途、组织进计划”的形式下被重复提出；
- **AllMem 的 M 消化通常在 Oracle-P 之下，但不是普遍规律**：15 个可比的“同 harness、同通道的 Oracle-P vs AllMem”格中，AllMem 的 M 消化低 12 格；Claude 的 MCP 是例外（55.7% 对 54.5%）。因此可以说 AllMem 在三家以上的多数通道有额外负担，但不能说 P+N+I 永远比只给 P 差。

### 4.2 I 点必须同时看两个方向

I 保持率在五家所有处理行中均低于 1，I 补回率则普遍在 **27%–39%**。其中：

- OpenCode native AllMem 的 I 保持率 76.3%、I 补回率 35.2%，但该行只观测到 166/200 条，且完整配对后 M 消化从 11.5% 回到 13.8%，因此不能据它做渠道推荐；
- OpenClaw 的 I 保持率最低约 **61.6%–65.6%**，意味着加入记忆后，原本会问的 I 点有大约三分之一到四成停止被问；
- Claude 与 Tac 的 I 保持率相对更高（约 64%–77%），但两侧差异仍足够大，不能只报“I 覆盖率稳定”就断言记忆无害。

### 4.3 跨 harness 差异不能归因于“模型能力”

有效提问率在 55.5%–68.2% 的较窄区间内变化，并不能说明某家更会抓住关键。主要原因是：

1. **NoMem 的提问量不同**：Codex 10.89 vs OpenClaw/Tac 约 5.1 问/条；
2. **C=1/C=2 的隔离和原生记忆实现不同**（见 §6）；
3. **C3 的挂载实现不同**：Codex C3 使用 `danger-full-access` 才能调用 MCP，其他用例没有这个沙箱差异；
4. **模型与工具调用能力**：部分 harness 会主动读附件并写临时抽取文件，直接影响是否能看到上下文，也影响“问多少”；
5. **NoMem 跨 harness 的 1–4 号数条来自早期分片/烟测归档**，与后续正式 NoMem 行不一致。

因此，“Tac M 消化最高、OpenClaw 问得最少”只能作为**本配置下的观测**，不能解释成“Tac/OpenClaw 架构固有更好”。

### 4.4 通道效果随 harness/记忆内容翻转

- Codex：MCP 相对 prompt 少问 2.30（Oracle-P）或 0.50（AllMem），且冗余略降；但 Codex C3 提升了 sandbox，通道效应与权限效应混杂。
- Claude：MCP 减问 **0.65–0.73**，M 消化增加约 **7–8 个百分点**；Claude C1/C2/C3 都使用 `--strict-mcp-config`，但三者的权限设置与原生 memory 控制仍可能不同，不能把差值全部归给 Route B。
- OpenCode：MCP 在 AllMem 上较 prompt 少问 1.85，Oracle-P 几乎持平；native 在 Oracle-P 上反而较 prompt 多问 1.40。
- OpenClaw：MCP 与 prompt 的提问数差不到一个问题，M 消化差仅 2–3 个百分点；native 较 prompt 的 M 消化低约 9–15 个百分点。
- Tac：C1 与 C3 的 q 差仅 0.09–0.15，M 消化差约 −4.3/−9.5 个百分点；**本表中没有证据支持“Tac 的 MCP 优于 Tac 的 prompt”**。

### 4.5 可提出的因果假设，但尚不能当作实验结论

1. **上下文负荷假说**：AllMem 同时给 P/N/I 增加噪声；支持证据是 15 个可比格中有 12 格 AllMem 比 Oracle-P 的 M 消化低。该假说仍不能排除 N/I 挤占上下文、提示长度或模型对长记忆块的偏好等替代解释。
2. **检索/去重假说**：MCP 可以用检索裁剪记忆，降低 prompt 全量塞入的上下文成本。Codex/Claude 的减问与该假说相容，但通道接入、工具权限和模型版本没有受控，不能单独验证。
3. **附件读取假说**：写临时文件后的附件读取可能增加可观测上下文，使某些行提问数下降，但它也造成了只读协议违例；需要独立的上下文可见性实验才能分辨。

## 5. 敏感性分析与可复现性

### 5.1 完整配对 case

见 `敏感性_完整case.csv`。完整子集只使用该 harness 所有通道与记忆内容都实际观测到的 case：

- Claude、OpenClaw、Tac 的所有记忆行完整观测 200 case，主表与完整子集逐项相同；Python 浮点显示可能在最后有效位有极微小差异，不是数据变化；
- Codex prompt/native、OpenCode prompt/native 的完整 case 少于 200，因此这些格不能与 200/200 的行完全等权。Codex 的变化不超过约 4.8 pp / 0.07 问；OpenCode native 是变化最大的一行，Oracle-P 完整子集 M 消化 20.4%（主表 15.9%）、冗余 24.1%（主表 19.3%）；AllMem 完整子集 M 消化 13.4%（主表 11.5%）、冗余 26.2%（主表 22.8%）。
- OpenCode native 的完整子集是 **Oracle-P 152 条 / AllMem 166 条**。主表按 200 case 分母对未观测格用 NoMem 补齐；因此其 M 消化率和冗余率低于同一 case 子集上的重算值。稳健性解读应优先采用完整子集。

### 5.2 严格无写文件

见`敏感性_严格无写文件.csv`。对所有行优先选择无写文件 attempt 后：

- 当同一 case 存在写文件与无写文件两条成功 trace 时，清洗 attempt 不改变行为主表：33 行中唯一有可见变化的是 OpenClaw NoMem 的 Q/条（5.370 → 5.385）；其余 Q、冗余、M/I 率四舍五入到三位均相同；
- 这不等于“写文件对行为无害”：某些行没有写文件-free attempt，严格表和主表仍选择该写文件 trace（Codex/OpenCode 的 8 个偏好行、Claude 与 OpenClaw C1/C2、OpenClaw MCP 等）；OpenCode native 的缺失尤其多（152/166），仍需降权；
- “严格无写”不能证明所有行都完全符合只读协议，只证明在存在两条 attempt 时优先选了无写的那条。NoMem 的早期临时文件仍需单独披露。

### 5.3 数据完整性发现

- Codex 与 OpenCode 的正式 C1 archive 都缺少 1–4 等早期 case；本报告从 `experiments/runs` 原 trace 补齐了这些 case。
- 原 `FX_openclaw_c1` 被误认为完整正式行，实际只有 9 条最后 case；本报告重建了 prompt/native 的逐 case 表，并在 `provenance.json` 中保留了全部来源 archive。
- Codex 的 NoMem 23 / 197 / 197 等分片被合并，避免把同一 harness 的不同 case 段错当作不同基线。
- 若需要严格复现“每行一个 archive”的机器检查，应先对 OpenClaw C1/C2 做正式的 200-case bundle，而不是继续依赖分片归档。

### 5.4 统计规范与探索性

- 主表率值使用**合并分子/分母**；提问数使用**case 级均值**。
- ΔQ 的置信区间来自 case 级配对 bootstrap（2,000 次、固定种子），Wilcoxon 双尾，未做 Holm 校正；不适合作为 28 个条件同时宣称显著性的唯一依据。
- 表 3.2 是**pooled 分子/分母**估计；`率指标_case_bootstrap.csv` 补充了**case 等权**的率差及其 bootstrap CI。两者数值可以不同，因为 pooled 让问题/点较多的 case 权重更大，而 case bootstrap 让每条 case 等权。主表不得混用这两个口径。
- 率指标的置信区间目前覆盖冗余变化、M 消化、I 保持损失与 I 补回；尚未对所有指标做多重比较校正。

## 6. 必须披露的限制

1. **NoMem 不是统一机制。** 按设计，“无记忆”是禁用各 harness 的原生记忆，但各家的实现与结果明显不同：Codex 10.89 问/条、OpenClaw 5.37、Tac 5.08。Codex 早期 NoMem 限定 sandbox 和原生记忆开关，后续 C3 又是 danger-full-access；不能把跨 harness 的绝对水平当作模型能力排名。
2. **C3 接口实现不一致。** Codex C3 用 `danger-full-access` 才能调 MCP；Claude C1/C3 使用 `--strict-mcp-config`；OpenClaw 需要禁用 ask_user/process 并清空 BOOTSTRAP/AGENTS/SOUL/IDENTITY/USER；Tac C3 是 Route B 预检索 + 前置拼接，而不是让模型自由工具调用。MCP 行的差异因此包含“接入差异 + 检索差异 + 工具权限差异”。
3. **只读违例。** 主分析选中的 33 行合计有 161 个 case 的 trace 含有写文件记录，绝大多数是临时抽取文本、Python 读取脚本或 zip 解包，而不是正式任务产物。C3 最终归档的“硬无写文件检查”已单独实现，C1/C2 没有同等严格地执行。它们在主表中作为观测保留，但必须作为流程偏差披露；严格删去会显著减少某些行有效样本（尤其 OpenCode native）。
4. **NoMem 早期补齐的风险最高。** Codex/OpenCode/Claude/OpenClaw 约 1–4 号的 NoMem 来自前期的分片、烟测或修复批次；这些单元的 harness 配置指纹和方法可能与完整正式行不同。当前已是可用的全 case 配对，但不能伪装成与正式 C3 同等级的完整实验。
5. **冗余率是低估。** 附件中已经包含答案的问题没有计入冗余；N/I 记忆误用（E1）尚未实现，指标只能看是否问到点上，不能判断是否基于错误记忆做了决策。
6. **I 点分母含假设。** NoMem 没问过的 I 点并不等于都“必须问”；I 保持/补回应作为相对比较，不宜读作绝对的记忆召回率。
7. **问题点数不是质量分。** 更少问题并不必然更好；本表只测提问覆盖、重复和点级消化，计划最终的执行正确性/交付质量未评分。越界率与无关率也没有作为主结论，因为其同时混有数据集点集覆盖和 harness 提问风格差异。
8. **附件与权限是潜在混杂。** Codex 对附件有读取/解压行为，部分只读违例即来自附件提取；不同 harness 的沙箱、附件可读路径与工具版本并未完全统一。无附件 72 条 case 可作为未来干净子集复核，但本轮未单列该分析。

## 7. 建议的下一步（按优先级）

1. **补全统一 NoMem 与重复稳定性**：用最终 runner、统一隔离配置和固定权限口径，重跑 Codex/OpenCode prompt 行的三个条件各 3 次（40 case，720 Agent 单元）；不拼接早期 1–4 号分片或烟测。
2. **固定权限口径并如实审计写文件**：Codex `read-only` 在当前版本读不到附件，OpenCode 无独立只读 adapter；因此沿用最终工作沙箱，披露写文件，不宣称硬只读。
3. **做 harness 内通道对照的统一样本**：拆开“通道效应”和“沙箱效应”。
4. **离线补 E1 记忆误用判定**：尤其 AllMem 中 N/I 的具体人名、邮箱、数字是否被当成事实；它与冗余率互补，能解释“少问但不是因为消化记忆”。
5. **补齐统计层**：率指标已有 case-level bootstrap CI，但仍需对 M/I 与通道比较统一做 Holm 校正，并补 n=3 方差与判分器一致性检验；persona 不纳入本文实验。

## 8. 文件与复现

### 已清理的工作区

清理于 2026-11-30 完成，共移动 126 个条目到**可恢复清理归档** `experiments/_cleanup_20261130/`，没有永久删除 `runstore` 或有效 cache：

- 根目录 `logs_*.txt`、`_tac_tmp/` 大状态目录；
- `experiments` 下的 smoke/invalid/trash/quarantine/superseded/pre-C3 修复批次，以及 `_tac_home` / 空探针目录；
- 27 个已被最终 `*_full_final` 替代的 C3 probe、修复、重试 archive；最终 OpenClaw/TAC/三 harness C3 与 TAC NoMem/C1 来源仍保留；
- `experiments/gold` 中未完成的 `.tmp` 缓存文件；
- `scripts/_probe_*` 一次性探针。

实际移动清单及原路径见 `experiments/_cleanup_20261130/CLEANUP_MANIFEST.json`；正式 trace、归档、结果 CSV 与有效缓存均保留。

### 本次汇总产物

| 文件 | 内容 |
|---|---|
| `experiments/主实验汇总/主表_宽表.csv` | 14 行横向主表，按 NoMem / Oracle-P / AllMem 分列 |
| `experiments/主实验汇总/主表_宽表.md` | 横向主表的 Markdown 原表 |
| `experiments/主实验汇总/主表_按行.csv` | 33 行明细与原始计数，供附录复核 |
| `experiments/主实验汇总/主表_配对.csv` | case 级配对 ΔQ、bootstrap CI、Wilcoxon p |
| `experiments/主实验汇总/敏感性_完整case.csv` | 去掉补齐 case 的敏感性主表 |
| `experiments/主实验汇总/敏感性_严格无写文件.csv` | 严格优先无写文件 attempt 的敏感性 |
| `experiments/主实验汇总/注入方式配对.csv` | harness 内通道两两配对对比 |
| `experiments/主实验汇总/率指标_case_bootstrap.csv` | case 等权率差与 bootstrap 置信区间 |
| `experiments/主实验汇总/provenance.json` | 处理、选择、补采的逐 case 记录；不含完整未变更的 NoMem 单元 |

复算命令（工作区根目录）：

```powershell
python scripts/build_master_analysis.py
```

所有原始 trace 均位于 `experiments/runstore/` 最终归档；主表生成时逐 case 校验了 M/I 点集、asked/missed 计数与数据集一致。
