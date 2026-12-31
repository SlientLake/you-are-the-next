"""Process verified, locally downloaded papers into an independent offline candidate directory."""

import argparse
import hashlib
import re
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skill/scripts"))
from adapters import PROVIDERS, evaluate
from core import now, read, save
from resolve import venue
from review import grade_paper, inspect_paper
from sources import Fetch, paper_pool


def optional(path):
    return read(path) if path.is_file() else {}


def input_paper(source, work):
    d = optional(source / "parsed.json")
    if "steps" in d:
        record = d["steps"][0]
        valid = record.get("status") == "ok"
    elif "pdf" in d:
        record = d
        valid = d.get("bibliographicVerified")
    else:
        names = [
            name
            for name in ("arxiv", "openalex", "crossref-check", "venue")
            if optional(source / (name + ".json")).get("matched")
        ]
        record = dict(pdf=d, sources=["dblp"] + names)
        valid = d.get("titleMatched") and d.get("matchedAuthors") and names
    if not valid or len(set(record.get("sources", []))) < 2:
        return
    meta = record["pdf"]
    pdf = source / "paper.pdf"
    if (
        not pdf.is_file()
        or hashlib.sha256(pdf.read_bytes()).hexdigest() != meta["pdfHash"]
    ):
        raise ValueError("原文缺失或版本不匹配")
    return dict(
        work,
        pdfPath=str(pdf),
        pdfUrl=meta["sourceUrl"],
        pdfVersion=meta["pdfVersion"],
        sources=record["sources"],
        bibliographicVerified=True,
        venueType=venue(work),
    )


def one(job):
    args, row, shard = job
    pid = row["paperId"]
    src = args.corpus / shard / pid
    dest = args.output / shard / pid
    started = now()
    begin = time.monotonic()
    try:
        for path in [src, dest]:
            existing = optional(path / "result.json")
            if existing.get("status") == "completed" and existing.get("report", {}).get(
                "color"
            ):
                return dict(id=pid, status="already_completed")
        paper = input_paper(src, row["work"])
        if not paper:
            return dict(id=pid, status="missing_verified_source")
        fetch = Fetch(dest, args.sources, timeout=8)
        if args.retry_model:
            steps = read(dest / "steps.json")
            key, task = next(iter(read(dest / "review.json").items()))
            if (
                task["pdfHash"]
                != hashlib.sha256(Path(paper["pdfPath"]).read_bytes()).hexdigest()
                or steps[0]["paperId"] != key
            ):
                raise ValueError("原文版本或工作键已变化")
            fetch.log = read(dest / "requests.json")
            if (dest / "result.json").exists():
                save(dest / f"prior-{time.time_ns()}.json", read(dest / "result.json"))
        else:
            key, steps, task = inspect_paper(fetch, paper, dest, {})
            save(dest / "steps.json", steps)
            save(dest / "review.json", {key: task})
            save(dest / "requests.json", fetch.log)
        if args.agent and not steps[0].get("error") and steps[1]["status"] == "ok":
            rev = evaluate(key, task, steps, dest, args.agent)
            save(dest / "reviews.json", {key: rev})
            steps = steps[:3]
            grade_paper(paper, dest, steps, rev)
            save(dest / "steps.json", steps)
        report = paper["report"]
        elapsed = round(1000 * (time.monotonic() - begin))
        log = dict(
            startedAt=started,
            finishedAt=now(),
            elapsedMs=elapsed,
            steps=steps,
            requests=fetch.log,
        )
        save(
            dest / "result.json",
            dict(
                paperId=pid,
                title=paper["title"],
                status=report["status"],
                report=report,
                scanLog=log,
            ),
        )
        rules = steps[2]
        return dict(
            id=pid,
            shard=shard,
            status=report["status"],
            color=report["color"],
            elapsedMs=elapsed,
            referencesMs=rules["referencesMs"],
            total=rules["referencesTotal"],
            matched=sum(bool(r["sources"]) for r in rules["references"]),
            dual=sum(r["status"] == "verified" for r in rules["references"]),
            digestBytes=(dest / task["folder"] / "digest.md").stat().st_size,
            stages=[
                {k: v for k, v in s.items() if k != "reason"}
                for s in steps[3].get("stages", [])
            ],
        )
    except (OSError, RuntimeError, KeyError, ValueError, TypeError, IndexError) as exc:
        return dict(
            id=pid, status="error", error=type(exc).__name__, detail=str(exc)[:120]
        )


def run(args):
    if args.output.resolve().is_relative_to(args.corpus.resolve()):
        raise ValueError("候选目录须与运行中的分区隔离")
    rows = [r for r in read(args.corpus / "manifest.json") if not r.get("color")]
    wanted = read(args.ids)
    jobs = [
        (args, r, "ABC"[i % 3]) for i, r in enumerate(rows) if r["paperId"] in wanted
    ]
    if (
        not jobs
        or len(jobs) != len(wanted)
        or not all(re.fullmatch(r"paper_[a-f0-9]{24}", k) for k in wanted)
    ):
        raise ValueError("请使用原清单内唯一待核 paperId 数组")
    start = time.monotonic()
    with paper_pool(args.jobs) as pool:
        results = list(pool.map(one, jobs))
    seconds = time.monotonic() - start
    summary = dict(
        seconds=seconds,
        jobs=args.jobs,
        agent=args.agent,
        sources=args.sources,
        results=results,
        gradedPerHour=3600 * sum(bool(r.get("color")) for r in results) / seconds,
    )
    save(args.output / ("retry.json" if args.retry_model else "metrics.json"), summary)
    print(summary)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for field in ("corpus", "ids", "output"):
        parser.add_argument("--" + field, type=Path, required=True)
    parser.add_argument("--jobs", type=int, choices=range(1, 5), default=4)
    parser.add_argument("--agent", choices=PROVIDERS)
    parser.add_argument("--retry-model", action="store_true")
    parser.add_argument("--sources")
    args = parser.parse_args()
    if args.retry_model and not args.agent:
        parser.error("--retry-model 需要 --agent")
    run(args)
