---
name: you-are-the-next
description: 查站内论文与证据、提交核查请求，或由当前助手独立检索论文并逐篇核查。可选择仅保留本地报告或通过 GitHub PR 共建。
---

# You Are The Next

自有 Skill 和核查模块采用 [MITNC-1.0](LICENSE)。外部工具遵守各自许可。

## 由当前助手独立完成

使用当前对话中的一个 Agent 即可，包括具备相应工具的自建助手、WorkBuddy、ZCode 等。按能力接入，无需识别客户端品牌。读取完整安装包，确认能读写工作目录、运行 Python 和访问所需文献。缺少能力时指出具体缺口。脚本和选装指南是你使用的工具，不要创建子 Agent、调用其他助手、要求另装模型客户端或让用户手填核查稿。用户只需用自然语言提供线索、选择回传方式。

**只有 MCP，没有 Shell**时，连接站点 `/api/mcp`。按 search_person → get_person_panorama → get_paper_report → get_evidence 查公开记录。四个工具只读。提报指向站点表单，扫描、认领和提交 PR 需切换到具备文件和 Shell 的客户端。不得声称已在纯 MCP 环境运行 Python。

启动扫描前先让用户选择是否回传，已明确时沿用。离线仍访问学术来源，报告和日志只存本地。共建执行相同扫描，完成后通过当前 gh 登录账户提交公开 PR。PR 需经审核合并才会计榜。查询、提报与认领有各自的联网行为，离线扫描不会自动触发这些操作。

从当前加载的 SKILL.md 获取所在目录的绝对路径，记为 SKILL_DIR。所有输入、输出路径均相对于用户的工作目录或使用绝对路径。无需切换目录。按[命令与数据](references/commands.md)选择 uv 自动装依赖或已配好依赖的 Python。每个对象和每次启动用独立目录。下文的启动命令在 POSIX Shell 中使用已设好的 "$SKILL_DIR"，Windows PowerShell 使用同名变量并可将 python3 换成 py -3。

用 `python3 "$SKILL_DIR/scripts/launch.py" --help` 查看用法，`start --help` 查看可用命令。用 `python3 "$SKILL_DIR/scripts/launch.py" status JOB` 查询状态，将 JOB 换成本次启动目录。每次只查一次，不在 Shell 内循环等待。首次安装也在后台运行。exited 仅表示命令正常退出。只读需要的输出字段，长 JSON 按工作键筛选，失败看 JOB/run.log。

## A 查站内

input.json 含 personName、program、time、paper 至少三项，计划与时间分别计数。paper 可为题名、DOI 或 arXiv 链接。可选 school、orcid、dblpPid、nameVariants、sourceUrls 等。运行 `python3 "$SKILL_DIR/scripts/launch.py" start job-search search --input input.json`。仅查询站内记录，不计榜。候选多时展示学校、年份和论文线索再定位。

## B 提报他人

仅在用户选择公开提报时运行。request.json 只必填 personName 和非空 paperTitles 数组。school、program、year 可各自选填。先说明 GitHub Issue 将公开这些已填写的字段和工单编号。用户明确同意公开的补充描述放入 publicProblem。旧版 problem、联系方式和图片不会上传，也不得把旧反馈自动改成公开描述。不要在任一公开字段中写入私人信息。

运行 `python3 "$SKILL_DIR/scripts/launch.py" start job-report report --input request.json`。站点先查重，已收录则展示个人全景，已建单则返回原 Issue。仅新草稿由本机 gh 复查编号后创建公开 Issue。检查 status、issueNumber 与 issueUrl，草稿或异常不代表提交成功。合并关联 PR 后，结果由 GitHub 在原工单通知，按需订阅该 Issue。

## C 自扫或认领

1. 若用户选择认领，先用 `python3 "$SKILL_DIR/scripts/launch.py" start job-issues issues` 列出开放工单，再运行 `python3 "$SKILL_DIR/scripts/launch.py" start job-claim claim --issue 123 --output input.json`，此操作会在 GitHub 留下认领评论。认领资料不全时先根据姓名和论文名核实学校、计划与入选年份，保留工单编号，补齐后再扫描。没有依据时保留待核。自扫直接准备与 A 相同的输入。
2. 按[来源与消歧](references/sources.md)补名单，必要时用 `python3 "$SKILL_DIR/scripts/launch.py" start job-programs programs --filter 关键词` 查计划。运行 `python3 "$SKILL_DIR/scripts/launch.py" start job-scan scan --single-agent --mode offline --input input.json --output run`。共建改用 `--mode co-build`，可追加 `--roster roster.json`。核对 run/identity.json 的候选和排除项，不将同名人论文计入成果。
3. 读取 run/result.json 的 scanLog.status。unresolved 时说明未确认的归属或材料。pending_review 是轮到你复核的中间状态，继续在本会话完成下步。按 run/review.json 的工作键逐篇读对应文件夹的 digest.md（≤15,000 字节），再按[完整核查清单](references/review.md)和所选模块核对原文、代码与 steps.json。脚本默认同时处理 4 篇论文，上限 4，避免学术来源限流和超时。资源受限时可用 --jobs 1 串行，核查始终由你完成。
4. 将各篇核查稿合并写入 run/reviews.json，保留原工作键、pdfHash 和已完成稿。记录实际模型及静态比对或实测范围，宿主未提供模型名时如实注明。复用原输入、模式、输出目录和参数，换启动目录 job-grade，追加 `--reviews run/reviews.json`。核对结果文件和未完成项，材料不足时列出缺口，不循环重跑。只有 complete 才算扫描完成。共建通过 run/receipt.json 检查 PR 地址和 pending_merge，已有回执不要重复提交。仅从认领输入或显式 --issue 关联工单。不得把创建 PR 报作上线。
5. 表格计算保留原始小数位并按理论舍入区间筛查。只有能够说明实质影响且有同版证据的 major 或 critical 项才判黄或红。尾差、无关笔误和正常近似写入 minorNotes。
6. 汇报去重统计、来源链接及逐项核查结果。每项用中文分类 type 和结论先行的 headline，配一句完整摘要 summary（≤36 字）。description 说明数据与结论之间的关系。每张截图独立写明页码、位置与红框内容，caption 不超过 20 字，避免复述正文。保留 run/result.json 与扫描记录。
