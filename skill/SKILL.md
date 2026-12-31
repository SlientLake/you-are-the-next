---
name: you-are-the-next
description: 查站内论文与证据、提交核查请求，或检索论文并逐篇核查。可选择仅保留本地报告或通过 GitHub PR 共建。
---

# You Are The Next

启动扫描前先让用户选择是否回传，已明确时沿用。离线仍访问学术来源，报告和日志只存本地。共建执行相同扫描，完成后通过当前 gh 登录账户提交公开 PR。PR 需经审核合并才会计榜。查询、提报与认领有各自的联网行为，离线扫描不会自动触发这些操作。

在本目录创建独立环境并安装 requirements.txt，见[命令与数据](references/commands.md)。每个对象使用独立输出目录。以下命令用该环境的 Python。

## A 查站内

input.json 含 personName、program、time、paper 至少三项，计划与时间分别计数。paper 可为题名、DOI 或 arXiv 链接。可选 school、orcid、dblpPid、nameVariants、sourceUrls 等。运行 `python scripts/yatn.py search --input input.json`。仅查询站内记录，不计榜。候选多时展示学校、年份和论文线索再定位。

## B 提报他人

仅在用户选择提报时运行。私有 request.json 须含 personName、school、program、year、paperTitles 数组、email，可选 problem，保存在公开仓以外。先说明人名、学校、计划、年份、论文名和工单号会公开。运行 `python scripts/yatn.py report --input request.json`。站点先查重并私存联系方式，新增请求再由 gh 创建脱敏 Issue。检查 requestId 与 issueUrl，公开环节失败要分别说明。不得把邮箱、问题原文或私图带入公开区。

## C 自扫或认领

1. 若用户选择认领，先用 `python scripts/yatn.py issues` 列出开放工单，再运行 `python scripts/yatn.py claim --issue 123 --output input.json`，此操作会在 GitHub 留下认领评论。自扫直接准备与 A 相同的输入。
2. 按[来源与消歧](references/sources.md)补名单，必要时用 `python scripts/yatn.py programs --filter 关键词` 查计划。运行 `python scripts/yatn.py scan --mode offline --input input.json --output run`。共建改用 `--mode co-build`，可追加 `--roster roster.json`。核对 run/identity.json 的候选和排除项，不将同名人论文计入成果。
3. 按[完整核查清单](references/review.md)读取 run/review.json、run/steps.json、原文与代码，逐篇填写 run/reviews.json。选装包还需按文末各指南执行相应专项复核。底座保留六步扫描，选配模块细化专项检查；没有充分材料就保持未定级。记录实际模型、版本、静态比对与实际运行情况。
4. 原命令追加 `--reviews run/reviews.json`。未完成的报告说明具体缺口。共建会上传公开结果、证据与扫描日志，在 run/receipt.json 检查 PR 网址和 pending_merge。仅从认领输入或显式 --issue 关联工单。不得把创建 PR 报作上线。
5. 汇报去重统计、来源链接、逐项证据、页码和可解决性。保留 run/result.json 与扫描记录。
