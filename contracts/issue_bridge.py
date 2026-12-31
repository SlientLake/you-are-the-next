"""Trusted Actions bridge: GitHub owns public discussion, the site owns private evidence."""
import hashlib
import hmac
import html
import json
import os
import re
import subprocess
from pathlib import Path
from urllib.parse import quote, urlsplit
from urllib.request import Request, urlopen

SITE = "https://you-are-the-next.vercel.app"
LABEL = "report-request"
COLORS = {"green": "通过", "yellow": "存疑", "red": "严重问题"}
REQUEST = re.compile(r"request_[a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12}")
CLOSE = re.compile(r"(?im)^\s*closes\s+#([1-9]\d*)\s*$")


def require(test, message):
    if not test:
        raise ValueError(message)


def github(repo, path, data=None, method=None):
    require(repo == os.environ["GITHUB_REPOSITORY"], "仓库与 Actions 环境不一致")
    cmd = ["gh", "api", "--hostname", "github.com", f"repos/{repo}/{path}"]
    if data is not None:
        cmd += ["--method", method or "POST", "--input", "-"]
    result = subprocess.run(cmd, text=True, capture_output=True, timeout=45,
                            input=json.dumps(data) if data is not None else None,
                            env={k:os.environ[k] for k in ("PATH","HOME","GH_TOKEN") if k in os.environ})
    require(result.returncode == 0, "GitHub 请求失败，请检查工单状态与 Actions 权限")
    return json.loads(result.stdout)


def signed(endpoint, doc):
    secret = os.environ.get("YATN_SECRET")
    require(secret and endpoint in ("issue", "merge"), "检查 YATN_WEBHOOK_SECRET 和目标接口")
    raw = json.dumps(doc, ensure_ascii=False, separators=(",", ":")).encode()
    signature = "sha256=" + hmac.new(secret.encode(), raw, "sha256").hexdigest()
    req = Request(SITE + "/api/github/" + endpoint, data=raw,
                  headers={"Content-Type": "application/json", "X-Hub-Signature-256": signature})
    with urlopen(req, timeout=45) as response:
        return json.load(response)


def fields_of(issue):
    require("pull_request" not in issue and issue["title"].startswith("[report-request]"),
            "只接受核查提报 Issue")
    text = issue.get("body") or ""
    match = re.fullmatch(r"\s*```json\s*\n(.*?)\n\s*```\s*", text, re.S)
    require(match, "请保留站点生成的 JSON 提报正文")
    def unique(pairs):
        data = dict(pairs)
        require(len(data)==len(pairs), "工单有重复字段")
        return data
    fields = json.loads(match[1], object_pairs_hook=unique)
    required = {"requestId", "personName", "paperTitles"}
    optional = {"school", "program", "year", "problem"}
    require(isinstance(fields, dict) and required <= fields.keys() <= required | optional,
            "提报字段不符合公开格式")
    require(isinstance(fields["personName"], str) and fields["personName"].strip()
            and isinstance(fields["paperTitles"], list) and fields["paperTitles"]
            and all(isinstance(t, str) and t.strip() for t in fields["paperTitles"]),
            "请提供姓名和至少一篇论文名称")
    require(REQUEST.fullmatch(fields["requestId"]), "无效提报编号")
    return fields


def linked_issue(pr, payload):
    # Only a single explicit local closing line can authorize a result comment.
    numbers = CLOSE.findall(pr.get("body") or "")
    rid = payload.get("requestId")
    if not rid and not numbers:
        return None
    require(rid and len(numbers) == 1, "认领提报的 PR 需保留 requestId 和单独一行 Closes #编号")
    repo = pr["base"]["repo"]["full_name"]
    issue = github(repo, "issues/" + numbers[0])
    require(issue["number"] == int(numbers[0]) and fields_of(issue)["requestId"] == rid,
            "Closes 指向的 Issue 与核查记录不符")
    return issue


def bind(repo, issue, action):
    fields = fields_of(issue)
    n = issue["number"]
    receipt = signed("issue", dict(repo=repo, issueNumber=n, requestId=fields["requestId"],
                                   login=issue["user"]["login"], action=action, fields=fields))
    require(receipt.get("issueNumber") == n and receipt.get("requestId") == fields["requestId"],
            "该提报已关联其他工单，不能覆盖")
    if action != "closed" and not any(t["name"] == LABEL for t in issue.get("labels", [])):
        github(repo, f"issues/{n}/labels", {"labels": [LABEL]})
    return receipt


def safe_title(value):
    # A paper title is not a trusted Markdown fragment or an @mention.
    text = " ".join(value.split()).replace("@", "＠")
    if len(text) > 180:
        text = text[:179] + "…"
    return re.sub(r"([\\|`*_{}\[\]()#!~])", r"\\\1", html.escape(text))


def format_reply(pr, receipt):
    who = receipt["personId"]
    require(re.fullmatch(r"person_[0-9a-f]{24}", who), "全景标识错误")
    rows = receipt["papers"]
    require(rows and all(p["color"] in COLORS for p in rows), "站点未确认核查报告")
    count = {k:sum(p["color"] == k for p in rows) for k in COLORS}
    summary = "，".join(f"{name} {count[k]} 篇" for k,name in COLORS.items())
    lines = [f"<!-- yatn:report-pr-{pr} -->", "## 核查结果已上线", "",
             f"本次核查 {len(rows)} 篇，{summary}。", "",
             f"[查看个人全景]({SITE}/?person={who}) · 核查 PR #{pr}", "",
             "| 论文 | 结果 | 详情 |", "| --- | --- | --- |"]
    for paper in rows:
        pid = paper["paperId"]
        require(re.fullmatch(r"paper_[0-9a-f]{24}", pid), "报告标识错误")
        links = f"[核查报告]({SITE}/?paper={pid})"
        url = paper.get("href") or ""
        if re.match(r"^https?://", url) and urlsplit(url).hostname and not urlsplit(url).username:
            links += " · [原文](" + quote(url, safe=":/?&=%+.-_#") + ")"
        lines.append(f"| {safe_title(paper['title'])} | {COLORS[paper['color']]} | {links} |")
    lines += ["", "结论仅针对所核版本。若有补充材料，请在此处评论并注明论文版本和页码。"]
    return "\n".join(lines)


def publish_reply(repo, number, message):
    path = f"issues/{number}/comments"
    marker = message.splitlines()[0]
    page = 1
    while True:
        comments = github(repo, f"{path}?per_page=100&page={page}")
        for prior in comments:
            if prior["user"]["login"] == "github-actions[bot]" and (prior.get("body") or "").startswith(marker):
                if prior["body"] != message:
                    github(repo, f"issues/comments/{prior['id']}", {"body": message}, "PATCH")
                return
        if len(comments) < 100:
            break
        page += 1
    github(repo, path, {"body":message})


def sync_scan(pr, doc, issue):
    repo = doc["repo"]
    if issue:
        bind(repo, issue, "sync")
        doc["issueNumber"] = issue["number"]
    receipt = signed("merge", doc)
    require(receipt.get("status") in ("saved","duplicate"), "站点未确认入库")
    if issue:
        n = issue["number"]
        require(receipt.get("issueNumber") == n, "入库回执工单不匹配")
        publish_reply(repo, n, format_reply(pr["number"], receipt))
        print(f"Published report links to Issue #{n}")
    print("Scan sync:",receipt["status"])


def receive():
    event = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_text())
    repo = os.environ["GITHUB_REPOSITORY"]
    number = int(event.get("issue",{}).get("number") or event["inputs"]["issue"])
    require(number > 0, "无效工单号")
    issue = github(repo, f"issues/{number}")
    if not issue["title"].startswith("[report-request]"):
        return
    if event.get("inputs", {}).get("probe") == "true":
        # A maintainer can verify bot permissions without fabricating a paper
        # or granting leaderboard points. Never post a probe on a user report.
        require(os.environ.get("GITHUB_EVENT_NAME") == "workflow_dispatch" and
                issue["user"]["login"] == os.environ["GITHUB_ACTOR"] and
                issue["state"] == "open" and
                fields_of(issue)["personName"] == "系统联调（非真实人员）",
                "仅允许在本人开设的系统联调工单上验证回帖")
        bind(repo,issue,"sync")
        publish_reply(repo, number, f"<!-- yatn:issue-probe-{number} -->\n"
                      "已验证站内提报关联、工单标签及 GitHub Actions 回帖。"
                      "本条仅用于系统联调，没有核查真实人员或论文，不计入扫描榜。")
        print(f"Issue #{number} reply probe verified")
        return
    # Read the current state; Actions may be delivered out of order.
    action = "closed" if issue["state"] == "closed" else (
        "reopened" if event.get("action") == "reopened" or "inputs" in event else "opened")
    if action != "opened":
        # A close can beat the opened event. Confirm identity once before
        # changing state. A replay on an already-completed task is harmless.
        bind(repo, issue, "sync")
    bind(repo, issue, action)
    print(f"Issue #{number} verified ({action})")


if __name__ == "__main__":
    receive()
