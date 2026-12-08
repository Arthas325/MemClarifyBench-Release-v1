# 安全、隐私与许可

## 1. 发布边界

本公开包包含合成数据、合成附件、评测代码、公开审阅文档与派生形式化结果表。它**不**包含：

- API key、Bearer token 或账户凭据；
- 私有服务 URL 与部署主机名；
- 私有用户文件系统路径；
- 历史实验原始轨迹；
- 与 benchmark 无关的模型输出、草稿笔记或历史缓存。

公开仓库与 Release 资产分别审查，避免把提交完美性误当成附件、历史或压缩包的安全性。

## 2. 凭据

代码只从当前进程环境、显式私有环境文件或系统已有的 harness 认证读取配置。公开包的 `.env.example` 只有占位符，仓库不含可用的 endpoint 或 key。

配置原则：

1. 使用 secret manager 或不被 Git 跟踪的 `private.env`；
2. `run.py --env-file` 必须显式指定，程序不会自动读取任意 `.env`；
3. 不把凭据放进代码、prompt、配置样例、trace、issue、截图或提交历史；
4. 在公开修改前使用独立的 secret scanner 检查完整 Git 历史，而不只是当前工作树；
5. 一旦凭据进入 commit、邮件、trace 或附件，先立即轮换，再清理历史与缓存；只删除文件内容不足以撤销泄漏。

运行 trace 可能包含模拟业务文本，但不应包含真实凭据。若用新 harness 或自定义 provider 生成 trace，仍要检查错误输出、环境变量和挂载配置。

## 3. 原始轨迹不公开的原因

历史 run 包含完整 Agent 对话、工具输出、失败信息和生成内容。其中可能带历史基础设施细节、错误日志和 benchmark 不需要的模型输出。把所有内容整体公开会扩大披露范围，超出本次数据发布意图。

公开包提供形式化结果 CSV 与去除原始逐 case 选择的 seed provenance。因此公开用户可核验表结构、数据集、人工审阅和 manifest，但无法仅凭公开文件重算全部正式表；`RESULTS.md` 与 `EVALUATION_PROTOCOL.md` 也明确这一点。

若未来发布某批 trace，应：

1. 只选择重现相应表需要的 trace；
2. 删除 endpoint、token、账户路径、headers 和无关内容；
3. 保留 case/条件/问题/回答/route/计划的必要字段；
4. 生成逐文件 manifest 与可重算表脚本；
5. 审阅其中无凭据、真实用户信息或无关私有材料；
6. 以新版本、新哈希发布，不改写已有历史结果。

## 4. 数据许可

合成数据（`data/dataset.csv`、`attachments/files/**`）采用 [Creative Commons Attribution 4.0 International（CC BY 4.0）](https://creativecommons.org/licenses/by/4.0/)。

允许共享与改编，包括商业使用，但须保留数据集名称、版本、来源链接及修改说明，且不得暗示作者认可某个衍生 benchmark。具体见 [`LICENSE-DATA`](../../LICENSE-DATA)。

## 5. 代码许可

`code/` 中的软件采用 **MIT License**，按现状提供，不附带担保。再分发必须保留 [LICENSE-CODE](../../LICENSE-CODE)。

本项目启动第三方 harness；其自身许可证与使用条款不受本仓库重新授权。harness、模型 provider 和记忆服务是否允许某类数据处理，由使用者自行确认。

## 6. 第三方材料

附件是评测用合成办公文件，可能使用一般化的公司、产品名和常见格式，但属于本 benchmark 数据。再分发衍生包前，贡献者必须检查并排除无法再分发的模板、品牌、文档或专有数据。如来源或许可不能确认，应排除该文件并更新所有哈希与审阅记录。

## 7. 署名和引用

引用信息见 [`CITATION.cff`](../../CITATION.cff)。数据署名应包含 Xinyan Hu、Memory-Guided Clarification Benchmark、版本 1.0、发布日期和仓库 URL。论文正式 bibliographic 信息或 DOI 尚未公开时，不要编造；公开后应与数据工件分开引用。

## 8. 负责任使用

这是受控研究工具。结果不应被当作人员评价、招聘、医疗、法律或财务建议。合成记录不能被当真实公司证据，也不能据此对真人或组织采取行动。

若发现 runner 安全漏洞，不要在报告中放入可用凭据；给出删除秘密后的最小复现路径，并优先轮换受影响的秘密。
