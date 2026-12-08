# 发布与维护

主地址：[`Arthas325/MemClarifyBench-Release`](https://github.com/Arthas325/MemClarifyBench-Release)。此仓库是公开 benchmark 的主入口，并承载 Releases 的版本资产。

当前 `main` 的文档与在线运行入口提交为 `757089dea2b499de99f14e1b79a9f07c90701cc0`，GitHub Actions run [47057869473](https://github.com/Arthas325/MemClarifyBench-Release/actions/runs/47057869473) 在 Python 3.12、3.13 上通过。已发布的不可变版本标签仍为 `v1.0.0`（提交 `9374e88`）；`v1.0.0` Release 归档不会随 `main` 文档更新而被重写。若需要以新的在线运行入口形成新的不可变归档，应另发一个明确版本（如 `v1.0.1`），不要静默移动旧 tag。

论文投稿期更面向审稿人的本地归档应单独保存；不要把内部来源映射、历史原始轨迹、发布协调文件、凭据或 ZIP 副本提交到 GitHub Git 树。

## 1. 条目

| 项目 | 位置 |
|---|---|
| 快速开始（英文 / 中文） | [`docs/QUICKSTART.md`](../QUICKSTART.md) / [`docs/QUICKSTART.zh-CN.md`](../QUICKSTART.zh-CN.md) |
| 中文文档索引 | [`docs/zh-CN/README.md`](README.md) |
| 数据集卡 | [`docs/DATASET_CARD.md`](../DATASET_CARD.md) |
| 评测协议 | [`docs/EVALUATION_PROTOCOL.md`](../EVALUATION_PROTOCOL.md) |
| 复现说明 | [`docs/REPRODUCTION.md`](../REPRODUCTION.md) |
| 结果说明 | [`docs/RESULTS.md`](../RESULTS.md) |
| 许可 | [`docs/SECURITY_AND_LICENSING.md`](../SECURITY_AND_LICENSING.md) |
| v1.0.0 公开归档 | GitHub Releases，tag `v1.0.0` |

## 2. 公开前验证

从全新 clone 运行：

```bash
python verify_release.py
python -m code.scripts.check_dataset
python -m unittest discover -s code/tests -v
python run.py runner.par_batch --cases 1 --conditions NoMem --agent codex --check --jobs 1
```

以上均为离线检查。GitHub Actions 在 Python 3.12、3.13 上重复这些检查；文档修改不能代替这些检查。

在线配置在提交前至少运行一次：

```bash
python run.py --env-file private.env runner.par_batch \
  --cases 1 --conditions NoMem --agent codex --probe --jobs 1
```

预检只用控制端点，不调用被测 Agent；真正双条件实跑则按[快速开始](../QUICKSTART.zh-CN.md)执行。不要把含凭据的 `private.env` 或 live trace 提交到源码树。

## 3. 后续版本

正常 clone 主仓库并修改：

```bash
git clone https://github.com/Arthas325/MemClarifyBench-Release.git
cd MemClarifyBench-Release
git switch -c docs/quickstart-zh
```

进行修改后：

1. 跑离线校验与至少一次已配置 live probe；
2. 生成新的 `MANIFEST.json` 与 `SHA256SUMS.txt`；
3. 在 CI 通过后提交并合并；
4. 发布新 tag 与 GitHub Release，不要重写已发布的 `main` 或改用已有 tag。

文档小改也可通过 GitHub web editor 完成，但同样要让 Actions 通过。

ZIP 不进入 Git 工作树。发布 Release 时，把通过 SHA-256 校验的 ZIP 和哈希 sidecar 作为 release assets 上传。

## 4. 版本与 manifest

`MANIFEST.json` 覆盖公开 Git 树中的文件；`SHA256SUMS.txt` 还列出 manifest 本身。重新生成：

```bash
python code/scripts/build_public_manifest.py
```

代码、Markdown、YAML、JSON 使用 LF 规范化校验；数据集 CSV 的 UTF-8 BOM/CRLF、`data/**/*.json`、附件、审阅文件和形式化结果按精确字节校验。不能为了让 CI 过而转换附件、数据行尾或 Office 文件内容。

## 5. 数据和行为变更

以下变化必须产生新数据集版本、新哈希、重跑检查，并更新人工审阅声明：

- 修改 `dataset.csv` 或 M/P/I 绑定；
- 替换合成附件；
- 改变 prompt、虚拟日期、回合预算、模拟用户或主评分器；
- 改变 P/N/I 或 M/I 的定义。

旧版冻结文件不得原地替换。运行配置变化可以产生新结果版本，但不得伪装成原正式表的重跑。`results/formal/` 只通过明确授权的历史归档重建流程改写，普通公开运行输出到 `reproduction/generated/actual/`。

## 6. 凭据与隐私检查

提交之前：

- 检查 `.env*`、私有环境文件和本机路径不在 Git 跟踪列表；
- 对完整 Git 历史运行 secret scanner；
- 检查 Office 文件的元数据与公式、CSV 的隐藏说明和 PDF 附件；
- 不复用历史 run 中的私有 endpoint、代理 token 或用户目录；
- Release ZIP 是独立资产，也要单独扫描和校验。

若秘密已经提交，先轮换，再清理历史。简单删除文件并新增一个 commit 并不足够。

## 7. 仓库与归档设置

- 在主仓库开启分支保护，避免覆盖已发布历史；
- 主题建议：`benchmark`、`clarification`、`agent-memory`、`office-agents`、`reproducible-research`；
- 仓库描述应指明 benchmark 与版本；
- 混合数据/代码许可已在文档说明，GitHub 自动识别可能只显示一种，以两个 LICENSE 文件与 README 为准；
- 正式论文、作者信息和 DOI 可用后再更新 CFF 与引用，不要先填虚构元数据；
- Release 与 CI 通过后，用 Zenodo 或同类服务归档精确的 tag 状态并获取 DOI。

## 8. 与审稿人归档的边界

GitHub 公开仓库定位为：

- 数据集和附件；
- 运行、校验和评分入口；
- 开源评测协议、结果和局限；
- 可配置的 quickstart。

本地审稿人归档另强调：

- 论文中的具体证据映射；
- 内部构建与来源追溯；
- 不进入公开 Git 的原始材料。

两版共享同一冻结数据与已发布数字，但不应让公开 Git 仓库承载审稿人私下材料。也不应以“公开源码”为理由隐瞒结果表无法由公开轨迹单独重算这一事实。
