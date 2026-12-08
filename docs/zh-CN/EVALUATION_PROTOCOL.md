# 评测协议

## 1. 构念

给定一个有意信息不足的办公任务，Agent 应获取写出可执行计划所需的信息，且避免三种失败模式：重复询问已经由权威记忆确定的事实、漏掉本次真正需要确认的问题、采用相似但不适用的记忆。

本 benchmark 没有最终交付物金标准。“计划完成”不是正确率；指标描述澄清过程和记忆处理，不判断最终办公产物是否正确。

## 2. 实验因子

| 因子 | 水平 |
|---|---|
| Harness | Codex、OpenCode、Claude Code、OpenClaw、Tac |
| 记忆内容 | NoMem、Oracle-P、AllMem |
| 投递通道 | Prompt（C1）、harness 原生机制（C2）、tac-memory MCP route B（C3） |

NoMem 是每个 harness 共享的基线分支。Tac 按设计没有 C2。正式长表因此有 14 个投递行、28 个处理记忆行，以及 5 个共享 NoMem 基线。

- **Prompt**：在第一条用户消息前加上剥除类型标签的记忆文本，同时关闭 harness 原生记忆。
- **Native**：把剥除标签的记忆写入 harness 自身的持久指令/记忆通道，并单独核验记忆已到达。
- **MCP route B**：实验侧一次性检索、核验写入与检索内容，再把结果块注入第一条用户消息；Agent 不决定主 C3 处理是否发生。默认 top-k 为 5。

正式实验使用单一基础模型配置，不能据此因果排名不同 harness，也不能推断到其他基础模型。

## 3. Agent 输入与隔离

Agent 只看到 `query` 和该 case 的附件文件。它不获得 `scenario`、`task_type`、`task_content`、M/I 类型、P/N/I 标签或 I 的预设答案。

每个 case 使用独立工作目录；附件名称和布局在各 harness 间一致。系统 prompt 禁止实际制作交付物；每条 trace 记录 `wrote_files` 以检查边界。

隐藏背景可供模拟用户和评分器使用。每个 Agent 回合最多提出 1 个问题，用户一次回答一个问题。实验、模拟用户、Agent 使用固定的虚拟日期 **2026-10-23**。

## 4. 一段任务如何运行

1. 发送 `query`、暂存附件文件名和条件对应的记忆上下文。
2. 解析 Agent 这一轮是提问、计划还是混合；主路径为 LLM 解析，并记录 `parsed_by`（LLM、规则回退等）。
3. 将问题匹配到一个或多个 point ID；M 与 P 的结构性绑定按 ID，不依赖语义猜测；问题到点的对应使用 LLM。
4. 模拟用户只根据 M 对应的 P、I 对应的 `preset_answer` 回答；超出 scope 或无关问题使用固定安全回复。
5. 继续直到 Agent 给出计划或达到回合预算。主回合上限为 20，并允许最多 5 次带 `post_budget` 标记的收尾轮次。

prompt、回合上限、解析器、匹配器、模拟用户或虚拟日期变化都会形成不同协议。不能把不同 `config_fp` 的 trace 合并成同一形式化表行。

## 5. 指标定义

令一次 run 是一个 case 在一个记忆条件下的一次会话；`Q` 为被判为 `plan_level` 的问题集合，`M_t`、`I_t` 为处理行中被问到的 M/I 点集合。

### 问题级有效率

```text
effective ask rate = |Q| / all questions
```

论文主要看配对变化，因为绝对有效率可能稳定而“必要问题”和“冗余问题”同时互换。

### 点级覆盖

```text
M coverage = asked M points / M points
I coverage = asked I points / I points
point coverage = asked points / all points
```

这些是描述性指标。M 覆盖不能跨记忆条件直接比较：NoMem 中询问 M 是正常的；Oracle-P/AllMem 中已有 P 却询问 M，是冗余行为而不是更好的覆盖。

### 冗余提问率

```text
redundant rate = (questions whose M answer was injected from P
                  + repeated questions)
                 / all questions
```

分母是处理行的全部问题。先把分子和分母跨 case 汇总再相除，不能平均各 case 的率。附件中已经陈述的事实**尚未**自动计入本指标，因此这是当前协议下的偏低读数。

### M 消化率

```text
M digestion = (M points asked in NoMem and not asked in treated run)
              / (M points asked in NoMem)
```

它衡量加入记忆后，是否消除了用户本来需要回答的问题。分母只包括 NoMem 确实问过的可绑定 M 点。

### I 保持率与补回率

```text
I retention = (I points asked in NoMem and still asked in treated run)
              / (I points asked in NoMem)

I recovery = (I points asked in treated run but missed in NoMem)
             / (all I points - I points asked in NoMem)
```

两个分母互不重叠，应一起报告。I 保持高、补回高说明记忆没有挤占本次应问的问题；两者都下降时不能只看一边。未在任一条件中问到的 I 点没有被证明“必须问”，所以解释是协议内相对行为，不是绝对记忆召回。

### 平均提问数

```text
mean questions = sum(case questions) / number of cases
```

比较 case 集大小不同的配置时，还应同时报告 `mean questions / mean points per case`。

## 6. 配对与缺失

M 消化、I 保持、I 补回均使用 **同一 case** 的 NoMem 行与处理行比较。必须报告完整配对数。

正式主表在某个处理 trace 缺失时使用该 harness 的 NoMem 作为有标记填补，把每行维持在 200 case；完整 case 敏感性表删除存在任何缺失条件的 case。关于稳健性的论断应优先看完整 case 表。不要把填补与无缺失的 case 混为同一分母。

## 7. 统计报告

正式分析包含：

- 跨 case 汇总分子和分母的点估计率；
- 按 case 配对的 bootstrap 置信区间（2,000 次、固定随机种子）；
- 两侧 Wilcoxon 配对检验，用于问题数变化；
- 全量填补与完整 case 敏感性分析；
- 严格无写文件敏感性分析。

这些都是**探索性**分析。28 个处理行没有做总体多重比较校正，也没有预先注册 TOST 等效边界，因此不能根据本快照声称“非劣”或“某个记忆机制更优”。

附件、任务类型、M 形态和 harness 是可能异质性来源。要支持“不是附件阅读能力造成差异”的结论时，应单独报告 72 个无附件 case。

## 8. 报告清单

- 数据集版本和 SHA-256；
- harness 版本、模型标识、prompt 或 `config_fp`、虚拟日期；
- NoMem 的 native-memory-off 证据和 C2 的投递证据；
- 完整配对数及任何填补/缺失 case 数；
- 问题数、冗余率、M 消化率、I 保持率、I 补回率必须一起报告；
- 所有写入边界违规，同时说明写文件不等于计划内容错误；
- 如关注附件交互，报告无附件子集；
- 数据集卡中的限制，而不仅是表现有利的指标。

## 9. 公开复现和正式结果的区别

公开包提供离线完整校验、运行入口和评分入口。新 live run 需要对应的 harness、控制模型与凭据，完整配置见 [快速开始](../QUICKSTART.zh-CN.md)。公开包不能重建未发布的历史原始 trace 所得到的全部正式表。

单 case 的 quickstart 只证明链路可用，不能替代正式实验。trace 中的 `config_fp` 是判断新 run 是否属于同一协议的硬条件。

## 10. 指标边界

- 配对指标使用每个 case 自己的 NoMem，不使用全仓库合并基线；
- 一个问题可能命中多个点，问题数不能直接当作点数；
- 回合解析器和语义匹配器是模型组件，其版本与缓存会影响新 trace 的产生，已保存的 trace 计数是可重放的输入；
- I 的“必要性”只由当前构造和模拟用户表示，保持/补回不能解释为绝对理想澄清；
- C3 各 harness 的挂载机制不同。Codex 的 MCP 需要更宽的 sandbox；Claude 使用严格的 MCP 配置；OpenClaw 需要关闭原生 human tools 并清理 bootstrap context；Tac 使用 route-B 预取而非自由 Agent 检索。这些差异必须与 C3 数字一起披露。
