# 命令与数据

安装 Python 3.11+ 和 uv，或使用已有完整依赖的 Python 并设置 YATN_USE_PYTHON=1。启动器相对自身定位安装包，使用调用者的工作目录解析用户路径。以下示例中的 SKILL_DIR 由宿主按实际安装路径设置。

```sh
python3 "$SKILL_DIR/scripts/launch.py" start job-1 scan --single-agent --input input.json --mode offline --output run --jobs 1
python3 "$SKILL_DIR/scripts/launch.py" status job-1
```

普通 scan 默认使用当前助手，忽略其他工作流留下的 YATN_AGENT_COMMAND 和 YATN_MODEL。无需模型 API、厂商命令或多 Agent 调度。当前助手按 [核查清单](review.md) 填写 reviews.json 后，在同一工作目录运行第二阶段。两次均沿用用户选择的模式，以下示例为本地自留。

```sh
python3 "$SKILL_DIR/scripts/launch.py" start job-2 scan --single-agent --input input.json --mode offline --output run --jobs 1 --reviews run/reviews.json
python3 "$SKILL_DIR/scripts/launch.py" status job-2
```

每次启动使用新目录，响应在 job-1/response.json。状态查询立即返回，后台进程被宿主清理时检查进程和日志，不要重复提报或提交 PR。支持持续运行的终端也可用 `uv run --no-project --python ">=3.11" --with-requirements "$SKILL_DIR/requirements.txt" python "$SKILL_DIR/scripts/yatn.py"` 接以下子命令。整篇处理可能超过 30 秒。

- `--jobs 1..4` 控制论文并发，默认值与上限均为 4。实测 8 并发会增加学术接口限流及模型快筛超时。PyMuPDF 默认主解析，`--grobid` 才向 GROBID_URL 发送 PDF。CCF 与 ICORE2026 查包内 venues.json。目录未知留空。
- 将 job、run 放在内置盘，YATN_CACHE_DIR 和 YATN_TEMP_DIR 可指向本机专用缓存及已创建的临时目录。不同账户、不同私密资料请隔离缓存。uv 缓存可用 UV_CACHE_DIR 设置。
- 仅在用户明确指定外部复核时去掉 `--single-agent` 并选用适配器。内置 `--agent-command codex`、`antigravity`（可执行文件 agy）、`zcode`、`kimi` 使用各自 CLI 的本地订阅登录。先在该客户端登录、选择允许的模型并验证可用额度。Zcode 沿用本地选中的模型，不要给它设置 YATN_REVIEW_MODEL 或 YATN_FAST_MODEL。也可显式选 `openai`、`gemini` 并配置对应 OPENAI_API_KEY、GEMINI_API_KEY 和 YATN_REVIEW_MODEL。YATN_FAST_MODEL 可指定同一服务的快筛模型。只有用户授权的模型才可接收论文摘录与代码片段，可能产生模型费用。自定义命令仍接收 review.json 与 reviews.json 两个绝对路径。
- CLI 快筛预算 90 秒，深核 300 秒。HTTP 模式快筛预算 30 秒，深核 240 秒，异常或材料存疑送深核，接口异常保留日志待重试。模型只收到有限摘录，缺原始图表或代码时按需回查。partialRefs 是未达到双源验证的引文数，含未检索项，需结合 referencesTotal、references、请求日志和 citationReview 判断。单源匹配、双源匹配和内容核实分别记录。

输入示例使用合成查询值，需要替换为本次任务的实际信息。

```json
{
  "personName":"测试作者甲",
  "school":"模拟大学",
  "program":"模拟奖学金甲",
  "time":"2026",
  "paper":"合成测试论文甲"
}
```

- `programs --output programs.json` 输出 68 条调研记录。可按关键词过滤。p001 到 p068 对应 PRD §4.2 的行号。
- `roster --input raw.json --output roster.json` 读取上述对象数组。每条可带 programId、sources、advisor、degree、department、schoolAliases、orcid、dblpPid、startYear、topics、coauthors。sources 为对象数组，每条包含 url、kind 和可选 origin。kind 取 official、authority、self、community。转载须同填原始 origin。缺来源类型时保留 sourceUrls，待补证据。
- `batch --input roster.json --output batch` 对已确认名单批量检索，写出 results.json、errors.json 和每人独立目录。正向入库使用 results.json，不参与共建排行。
- `search --input input.json --base-url "$YATN_BASE_URL"` 调用同站 /api/persons/search、全景、报告、证据。站点也提供对应 MCP 工具 search_person、get_person_panorama、get_paper_report、get_evidence。
- `report --input request.json --output receipt.json` 在站内查重后通过本机 gh 提交公开工单。完整示例见下方。核对目标仓库和 `gh auth status`，不得将令牌写入输入或发给站点。
- `issues` 分页列出开放的核查 Issue。使用 `claim --issue 123 --output input.json` 留下认领评论，再用这个文件扫描。公开说明和评论不进入核查输入或日志。关联 PR 正文使用 `Closes #123`，合并后在原 Issue 查看汇总和站内链接。
- `scan --mode co-build --input input.json --output run` 使用当前 Agent 复核后再追加 `--reviews run/reviews.json`。通过 gh 当前账号向 SlientLake/you-are-the-next 发起 PR。可设置 GITHUB_REPO 或传入 --repo OWNER/REPO。先检查 gh auth status。失败时保留本地报告，先检查远端分支与已建 PR。
- `worker --output queue --poll 15` 仅通过 WORKER_TOKEN 处理遗留任务，不能领取或直接结算 GitHub 工单。无新任务时按秒等待，省略 --poll 仅尝试一次。收到 pending_review 后由当前 Agent 完成核查，用同一目录追加 `--reviews queue/reviews.json`。正常完成时上传结果并保存回执。面向社区的公开认领使用 claim 与共建 PR。异常时调用 release 重新排队。可设置 YATN_AGENT_COMMAND，由本机当前 Agent 的适配命令接收两个文件路径（review.json、reviews.json），按逐篇检查表读前者并写后者，自动执行同一流程。未指定适配命令时保留人工会话中的当前 Agent 深核流程。
- `--sources dblp,semantic_scholar,openalex,arxiv,orcid,crossref,openreview,pdf,github` 限定来源。默认使用所有已配置来源。`--limit` 和 `--ref-limit` 仅用于抽样与调试，抽样结果须标明覆盖范围。每个目录复用已请求的缓存，复查外部最新状态请另开输出目录。

可选连接参数包括 OPENALEX_API_KEY（或 OPENALEX_KEY）、S2_API_KEY（或 SEMANTIC_SCHOLAR_API_KEY）、OPENREVIEW_TOKEN、CONTACT_EMAIL（OpenAlex、Crossref 与 Unpaywall）、IEEE_API_KEY、SERPAPI_KEY（配置时会使用该服务）、GROBID_URL（默认 http://127.0.0.1:8070）。站内查询与提报用 YATN_BASE_URL。公开贡献者取 GitHub 身份。扫描报告中的模型名取当前 Agent 实际提供的信息。

## 公开提报

以下是合成示例。只在用户已选择公开提报时提交，确保每个字段都适合公开。只须提供 personName 和至少一篇 paperTitles。school、program、year（入选年份）和 publicProblem 均可独立省略，不要自动转入原有私密说明、联系方式和图片。

```json
{
  "personName":"测试作者甲",
  "school":"模拟大学",
  "program":"模拟奖学金甲",
  "year":"2026",
  "paperTitles":["合成测试论文甲"],
  "publicProblem":"表 2 的样本数与附录用了不同的统计范围，请核对。"
}
```

当 status 为 duplicate 时直接查看 person、panorama。已关联的工单或 GitHub 中发现的同编号工单返回 duplicate=true 和原链接。只有 GitHub 建单成功才返回 created。网络中断时脚本只回查一次，不自动重发，无法确认时按 requestId 核对仓库后再决定是否继续。避免在多个终端同时提交同一提报。公开工单的进度和评论由 GitHub 管理。
