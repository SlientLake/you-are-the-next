"""GitHub is the sole public submission channel. Never serialize private report bodies."""
import base64
import copy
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
PRIVATE = re.compile(r"email|feedback|problem|password|secret|token|authorization|api_?key|pdfPath|localPath|^images$", re.I)
UNSAFE = re.compile(r"@|(?:api_?key|access_token|signature|password|token|email)=|(?:^|\s)(?:/Users/|/home/|file://)|gh[pousr]_", re.I)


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
        cmd, input=json.dumps(data) if data is not None else "", text=True,
        capture_output=True, timeout=120, env=dict(os.environ, GH_PROMPT_DISABLED="1"),
    )
    if response.returncode:
        raise RuntimeError("GitHub 请求失败，请检查 gh auth status、仓库和权限 " + path)
    return json.loads(response.stdout or "null")


def repository(repo):
    if not repo or not re.fullmatch(r"[\w-]+/[\w.-]+", repo, re.ASCII) or repo.split("/")[1] in (".", ".."):
        raise ValueError("请指定 --repo OWNER/REPO 或 GITHUB_REPO")
    return "repos/" + repo


def issue_input(body):
    # Form fields for contact, descriptions and attachments never enter GitHub.
    keys = ("personName", "school", "program", "year", "paperTitles")
    public = {key: body[key] for key in keys}
    for value in [*(public[k] for k in keys[:-1]), *public["paperTitles"]]:
        if not isinstance(value, (str, int)) or not str(value).strip() or "`" in str(value):
            raise ValueError("请核对公开提报字段")
    if not isinstance(public["paperTitles"], list) or not public["paperTitles"]:
        raise ValueError("请填写论文标题列表")
    return safe(public)


def report(site, data, repo):
    base = repository(repo)
    public = issue_input(data)
    # Server performs canonical alias matching and atomically de-duplicates requests.
    reply = site.call("POST", "report-requests", json={
        **public, "email": data["email"], "problem": data.get("problem", "")
    })
    receipt = {k: reply[k] for k in ("requestId","status","duplicate","matchedPersonId") if k in reply}
    rid = reply.get("requestId")
    if not rid or reply.get("status") in ("completed", "duplicate"):
        return receipt
    if not ID.fullmatch(rid):
        raise ValueError("无效 requestId")
    try:
        # Recover after an interrupted POST without creating a second issue.
        if reply.get("duplicate"):
            query = {"q":f'repo:{repo} is:issue "{rid}" in:body'}
            issues = api("search/issues", query, "GET")["items"]
            for item in issues:
                if rid in item["body"]:
                    return dict(receipt, issueUrl=item["html_url"])
            return dict(receipt, issueStatus="duplicate")
        body = "```json\n" + json.dumps(dict(public,requestId=rid), ensure_ascii=False, indent=2) + "\n```"
        created = api(base + "/issues", {
            "title":f"[report-request] {public['personName']} · {public['program']} {public['year']}"[:180],
            "body": body, "labels":["report-request"],
        })
        return dict(receipt, issueUrl=created["html_url"])
    except (RuntimeError, OSError, subprocess.TimeoutExpired):
        return dict(receipt, issueStatus="failed", detail="站内已接收，公开工单未确认。请维护者按 requestId 核对。")


def issue_data(repo, number):
    if number < 1:
        raise ValueError("Issue 编号无效")
    issue = api(f"{repository(repo)}/issues/{number}")
    if issue.get("pull_request") or issue["state"] != "open" or not issue["title"].startswith("[report-request]"):
        raise ValueError("请选择开放的 report-request 工单")
    match = re.fullmatch(r"\s*```json\s*(\{.*\})\s*```\s*", issue["body"], re.S)
    if not match:
        raise ValueError("工单缺少结构化字段")
    data = json.loads(match[1])
    if not ID.fullmatch(data["requestId"]):
        raise ValueError("无效 requestId")
    return dict(issue_input(data), requestId=data["requestId"])


def claim(repo, number):
    data = issue_data(repo, number)
    api(f"{repository(repo)}/issues/{number}/comments", {"body":"认领核查，完成后将关联报告 PR。"})
    return dict(data, issue=number, time=str(data["year"]), paper=data["paperTitles"][0])


def cleaned(value):
    if isinstance(value, dict):
        return {k: cleaned(v) for k,v in value.items() if not PRIVATE.search(k)}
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
                if rel.parent != Path("evidence") or path.resolve().parent != root / "evidence" or path.is_symlink():
                    raise ValueError("证据路径无效")
                blob = path.read_bytes()
                if len(blob) > 4 * 1024**2 or not blob.startswith(b"\x89PNG\r\n\x1a\n"):
                    raise ValueError("证据须为不超过 4 MB 的 PNG")
                name = "evidence/" + hashlib.sha256(blob).hexdigest() + ".png"
                files[name] = blob
                shot["localPath"] = name
    files["result.json"] = (json.dumps(safe(public), ensure_ascii=False, indent=2)+"\n").encode()
    return files


def submit(payload, directory, repo, number=None):
    base = repository(repo)
    user = api("user")["login"]
    issue = issue_data(repo, number) if number else None
    if issue:
        for field, source in [("personName","personName"),("program","program"),("time","year")]:
            if str(payload["result"][field]) != str(issue[source]):
                raise ValueError("扫描结果与工单不匹配")
        if payload["person"]["school"] != issue["school"]:
            raise ValueError("扫描结果学校与工单不匹配")
    files = bundle(payload, directory, user, issue and issue["requestId"])
    meta = api(base)
    branch = meta["default_branch"]
    sha = api(base + "/commits/" + branch)["sha"]
    fork = repo
    if user.casefold() != repo.split("/")[0].casefold():
        fork = api(base + "/forks", {"default_branch_only":True})["full_name"]
    key = uuid.uuid4().hex
    folder = "data/submissions/" + key + "/"
    head = "review/" + key
    endpoint = repository(fork) + "/git/"
    # REST blobs upload individually to avoid command-line and aggregate payload limits.
    entries = []
    for name, blob in files.items():
        result = api(endpoint+"blobs", {"content":base64.b64encode(blob).decode(), "encoding":"base64"})
        entries.append({"path": folder+name, "mode":"100644", "type":"blob", "sha":result["sha"]})
    parent = api(base + "/git/commits/" + sha)
    tree = api(endpoint+"trees", {"base_tree":parent["tree"]["sha"], "tree":entries})
    title = "核查报告 · " + payload["result"]["personName"]
    commit = api(endpoint+"commits", {"message":title, "parents":[sha], "tree":tree["sha"]})
    api(endpoint+"refs", {"ref":"refs/heads/"+head, "sha":commit["sha"]})
    summary = payload["panorama"]["summary"]
    body = "|通过|存疑|严重问题|\n|---|---|---|\n|{green}|{yellow}|{red}|".format(**summary)
    if number:
        body += f"\n\nCloses #{number}"
    pr = api(base+"/pulls", {"title":title, "body":body, "head":user+":"+head, "base":branch})
    receipt = {"status":"pending_merge","url":pr["html_url"],"number":pr["number"],"folder":folder}
    save(Path(directory)/"receipt.json", receipt)
    return receipt
