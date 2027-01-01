"""You Are The Next — CLI for local analysis, co-building, queue workers and seed data."""

import argparse
import json
import os
import shlex
import subprocess
import sys
import time
from collections import Counter
from pathlib import Path
from urllib.parse import quote

import community
from client import Site
from core import (
    FIELDS,
    as_list,
    find_program,
    norm,
    now,
    programs,
    query,
    read,
    roster,
    save,
    uid,
    uniq,
    variants,
    window,
)
from resolve import discover, discovery_from_card
from sources import Fetch, paper_pool


def run_agent(command, root):
    target = root / "reviews.json"
    subprocess.run(
        [
            *shlex.split(command),
            str((root / "review.json").resolve()),
            str(target.resolve()),
        ],
        check=True,
        stdin=subprocess.DEVNULL,
    )
    return read(target)


def inspect_one(job):
    # PyMuPDF requires separate processes for parallel document work.
    from review import inspect_paper

    paper, root, reviews, sources, timeout, ref_limit, grobid = job
    local = Fetch(root, sources, timeout)
    result = inspect_paper(local, paper, root, reviews, ref_limit, grobid)
    save(root / result[2]["folder"] / "steps.json", result[1])
    return paper, result, local.log


def build(data, root, args, seed=()):
    from review import grade_paper

    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    q = query(data)
    original = {k: q.get(k) for k in FIELDS}
    start = now()
    clock = time.monotonic()
    fetch = Fetch(root, args.sources, args.timeout)
    discovery_path = root / "discovery.json"
    card_path = getattr(args, "dossier", None)
    if args.reviews and discovery_path.exists():
        saved = read(discovery_path)
        if card_path and saved["person"].get("personId") != read(card_path).get(
            "personId"
        ):
            raise ValueError("复核期间不得切换人物档案")
        if saved["input"] != original:
            raise ValueError("核查稿与此目录上次输入不一致")
        q.update(saved["resolved"])
        c, candidates, works, uncertain = [
            saved[k] for k in ("person", "candidates", "works", "uncertain")
        ]
        fetch.log = saved["requests"]
    else:
        if card_path:
            c, candidates, works, uncertain = discovery_from_card(
                card_path, q, args.limit
            )
        else:
            c, candidates, works, uncertain = discover(fetch, q, seed, limit=args.limit)
        save(
            discovery_path,
            {
                "input": original,
                "resolved": {
                    k: q.get(k)
                    for k in (
                        *FIELDS,
                        "ror",
                        "programId",
                        "nameVariants",
                        "school",
                        "sourceUrls",
                        "sourceConfidence",
                    )
                },
                "person": c,
                "candidates": candidates,
                "works": works,
                "uncertain": uncertain,
                "requests": fetch.log,
            },
        )
    save(
        root / "identity.json",
        {
            "variants": variants(q["personName"]),
            "window": window(q),
            "authorChoices": q.get("authorChoices"),
            "selected": c,
            "candidates": candidates,
            "excluded": uncertain,
        },
    )
    program = find_program(q.get("programId") or q.get("program"))
    if not q.get("paper") and works:
        q["paper"] = works[0]["title"]
    person = {k: v for k, v in c.items() if k not in ("source",)}
    person.update(
        name=q.get("personName"),
        school=q.get("school") or "",
        nameVariants=uniq(variants(q["personName"]) + as_list(q.get("nameVariants"))),
        memberships=[
            {
                "programId": q.get("programId") or program.get("id"),
                "program": q["program"],
                "time": q["time"],
                "sourceUrls": q.get("sourceUrls") or [],
                "sourceConfidence": q.get("sourceConfidence"),
            }
        ],
    )
    for k in ("department", "advisor", "degree", "ror"):
        if q.get(k):
            person[k] = q[k]
    reviews = read(args.reviews) if args.reviews else {}

    # Only serialize the matching review into each worker, never an entire author's archive.
    jobs = []
    for p in works:
        k = uid(p.get("doi") or p.get("arxivId") or norm(p["title"]))
        jobs.append(
            (
                p,
                root,
                {k: reviews[k]} if k in reviews else {},
                args.sources,
                args.timeout,
                args.ref_limit,
                args.grobid,
            )
        )
    if len(jobs) > 1 and args.jobs > 1:
        with paper_pool(args.jobs) as pool:
            inspected = list(pool.map(inspect_one, jobs))
    else:
        inspected = list(map(inspect_one, jobs))
    steps, tasks = [], {}
    for i, (paper, (key, logs, template), requests) in enumerate(inspected):
        works[i] = paper
        steps.extend(logs)
        fetch.log.extend(requests)
        if not paper["report"]["color"]:
            tasks[key] = template
    save(root / "review.json", tasks)
    save(root / "steps.json", steps)
    if tasks and args.agent_command and not args.reviews:
        from adapters import PROVIDERS, review_all

        if args.agent_command in PROVIDERS:
            reviews = review_all(
                tasks, steps, root, args.agent_command, args.jobs, root / "reviews.json"
            )
        else:
            reviews = run_agent(args.agent_command, root)
        steps = []
        for paper, (key, logs, template), _ in inspected:
            logs = logs[:3]
            grade_paper(paper, root, logs, reviews.get(key) or {})
            if paper["report"]["color"]:
                tasks.pop(key, None)
            steps.extend(logs)
            save(root / template["folder"] / "steps.json", logs)
        save(root / "review.json", tasks)
        save(root / "steps.json", steps)
    summary = Counter(p["report"]["color"] for p in works)
    colors = {k: summary[k] for k in ("green", "yellow", "red")}
    models = uniq(r.get("modelName") for r in reviews.values())
    contributor = {
        "userId": args.user_id,
        "modelName": args.model or ", ".join(models) or None,
    }
    status = (
        "complete"
        if works and not tasks
        else "pending_review"
        if works
        else "unresolved"
    )
    log = dict(
        startedAt=start,
        finishedAt=now(),
        elapsedMs=round(1000 * (time.monotonic() - clock)),
        **contributor,
        steps=steps,
        papersScanned=sum(colors.values()),
        status=status,
        requests=fetch.log,
        sourceCoverage=sorted({r["source"] for r in fetch.log if r["status"] == "ok"}),
        summary=colors,
        excludedCount=len(uncertain),
        limit=args.limit,
    )
    payload = {
        "input": original,
        "result": {k: q.get(k) for k in FIELDS},
        "person": person,
        "program": program,
        "panorama": {
            "total": len(works),
            "summary": colors,
            "papers": works,
            "excluded": [
                {
                    k: p.get(k)
                    for k in ("title", "year", "links", "attributionStatus", "reason")
                }
                for p in uncertain
            ],
        },
        "scanLog": log,
    }
    if args.mode == "co-build":
        payload["contributor"] = contributor
    save(root / "result.json", payload)
    return payload


def complete(payload):
    return payload["scanLog"]["status"] == "complete" and all(
        payload["result"].get(k) for k in FIELDS
    )


def worker(args, site, seed):
    directory = Path(args.output)
    job_path = directory / "job.json"
    if args.reviews and job_path.exists():
        job = read(job_path)
    else:
        if job_path.exists():
            raise ValueError("此目录已有领取任务，请使用 --reviews 或另选目录")
        job = site.call("POST", "jobs/claim", json={}).get("job")
        if not job:
            return {"job": None}
        save(job_path, job)
    request_id = job["requestId"]
    try:
        if job.get("issueNumber"):
            raise ValueError("GitHub 工单请用 claim 认领并通过 PR 回传")
        result = build(job, directory, args, seed)
        if result["scanLog"]["status"] == "unresolved":
            raise ValueError("暂时无法确认身份或获取符合条件的论文")
        if not complete(result):
            return {
                "requestId": request_id,
                "status": "pending_review",
                "review": str(directory / "review.json"),
            }
        receipt = site.upload(result, directory, request_id, job.get("leaseId"))
        job_path.replace(directory / "completed-job.json")
        return receipt
    except Exception:
        site.call(
            "POST",
            "jobs/" + quote(str(request_id), safe="") + "/release",
            json={"leaseId": job.get("leaseId")},
        )
        job_path.replace(directory / "released-job.json")
        raise


def parser():
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest="command", required=True)
    for name in (
        "programs",
        "roster",
        "search",
        "scan",
        "batch",
        "worker",
        "report",
        "issues",
        "claim",
    ):
        cmd = sub.add_parser(name)
        if name not in ("programs", "worker", "issues", "claim"):
            cmd.add_argument(
                "--input", required=True, help="JSON 文件路径，- 读取 stdin"
            )
        cmd.add_argument(
            "--output",
            required=name in ("scan", "batch", "worker"),
            help="扫描结果目录，其他命令为 JSON 文件",
        )
        if name == "programs":
            cmd.add_argument("--filter")
        if name in ("search", "scan", "worker", "report"):
            cmd.add_argument(
                "--base-url",
                default=os.getenv(
                    "YATN_BASE_URL", "https://you-are-the-next.vercel.app"
                ),
            )
        if name in ("report", "issues", "claim", "scan"):
            cmd.add_argument(
                "--repo",
                default=os.getenv("GITHUB_REPO", "SlientLake/you-are-the-next"),
            )
        if name in ("claim", "scan"):
            cmd.add_argument("--issue", type=int, required=name == "claim")
        if name == "search":
            cmd.add_argument(
                "--mode", choices=["offline", "co-build"], help=argparse.SUPPRESS
            )
        if name == "scan":
            cmd.add_argument("--mode", choices=["offline", "co-build"], required=True)
            cmd.add_argument(
                "--dossier",
                type=Path,
                help="本机生成并复核的 B16 档案，与同级 harvest 配套",
            )
        else:
            cmd.set_defaults(mode="offline")
        if name in ("scan", "batch", "worker"):
            cmd.add_argument("--roster", help="经 roster 整理的名单文件")
            cmd.add_argument("--limit", type=int, help="只检查前 N 篇，默认所有")
            cmd.add_argument("--ref-limit", type=int, help="调试时限制引用检索条数")
            cmd.add_argument("--sources", help="逗号分隔的来源，留空启用所有已配置来源")
            cmd.add_argument("--jobs", type=int, choices=range(1, 5), default=4)
            cmd.add_argument(
                "--grobid", action="store_true", help="显式调用 GROBID_URL"
            )
            cmd.add_argument("--timeout", default=15, type=float)
            cmd.add_argument("--user-id", default=os.getenv("YATN_USER_ID"))
            # Interactive scans use the loaded host. A stale worker environment
            # must neither start another model nor overwrite the host attribution.
            cmd.add_argument(
                "--model", default=None if name == "scan" else os.getenv("YATN_MODEL")
            )
            reviewer = cmd.add_mutually_exclusive_group()
            reviewer.add_argument(
                "--agent-command",
                default=None if name == "scan" else os.getenv("YATN_AGENT_COMMAND"),
                help="仅在明确委托外部复核时指定适配器或命令",
            )
            reviewer.add_argument(
                "--single-agent",
                dest="agent_command",
                action="store_const",
                const=None,
                help="当前助手自行复核并用 --reviews 完成定级（scan 默认）",
            )
            cmd.add_argument("--reviews", help="当前 Agent 完成的核查 JSON")
        if name == "worker":
            cmd.add_argument(
                "--poll", type=float, help="每隔指定秒数轮询，默认仅领取一次"
            )
    return p


def main(args):
    name = args.command
    data = (
        (json.load(sys.stdin) if args.input == "-" else read(args.input))
        if hasattr(args, "input")
        else None
    )
    seed = roster(read(args.roster)) if getattr(args, "roster", None) else []
    if name == "programs":
        rows = programs()
        out = [
            r
            for r in rows
            if not args.filter
            or args.filter.casefold() in json.dumps(r, ensure_ascii=False).casefold()
        ]
    elif name == "roster":
        out = roster(data)
    elif name == "search":
        out = Site(args.base_url).lookup(data)
    elif name == "report":
        out = community.report(Site(args.base_url), data, args.repo)
    elif name == "issues":
        out = [
            {k: row[k] for k in ("number", "title", "html_url")}
            for row in community.open_requests(args.repo)
        ]
    elif name == "claim":
        out = community.claim(args.repo, args.issue)
    elif name == "worker":
        site = Site(args.base_url, os.getenv("WORKER_TOKEN"))
        while True:
            out = worker(args, site, seed)
            if not args.poll or out.get("status") == "pending_review":
                return out
            print(json.dumps(out, ensure_ascii=False), flush=True)
            if "job" in out and out.get("job") is None:
                time.sleep(args.poll)
    elif name == "scan":
        payload = build(data, args.output, args, seed)
        if args.mode == "co-build" and complete(payload):
            if not payload["contributor"]["modelName"]:
                raise ValueError("共建请填写实际模型名称，报告已保存到本地")
            receipt = community.submit(
                payload,
                args.output,
                args.repo,
                args.issue if args.issue is not None else data.get("issue"),
                data.get("requestId"),
            )
            return dict(payload, receipt=receipt)
        return payload
    elif name == "batch":
        out = []
        errors = []
        root = Path(args.output)
        for row in roster(data):
            folder = root / uid(json.dumps(row, ensure_ascii=False, sort_keys=True))
            try:
                result = build(row, folder, args, seed)
                if result["panorama"]["total"]:
                    out.append(result)
                else:
                    errors.append({"folder": folder.name, "status": "unresolved"})
            except (
                OSError,
                ValueError,
                RuntimeError,
                KeyError,
                TypeError,
                subprocess.SubprocessError,
            ) as exc:
                errors.append(
                    {
                        "folder": folder.name,
                        "error": type(exc).__name__,
                        "reason": str(exc)[:300],
                    }
                )
        save(root / "results.json", out)
        save(root / "errors.json", errors)
        return {"results": len(out), "errors": len(errors), "directory": str(root)}
    if args.output:
        save(args.output, out)
    return out


if __name__ == "__main__":
    try:
        print(json.dumps(main(parser().parse_args()), ensure_ascii=False))
    except (
        OSError,
        ValueError,
        RuntimeError,
        KeyError,
        TypeError,
        subprocess.SubprocessError,
    ) as exc:
        print(
            json.dumps(
                {"error": type(exc).__name__, "detail": str(exc)[:500]},
                ensure_ascii=False,
            ),
            file=sys.stderr,
        )
        sys.exit(1)
