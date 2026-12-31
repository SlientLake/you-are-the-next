# 命令与数据

建议使用 Python 3.11 或更高版本。在技能目录中运行以下命令，示例使用 macOS 或 Linux。

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python scripts/yatn.py --help
```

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
- `scan --mode co-build --input input.json --output run` 使用当前 Agent 复核后再追加 `--reviews run/reviews.json`。通过 gh 当前账号向 SlientLake/you-are-the-next 发起 PR。可设置 GITHUB_REPO 或传入 --repo OWNER/REPO。先检查 gh auth status。失败时保留本地报告，先检查远端分支与已建 PR。
- `worker --output queue --poll 15` 以 WORKER_TOKEN 从站内领取提报。无新任务时按秒等待，省略 --poll 仅尝试一次。收到 pending_review 后由当前 Agent 完成核查，用同一目录追加 `--reviews queue/reviews.json`。正常完成时上传结果、保存回执，网站发信。异常时调用 release 重新排队。可设置 YATN_AGENT_COMMAND，由本机当前 Agent 的适配命令接收两个文件路径（review.json、reviews.json），按逐篇检查表读前者并写后者，自动执行同一流程。未指定适配命令时保留人工会话中的当前 Agent 深核流程。
- `--sources dblp,semantic_scholar,openalex,arxiv,orcid,crossref,openreview,pdf,github` 限定来源。默认使用所有已配置来源。`--limit` 和 `--ref-limit` 仅用于抽样与调试，抽样结果须标明覆盖范围。每个目录复用已请求的缓存，复查外部最新状态请另开输出目录。

可选连接参数包括 OPENALEX_API_KEY、S2_API_KEY、OPENREVIEW_TOKEN、CONTACT_EMAIL（Crossref 与 Unpaywall）、IEEE_API_KEY、SERPAPI_KEY（配置时会使用该服务）、GROBID_URL（默认 http://127.0.0.1:8070）。站内查询与提报用 YATN_BASE_URL。公开贡献者取 GitHub 身份。扫描报告中的模型名取当前 Agent 实际提供的信息。
