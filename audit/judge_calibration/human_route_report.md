# 主实验路由口径下的人工审查结果

> 范围：问题路由 relation/level。点级 M/I 匹配暂不纳入。

## 结论

- **主要可用于支撑 plan_level 二分判定。** 人工映射后与实际路由在 plan_level 上的边际几乎相同（62% vs 66%，McNemar p=0.652）；双方共判 plan_level 42 条，router 对人工 plan_level 的 recall 为 67.7%，人工对 router plan_level 的 precision 支持为 63.6%。
- **不能宣称四类细分已被人工验证。** 四类完全一致率只有 49.0%，四类 Cohen's κ=0.042；router 对人工 out_of_scope 的 recall 仅 41.2%，对人工 detail_level 的 recall 为 0%。router 倾向把非 plan_level 问题归入 out_of_scope，而人工 detail 的 21 条中 14 条被router 记作 plan_level。
- **有效提问率的点估计看起来接近，但逐条支持率低。** 人工映射后样本 plan_level 有 62 条，实际 router 有 66 条；双方同时判为 plan_level 只有 42 条。在人工 plan_level 条目上按主实验分子口径重算，样本有效提问率为 42.0%；该样本来自 100 个不同 case、每案 1 条，不能直接替代正式全量的 60.1%。
- **论文中的边界：** 可写“人工审查在总体 plan_level 比例上支持主实验口径”，但不能写“四类路由及细粒度计划层级已经被人工验证”。

## 结果

| 指标 | 结果 |
|---|---:|
| 人工映射后 `plan_level` | 62/100（62.0%） |
| 实际 router `plan_level` | 66/100（66.0%） |
| 双方都判 plan_level | 42 |
| 人工 plan_level 被 router 保留 | 67.7% |
| router plan_level 得到人工支持 | 63.6% |
| 人工有效提问率（样本） | 42.0% |
| 正式全量有效提问率（现有 router） | 60.1% |
| 四类完全一致率 | 49.0% |
| 四类 Cohen's κ | 0.042 |
| 四类 Gwet's AC1 | 0.384 |
| plan_level 二分 McNemar 精确 p | 0.652 |

## 混淆矩阵

行为人工映射，列为实际 router。

| 人工 \ router | plan_level | detail_level | out_of_scope | off_topic |
|---|---:|---:|---:|---:|
| plan_level | 42 | 1 | 19 | 0 |
| detail_level | 14 | 0 | 7 | 0 |
| out_of_scope | 10 | 0 | 7 | 0 |
| off_topic | 0 | 0 | 0 | 0 |

## 分类表现

| 路由标签 | 人工数 | router 数 | TP | FP | FN | Precision | Recall | F1 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| plan_level | 62 | 66 | 42 | 24 | 20 | 0.636 | 0.677 | 0.656 |
| detail_level | 21 | 1 | 0 | 1 | 21 | 0.000 | 0.000 | NA |
| out_of_scope | 17 | 33 | 7 | 26 | 10 | 0.212 | 0.412 | 0.280 |
| off_topic | 0 | 0 | 0 | 0 | 0 | NA | NA | NA |

## 映射口径

- 高置信度 `essential` / `useful` → `on_point + plan_level`
- 低/中置信度 `essential` / `useful` → `detail_level`
- `detail` → `detail_level`
- `redundant` / `irrelevant` → `out_of_scope`

## 解释边界

- 100 条来自 100 个 case，每案 1 条，因此样本比例不等于正式 43,069 个问题的总体有效提问率。
- 该映射在人工标注完成后确定，属于事后重编码；不是新的独立标注。
- router 的 `out_of_scope` 定义为“不命中预置模糊点”，人工的“值得问”表示计划价值；两者相关但不是同一构念。
- 点级 M/I 匹配、P 记忆覆盖和冗余率不在本报告范围内。
