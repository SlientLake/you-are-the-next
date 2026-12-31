"""GitHub is the sole public submission channel. Never serialize private report bodies."""

import base64
import html
import unicodedata
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
from urllib.parse import unquote
import uuid

from core import save

ID = re.compile(r"[a-zA-Z0-9_-]{1,100}")
PRIVATE = re.compile(
    r"email|feedback|problem|password|secret|token|authorization|api_?key|pdfPath|localPath|^images$",
    re.I,
)
UNSAFE = re.compile(
    r"@|(?:api_?key|access_token|signature|password|token|email)=|(?:^|\s)(?:/Users/|/home/|file://)|gh[pousr]_",
    re.I,
)


def safe(value):
    text = json.dumps(value, ensure_ascii=False)
    if UNSAFE.search(unquote(unquote(text))):
        raise ValueError("公开字段包含联系地址、凭据或本地路径，请检查后再提交")
    return value


def api(path, data=None, method=None):
    cmd = ["gh", "api", "--hostname", "github.com", path]
    if method:
        cmd.extend(["--method", method])
    if data is not None:
        cmd.extend(["--input", "-"])
    response = subprocess.run(
        cmd,
        input=json.dumps(data) if data is not None else "",
        text=True,
        capture_output=True,
        timeout=120,
        env=dict(os.environ, GH_PROMPT_DISABLED="1"),
    )
    if response.returncode:
        raise RuntimeError("GitHub 请求失败，请检查 gh auth status、仓库和权限 " + path)
    return json.loads(response.stdout or "null")


def repository(repo):
    if (
        not repo
        or not re.fullmatch(r"[\w-]+/[\w.-]+", repo, re.ASCII)
        or repo.split("/")[1] in (".", "..")
    ):
        raise ValueError("请指定 --repo OWNER/REPO 或 GITHUB_REPO")
    return "repos/" + repo


REQUEST_ID = re.compile(r"request_[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}")
CONTACT = re.compile(
    r"@|\[at\]|\(at\)|\b(?:mailto|tel):|(?:微信|手机|邮箱|电话|电话号码|联系方式|QQ|wechat|telegram|whatsapp)\s*[:：号=]"
    r"|(?<!\d)(?:\d[ .-]?){10,14}(?!\d)|(?<!\d)\+\d(?:[ ()-]*\d){7,14}(?!\d)"
    r"|(?<![\d.])\d{15,18}[xX]?(?!\d)|\b(?:gh[pousr]_|github_pat_|sk-|AKIA|xox[baprs]-)[\w-]{8,}"
    r"|(?:authorization|password|secret|api[_-]?key|access[_-]?token|token|cookie|密码|令牌)\s*[:=]"
    r"|\bbearer\s+[\w.-]+|(?:-----BEGIN [\w ]*PRIVATE KEY-----|/api/jobs/|file://|/(?:Users|Volumes|private|home|tmp)/|(?<![A-Za-z])[A-Za-z]:[\\/])",
    re.I,
)
FIELDS = ("personName", "school", "program", "year")


def public_text(value, *, multiline=False):
    if not isinstance(value, str) or not value.strip():
        raise ValueError("公开提报字段须为非空文本")
    value = value.strip()
    normalized = unicodedata.normalize("NFKC", html.unescape(unquote(unquote(value))))
    if (
        CONTACT.search(normalized)
        or "`" in normalized
        or any(unicodedata.category(c) in ("Cf", "Cs") for c in normalized)
        or any(c in normalized for c in ("\r", "\n", "\t"))
        and not multiline
        or any((ord(c) < 32 or ord(c) == 127) and c not in "\r\n\t" for c in normalized)
    ):
        raise ValueError("请移除公开提报字段中的联系方式、凭据、本机路径或隐藏字符")
    return safe(value)


def issue_input(body):
    """Publish only explicit fields. Never migrate a legacy private note implicitly."""
    if not isinstance(body, dict):
        raise ValueError("请提供提报对象")
    papers = body.get("paperTitles")
    if not isinstance(papers, list) or not papers:
        raise ValueError("请填写至少一篇论文名")
    public = {}
    for field in FIELDS:
        value = body.get(field)
        if field != "personName" and (value is None or isinstance(value, str) and not value.strip()):
            continue
        if field == "year" and type(value) is int:
            value = str(value)
        public[field] = public_text(value)
    public["paperTitles"] = [public_text(title) for title in papers]
    problem = body.get("publicProblem")
    if problem is not None and (not isinstance(problem, str) or problem.strip()):
        public["publicProblem"] = public_text(problem, multiline=True)
    return public


def request_id(value):
    if not isinstance(value, str) or not REQUEST_ID.fullmatch(value):
        raise ValueError("无效 requestId")
    return value


def parse_issue(body):
    match = re.fullmatch(r"\s*```json\s*(\{.*\})\s*```\s*", body or "", re.S)
    if not match:
        raise ValueError("工单缺少结构化字段")

    def unique(pairs):
        data = dict(pairs)
        if len(data) != len(pairs):
            raise ValueError("工单字段重复")
        return data

    value = json.loads(match[1], object_pairs_hook=unique)
    if not isinstance(value, dict):
        raise ValueError("工单内容无效")
    return value


def open_requests(repo, state="open"):
    """List issues directly, including new unlabelled ones before the Action runs."""
    base = repository(repo)
    page = 1
    while True:
        rows = api(f"{base}/issues?state={state}&per_page=100&page={page}")
        if not isinstance(rows, list):
            raise ValueError("无法确认 GitHub 工单列表")
        for row in rows:
            if not row.get("pull_request") and row["title"].startswith(
                "[report-request]"
            ):
                yield row
        if len(rows) < 100:
            return
        page += 1


def receipt(repo, rid, number, url, status, duplicate):
    if (
        type(number) is not int
        or number < 1
        or not isinstance(url, str)
        or (url.casefold() != f"https://github.com/{repo}/issues/{number}".casefold())
    ):
        raise ValueError("GitHub 工单回执与所选仓库或编号不符")
    return dict(
        status=status,
        requestId=rid,
        issueNumber=number,
        issueUrl=url,
        duplicate=duplicate,
    )


def previous_issue(repo, rid):
    for row in open_requests(repo, "all"):
        body = row.get("body") or ""
        if rid not in body:
            continue
        try:
            existing = parse_issue(body)
        except ValueError:
            # A user may have edited an earlier submission. Don't post again blindly.
            if re.search(r'"requestId"\s*:\s*"' + re.escape(rid) + '"', body):
                raise ValueError("已有同编号工单但格式已变更，请核对原工单")
            continue
        if existing.get("requestId") == rid:
            return receipt(
                repo, rid, row["number"], row["html_url"], row["state"], True
            )


def report(site, data, repo):
    base = repository(repo)
    public = issue_input(data)
    reply = site.call("POST", "report-requests", json=public)
    status = reply.get("status")
    if status == "duplicate":
        pid = reply.get("matchedPersonId") or reply.get("personId")
        if not isinstance(pid, str) or not ID.fullmatch(pid):
            raise ValueError("查重结果缺少有效人员编号")
        person = site.call("GET", "persons/" + pid)
        if person.get("personId", pid) != pid:
            raise ValueError("查重结果的人员编号与全景不一致")
        return dict(
            status=status,
            duplicate=True,
            matchedPersonId=pid,
            personId=pid,
            person=person["person"],
            panorama=person["panorama"],
        )
    rid = request_id(reply.get("requestId"))
    if status in ("pending", "running") and reply.get("duplicate") is True:
        return receipt(
            repo, rid, reply.get("issueNumber"), reply.get("issueUrl"), status, True
        )
    if status != "draft":
        raise ValueError("站点未返回可核对的公开工单草稿")
    if (
        "issueDraftUrl" in reply
        and reply["issueDraftUrl"].partition("?")[0].casefold()
        != f"https://github.com/{repo}/issues/new".casefold()
    ):
        raise ValueError(
            "所选 GitHub 仓库与站点草稿不一致，请核对 --repo 和 --base-url"
        )
    expected = dict(public, requestId=rid)
    if "publicProblem" in expected:
        expected["problem"] = expected.pop("publicProblem")
    plan = " ".join(filter(None, (public.get("program"), public.get("year"))))
    title = ("[report-request] " + " · ".join(
        filter(None, (public["personName"], public.get("school"), plan))
    ))[:200]
    body = reply.get("issueBody")
    if reply.get("issueTitle") != title or parse_issue(body) != expected:
        raise ValueError("站点草稿与本次公开提报字段不一致，已停止发布")
    prior = previous_issue(repo, rid)
    if prior:
        return prior
    # Login belongs to gh. Labels are added by the repository workflow.
    try:
        created = api(base + "/issues", {"title": title, "body": body})
    except (RuntimeError, OSError, subprocess.TimeoutExpired) as exc:
        # The server may have accepted the POST even if the connection was lost.
        found = previous_issue(repo, rid)
        if found:
            return found
        raise RuntimeError(
            "未确认 GitHub 已建单，未自动重发，请核对 gh 登录和仓库中的 " + rid
        ) from exc
    return receipt(repo, rid, created["number"], created["html_url"], "created", False)


def issue_data(repo, number):
    if type(number) is not int or number < 1:
        raise ValueError("Issue 编号无效")
    issue = api(f"{repository(repo)}/issues/{number}")
    if (
        issue.get("pull_request")
        or issue["state"] != "open"
        or not issue["title"].startswith("[report-request]")
    ):
        raise ValueError("请选择开放的 report-request 工单")
    data = parse_issue(issue["body"])
    # Comments, free text and any extra fields remain outside the scanner and its logs.
    core = {k: data.get(k) for k in (*FIELDS, "paperTitles")}
    return dict(issue_input(core), requestId=request_id(data.get("requestId")))


def claim(repo, number):
    data = issue_data(repo, number)
    api(
        f"{repository(repo)}/issues/{number}/comments",
        {"body": "认领核查，完成后将关联报告 PR。"},
    )
    if "year" in data:
        data["time"] = data["year"]
    return dict(data, issue=number, paper=data["paperTitles"][0])


def cleaned(value):
    if isinstance(value, dict):
        return {k: cleaned(v) for k, v in value.items() if not PRIVATE.search(k)}
    if isinstance(value, list):
        return list(map(cleaned, value))
    return value


def bundle(payload, directory, user, request_id=None):
    root = Path(directory).resolve()
    files = {}
    public = cleaned(payload)
    if request_id:
        public["requestId"] = request_id
    for field in ("scanLog", "contributor"):
        public[field]["userId"] = user
    for paper, raw in zip(public["panorama"]["papers"], payload["panorama"]["papers"]):
        for issue, original in zip(paper["report"]["issues"], raw["report"]["issues"]):
            for shot, source in zip(issue["screenshots"], original["screenshots"]):
                rel = Path(source["localPath"])
                path = root / rel
                if (
                    rel.parent != Path("evidence")
                    or path.resolve().parent != root / "evidence"
                    or path.is_symlink()
                ):
                    raise ValueError("证据路径无效")
                blob = path.read_bytes()
                if len(blob) > 4_000_000 or not blob.startswith(b"\x89PNG\r\n\x1a\n"):
                    raise ValueError("证据须为不超过 4 MB 的 PNG")
                name = "evidence/" + hashlib.sha256(blob).hexdigest() + ".png"
                files[name] = blob
                shot["localPath"] = name
    files["result.json"] = (
        json.dumps(safe(public), ensure_ascii=False, indent=2) + "\n"
    ).encode()
    return files


def submit(payload, directory, repo, number=None, expected_request=None):
    base = repository(repo)
    if expected_request is not None and number is None:
        raise ValueError("认领记录缺少 GitHub 工单编号")
    user = api("user")["login"]
    issue = issue_data(repo, number) if number is not None else None
    if issue:
        if expected_request is not None and issue["requestId"] != expected_request:
            raise ValueError("工单编号与认领记录不一致")
        for field, source in [
            ("personName", "personName"),
            ("program", "program"),
            ("time", "year"),
        ]:
            if source in issue and str(payload["result"][field]) != str(issue[source]):
                raise ValueError("扫描结果与工单不匹配")
        if "school" in issue and payload["person"]["school"] != issue["school"]:
            raise ValueError("扫描结果学校与工单不匹配")
        if not all(k in issue for k in FIELDS):
            def title_key(value):
                return "".join(unicodedata.normalize("NFKC", value).lower().split())
            requested = {title_key(title) for title in issue["paperTitles"]}
            if not any(p.get("report", {}).get("color") and title_key(p["title"]) in requested
                       for p in payload["panorama"]["papers"]):
                raise ValueError("核查结果未包含提报论文")
    files = bundle(payload, directory, user, issue and issue["requestId"])
    meta = api(base)
    branch = meta["default_branch"]
    sha = api(base + "/commits/" + branch)["sha"]
    fork = repo
    if user.casefold() != repo.split("/")[0].casefold():
        fork = api(base + "/forks", {"default_branch_only": True})["full_name"]
    key = uuid.uuid4().hex
    folder = "data/submissions/" + key + "/"
    head = "review/" + key
    endpoint = repository(fork) + "/git/"
    # REST blobs upload individually to avoid command-line and aggregate payload limits.
    entries = []
    for name, blob in files.items():
        result = api(
            endpoint + "blobs",
            {"content": base64.b64encode(blob).decode(), "encoding": "base64"},
        )
        entries.append(
            {
                "path": folder + name,
                "mode": "100644",
                "type": "blob",
                "sha": result["sha"],
            }
        )
    parent = api(base + "/git/commits/" + sha)
    tree = api(
        endpoint + "trees", {"base_tree": parent["tree"]["sha"], "tree": entries}
    )
    title = "核查报告 · " + payload["result"]["personName"]
    commit = api(
        endpoint + "commits", {"message": title, "parents": [sha], "tree": tree["sha"]}
    )
    api(endpoint + "refs", {"ref": "refs/heads/" + head, "sha": commit["sha"]})
    summary = payload["panorama"]["summary"]
    body = "|通过|存疑|严重问题|\n|---|---|---|\n|{green}|{yellow}|{red}|".format(
        **summary
    )
    if number:
        body += f"\n\nCloses #{number}"
    pr = api(
        base + "/pulls",
        {"title": title, "body": body, "head": user + ":" + head, "base": branch},
    )
    receipt = {
        "status": "pending_merge",
        "url": pr["html_url"],
        "number": pr["number"],
        "folder": folder,
    }
    save(Path(directory) / "receipt.json", receipt)
    return receipt
