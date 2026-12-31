"""Evidence creation and six-step per-paper scanner. The invoking Agent performs step 4."""

import hashlib
import io
import math
import os
import re
import statistics
from pathlib import Path

import pymupdf as fitz
import requests
from core import norm, now, save, uid, uniq
from defusedxml import ElementTree as ET
from PIL import Image, ImageOps
from resolve import merge_works
from sources import CR, SS, arxiv, ax_papers, doi, paper_search, parallel
from venues import classify


def pdf_for(fetch, p, folder):
    dest = folder / "paper.pdf"
    if p.get("pdfPath"):
        blob = Path(p["pdfPath"]).read_bytes()
        source = p.get("pdfUrl") or p.get("links", {}).get("original") or "local"
    else:
        urls = uniq(
            [
                p.get("pdfUrl"),
                *[v.get("pdfUrl") for v in p.get("versions", [])],
                "https://arxiv.org/pdf/" + p["arxivId"] if p.get("arxivId") else "",
                *[
                    url
                    for url in p.get("links", {}).values()
                    if url and url.endswith(".pdf")
                ],
            ]
        )
        blob = None
        for source in urls:
            if source.startswith(("https://", "http://")):
                blob = fetch.request("pdf", source, fmt="pdf")
                if blob:
                    break
    if not blob:
        return {}
    dest.write_bytes(blob)
    doc = fitz.open(dest)
    metadata = {
        "pdfHash": hashlib.sha256(blob).hexdigest(),
        "pdfVersion": p.get("pdfVersion")
        or doc.metadata.get("modDate")
        or doc.metadata.get("creationDate")
        or source,
        "sourceUrl": source,
        "pageCount": len(doc),
    }
    doc.close()
    return metadata


def grobid(path):
    base = os.getenv("GROBID_URL", "http://127.0.0.1:8070").rstrip("/")
    try:
        with path.open("rb") as stream:
            response = requests.post(
                base + "/api/processFulltextDocument",
                files={"input": ("paper.pdf", stream, "application/pdf")},
                data=[
                    ("teiCoordinates", t)
                    for t in (
                        "head",
                        "p",
                        "formula",
                        "figure",
                        "biblStruct",
                        "ref",
                        "s",
                    )
                ],
                timeout=(3, 90),
            )
        response.raise_for_status()
        tree = ET.fromstring(response.content)
        path.with_suffix(".tei.xml").write_bytes(response.content)
        items = []
        for el in tree.iter():
            tag = el.tag.split("}")[-1]
            if tag not in ("head", "p", "formula", "figure", "biblStruct", "ref"):
                continue
            loc = []
            for coords in (el.get("coords") or "").split(";"):
                if coords:
                    page, x, y, w, h = map(float, coords.split(","))
                    loc.append({"page": int(page), "bbox": [x, y, x + w, y + h]})
            items.append(
                {
                    "type": tag,
                    "text": " ".join("".join(el.itertext()).split()),
                    "areas": loc,
                }
            )
        return {"status": "ok", "items": items}
    except (OSError, ValueError, ET.ParseError, requests.RequestException) as exc:
        return {"status": "unavailable", "reason": type(exc).__name__, "items": []}


def fingerprints(blob):
    with Image.open(io.BytesIO(blob)) as im:
        small = ImageOps.grayscale(im).resize((24, 24))
        if statistics.pstdev(small.tobytes()) < 10:
            return []
        return [
            hashlib.sha256(rot.tobytes()).hexdigest()
            for rot in (
                small,
                small.rotate(90),
                small.rotate(180),
                small.rotate(270),
                ImageOps.mirror(small),
            )
        ]


def calculations(text):
    results = []
    for line in text.splitlines():
        for m in re.finditer(
            r"(?<![\w.-])(\d+(?:\.\d+)?)\s*([+×*/−-])\s*(\d+(?:\.\d+)?)\s*=\s*(\d+(?:\.\d+)?)(?![\w.])",
            line,
        ):
            a, b, shown = map(float, (m[1], m[3], m[4]))
            truth = {
                "+": a + b,
                "-": a - b,
                "−": a - b,
                "*": a * b,
                "×": a * b,
                "/": a / b if b else None,
            }[m[2]]
            if truth is not None and not math.isclose(
                truth, shown, rel_tol=1e-5, abs_tol=1e-6
            ):
                results.append({"type": "arithmetic", "text": m[0], "computed": truth})
        values = re.findall(r"(?<![\w.])\d+(?:\.\d+)?(?![\w.])", line)
        if len(values) >= 7:
            numbers = list(map(float, values))
            delta = [round(a - b, 6) for a, b in zip(numbers[1:], numbers)]
            if len(set(delta)) == 1 or len(set(numbers)) <= 2:
                results.append({"type": "regular_series", "text": line[:500]})
    return results


def split_references(body):
    body = re.split(
        r"(?im)^\s*(?:appendix|supplementary material|[A-Z]\s*\n[A-Z ]{5,})", body
    )[0]
    body = re.sub(r"(?im)^(?:technical report|\d{1,3})\s*$", "", body)
    body = re.sub(r"(?<=\w)-\n(?=\w)", "", body)
    numbered = r"(?m)^\s*(?:\[\d+\]|\d{1,3}\.)\s+"
    if re.search(numbered, body):
        rows = re.split(numbered, body)
    else:
        rows = [
            m.group(0)
            for m in re.finditer(
                r"(?sm).+?(?:19|20)\d\d[a-z]?\.(?:\s*URL\s+https?://.*?\.)?[ \t]*(?=\n|$)",
                body,
            )
        ]
        if not rows and body.strip():
            rows = [body]
    return [" ".join(r.split()) for r in rows if len(r.strip()) > 12]


def parse_pdf(path):
    tei = grobid(path)
    pages = []
    flags = []
    hashes = {}
    with fitz.open(path) as doc:
        for page in doc:
            number = page.number + 1
            text = page.get_text()
            blocks = [
                {"text": block[4], "bbox": list(block[:4])}
                for block in page.get_text("blocks")
                if block[6] == 0
            ]
            images = []
            for item in page.get_image_info(xrefs=True):
                box = list(item["bbox"])
                images.append({"bbox": box, "xref": item["xref"]})
                if min(item["width"], item["height"]) < 24 or not item["xref"]:
                    continue
                try:
                    keys = fingerprints(doc.extract_image(item["xref"])["image"])
                except (
                    OSError,
                    ValueError,
                    RuntimeError,
                    KeyError,
                    Image.DecompressionBombError,
                ) as exc:
                    images[-1]["error"] = type(exc).__name__
                    continue
                if keys and keys[0] in hashes:
                    flags.append(
                        {
                            "type": "image_reuse",
                            "page": number,
                            "bbox": box,
                            "related": hashes[keys[0]],
                        }
                    )
                for h in keys:
                    hashes.setdefault(h, {"page": number, "bbox": box})
            flags.extend(dict(row, page=number) for row in calculations(text))
            pages.append(
                {"page": number, "text": text, "blocks": blocks, "images": images}
            )
    all_text = "\n".join(x["text"] for x in pages)
    refs = [row["text"] for row in tei["items"] if row["type"] == "biblStruct"]
    if not refs:
        split = re.split(r"(?im)^\s*(?:references|bibliography|参考文献)\s*$", all_text)
        if len(split) > 1:
            refs = split_references(split[-1])
    refs = uniq(
        refs + [m.rstrip(".,;)") for m in re.findall(r"10\.\d{4,9}/[^\s<>]+", all_text)]
    )
    repos = uniq(re.findall(r"https?://github\.com/[\w.-]+/[\w.-]+", all_text))
    linked = uniq(
        re.findall(
            r"(?i)(?:code|project|repository|implementation)[^.\n]{0,75}?(https?://github\.com/[\w.-]+/[\w.-]+)",
            all_text,
        )
    )
    for account, project in re.findall(
        r"(?i)project page:\s*(?:https?://)?([\w-]+)\.github\.io/([\w.-]+)", all_text
    ):
        linked.append("https://github.com/" + account + "/" + project.rstrip("."))
    return {
        "pages": pages,
        "grobid": tei,
        "references": refs,
        "repositories": uniq(linked),
        "repositoryMentions": repos,
        "findings": flags,
    }


def check_refs(fetch, refs):
    identifiers = uniq(arxiv(row) for row in refs)
    preprints = {}
    for i in range(0, len(identifiers), 100):
        batch = identifiers[i : i + 100]
        for row in ax_papers(
            fetch, {"id_list": ",".join(batch), "max_results": len(batch)}
        ):
            preprints[row["arxivId"]] = row

    def check_one(ref):
        d = doi(ref)
        found = []
        preprint = preprints.get(arxiv(ref))
        if preprint and norm(preprint["title"]) in norm(ref):
            found.append("arxiv")
        if d:
            data = fetch.request("crossref", CR + "/" + d) or {}
            if doi((data.get("message") or {}).get("DOI")) == d:
                found.append("crossref")
            paper = (
                fetch.request(
                    "semantic_scholar",
                    SS + "paper/DOI:" + d,
                    {"fields": "title,externalIds"},
                )
                or {}
            )
            if doi((paper.get("externalIds") or {}).get("DOI")) == d:
                found.append("semantic_scholar")
        else:
            data = (
                fetch.request(
                    "crossref", CR, {"query.bibliographic": ref[:500], "rows": 2}
                )
                or {}
            )
            matched_title = None
            for work in data.get("message", {}).get("items", []):
                title = next(iter(work.get("title") or []), None)
                if title and norm(title) in norm(ref):
                    matched_title = title
                    found.append("crossref")
                    break
            obj = (
                fetch.request(
                    "semantic_scholar",
                    SS + "paper/search/match",
                    {
                        "query": matched_title
                        or (preprint or {}).get("title")
                        or ref[:500],
                        "fields": "title",
                    },
                )
                or {}
            )
            if any(
                p.get("title") and norm(p["title"]) in norm(ref)
                for p in obj.get("data", [])
            ):
                found.append("semantic_scholar")
        return {
            "reference": ref,
            "sources": found,
            "status": "verified" if len(found) > 1 else "unresolved",
        }

    return parallel(refs, check_one, threads=3)


def pull_code(fetch, urls, folder):
    result = []
    for url in urls:
        m = re.match(r"https?://github\.com/([\w.-]+/[\w.-]+)", url)
        if not m:
            continue
        repo = m[1].rstrip(".").removesuffix(".git")
        api = "https://api.github.com/repos/" + repo
        meta = fetch.request("github", api) or {}
        branch = meta.get("default_branch")
        if not branch:
            result.append({"repo": repo, "status": "unavailable"})
            continue
        tree = (
            fetch.request("github", api + "/git/trees/" + branch, {"recursive": "1"})
            or {}
        )
        commit = tree.get("sha")
        files = [
            i["path"]
            for i in tree.get("tree", [])
            if i["type"] == "blob"
            and re.search(
                r"(^|/)(readme[^/]*|(?:train|main|eval|test|run|model|config|dataset)[^/]*\.(?:py|sh|yaml|yml|json))$",
                i["path"],
                re.IGNORECASE,
            )
        ]
        local = {}
        for key in files:
            raw = fetch.request(
                "github",
                "https://raw.githubusercontent.com/"
                + repo
                + "/"
                + str(commit)
                + "/"
                + key,
                fmt="text",
            )
            if raw:
                path = folder / ("code-" + uid(repo + key) + ".txt")
                path.write_text(raw, encoding="utf-8")
                local[key] = path.name
        result.append(
            {
                "repo": repo,
                "commit": commit,
                "files": local,
                "status": "fetched" if local else "unavailable",
            }
        )
    return result


def table_context(page, target, loc):
    """Expand the *crop*, never the evidence box. Prefer real table boundaries."""
    if loc.get("headerBox"):
        return fitz.Rect(loc["headerBox"])
    words = page.get_text("words")
    labels = [
        fitz.Rect(w[:4]) for w in words
        if re.fullmatch(r"(?:Table|表)\d*[:.：]?", w[4], re.I)
        and w[1] <= target.y1 and target.y0 - w[1] <= 320
    ]
    hinted = bool(re.search(r"表|table", str(loc.get("location", "")), re.I))
    if not labels and not hinted:
        return None
    # Horizontal rules in booktabs tables bound the header, even in borderless cells.
    rules = [p["rect"] for p in page.get_drawings() if p.get("rect") is not None
             and p["rect"].width > 65 and p["rect"].height < 3
             and p["rect"].x0 <= target.x1 and p["rect"].x1 >= target.x0
             and target.y0 - 320 < p["rect"].y0 < target.y1]
    above = [r for r in rules if r.y1 <= target.y0+2]
    if not hinted and not any(0 < target.y0-r.y0 < 100 for r in above):
        return None
    anchor = max((r.y0 for r in labels if r.x0 <= target.x1), default=target.y0-115)
    nearby = [r for r in above if r.y0 >= anchor-2]
    if nearby:
        top = min(nearby, key=lambda r: r.y0)
        return fitz.Rect(top.x0, min(top.y0,anchor) if labels else top.y0-32,
                         top.x1, target.y1)
    if hinted:
        return fitz.Rect(target.x0, anchor, target.x1, target.y1)


def screenshot(path, loc, meta, root, caption):
    with fitz.open(path) as doc:
        page_number = int(loc["page"])
        if not 1 <= page_number <= len(doc):
            raise ValueError("PDF 页码超出范围")
        page = doc[page_number - 1]
        if loc.get("targetBox") or loc.get("bbox"):
            target = fitz.Rect(loc.get("targetBox") or loc["bbox"])
        else:
            matches = page.search_for(loc["text"])
            index = int(loc.get("index", 0))
            if not 0 <= index < len(matches):
                raise ValueError("证据原文未命中，请使用该版本同页的文字或坐标")
            target = matches[index]
        target = target & (page.rect * page.derotation_matrix)
        if target.is_empty:
            raise ValueError("证据区域超出页面")
        clip = (target + (-24, -24, 24, 24)) & (page.rect * page.derotation_matrix)
        context = table_context(page, target, loc)
        if context is not None:
            clip = (clip | (context + (-8, -8, 8, 0))) & (page.rect * page.derotation_matrix)
        page.draw_rect(target, color=(1, 0, 0), width=1.5)
        pix = page.get_pixmap(clip=clip * page.rotation_matrix, dpi=200)
        relative = (
            "evidence/" + uid(meta["pdfHash"] + str(page_number) + str(target)) + ".png"
        )
        dest = root / relative
        dest.parent.mkdir(parents=True, exist_ok=True)
        pix.save(str(dest))
    return dict(
        meta,
        localPath=relative,
        page=page_number,
        bbox=list(clip),
        targetBox=list(target),
        caption=loc.get("caption") or caption,
        location=loc.get("location") or loc.get("text") or str(target),
        detectionTool="PyMuPDF " + str(fitz.__version__),
        createdAt=now(),
    )


def report_from_agent(review, meta, pdf, root, verified):
    pending = {"color": None, "issues": [], "status": "pending"}
    if not review or not meta or not verified:
        return pending
    if review.get("pdfHash") != meta["pdfHash"]:
        raise ValueError("Agent 核查稿与 PDF 哈希不一致")
    if not all(
        review.get(k)
        for k in ("modelName", "formula", "codeAlignment", "consistency", "color")
    ):
        return pending
    if review["color"] not in ("red", "yellow", "green"):
        raise ValueError("无效报告颜色")
    issues = []
    for finding in review.get("issues", []):
        desc = finding["description"]
        if (
            type(finding.get("resolvable")) is not bool
            or finding["resolvable"]
            and not finding.get("resolution")
        ):
            raise ValueError("请标明问题可解决性和解决方式")
        shots = [
            screenshot(pdf, item, meta, root, desc)
            for item in finding.get("screenshots", [])
        ]
        if not shots:
            return pending
        issues.append(
            {
                "type": finding["type"],
                "description": desc,
                "resolvable": finding["resolvable"],
                "resolution": finding.get("resolution"),
                "screenshots": shots,
            }
        )
    if bool(issues) == (review["color"] == "green"):
        raise ValueError("报告颜色与问题数量不符")
    return {
        "color": review["color"],
        "issues": issues,
        "status": "completed",
        "checkedAt": now(),
    }


def inspect_paper(fetch, p, root, reviews, ref_limit=None):
    key = uid(p.get("doi") or p.get("arxivId") or norm(p["title"]))
    folder = root / "papers" / key
    folder.mkdir(parents=True, exist_ok=True)
    steps = []

    def step(name, status, **details):
        steps.append(dict(step=name, paperId=key, status=status, at=now(), **details))

    if not p.get("bibliographicVerified") or not p.get("pdfUrl"):
        extra = paper_search(fetch, p)
        rows = merge_works([p, *extra])
        if rows:
            combined = rows[0]
            combined["versions"] = [
                v for v in p.get("versions", []) if v not in combined["versions"]
            ] + combined["versions"]
            combined["sources"] = uniq(p.get("sources", []) + combined["sources"])
            combined["bibliographicVerified"] = len(combined["sources"]) >= 2
            p.update(combined)
    ranks = classify(fetch, p)
    if ranks:
        p.update(
            venueRanks=ranks,
            venueRank=" / ".join(r["catalogue"] + " " + r["grade"] for r in ranks),
        )
    meta = {}
    problem = None
    try:
        meta = pdf_for(fetch, p, folder)
    except (OSError, ValueError, RuntimeError, fitz.FileDataError) as exc:
        problem = type(exc).__name__
    step(
        "metadata_fetch",
        "ok" if meta and p.get("bibliographicVerified") else "partial",
        sources=p.get("sources", []),
        pdf=meta,
        error=problem,
        venueType=p["venueType"],
        retracted=p.get("retracted"),
        updates=p.get("updates", []),
    )
    pdf = folder / "paper.pdf"
    parsed = {}
    if meta:
        try:
            parsed = parse_pdf(pdf)
            save(folder / "structure.json", parsed)
        except (OSError, ValueError, RuntimeError, fitz.FileDataError) as exc:
            problem = type(exc).__name__
    step(
        "pdf_parse",
        "ok" if parsed else "unavailable",
        grobid=parsed.get("grobid", {}).get("status"),
        error=problem,
    )
    refs = parsed.get("references", [])
    checks = check_refs(fetch, refs[:ref_limit])
    code = pull_code(
        fetch,
        [p["codeUrl"]] if p.get("codeUrl") else parsed.get("repositories", []),
        folder,
    )
    step(
        "rule_check",
        "ok"
        if parsed
        and len(checks) == len(refs)
        and all(row["status"] == "verified" for row in checks)
        else "partial",
        references=checks,
        referencesTotal=len(refs),
        findings=parsed.get("findings", []),
        code=code,
    )
    review = reviews.get(key) or {}
    verified = bool(
        p.get("bibliographicVerified") and parsed and len(checks) == len(refs)
    )
    reason = None
    if (
        review.get("color") == "green"
        and (not refs or any(i["status"] != "verified" for i in checks))
        and not review.get("citationReview")
    ):
        verified = False
        reason = "未提取到引用或存在未双源命中的引用，缺少 citationReview"
    elif len(checks) < len(refs):
        reason = "参考文献仅完成部分检索，需取消 --ref-limit 后复核"
    report = report_from_agent(review, meta, pdf, root, verified)
    step(
        "llm_deep_review",
        "ok" if report["color"] else "pending",
        reason=reason,
        model=review.get("modelName"),
        checks={
            k: review.get(k)
            for k in (
                "formula",
                "codeAlignment",
                "consistency",
                "citationReview",
                "execution",
            )
        },
    )
    step(
        "grade_and_evidence",
        "ok" if report["color"] else "pending",
        color=report["color"],
        issues=len(report["issues"]),
    )
    step("local_output", "ok", reportStatus=report["status"])
    if reason:
        report["reason"] = reason
    if report["color"]:
        report.update(modelName=review["modelName"], execution=review.get("execution"),
                      pdfVersion=meta["pdfVersion"], pdfHash=meta["pdfHash"])
    p.update(paperId=key, report=report)
    template = {
        "title": p["title"],
        "folder": str(folder.relative_to(root)),
        "pdfHash": meta.get("pdfHash"),
        "modelName": "",
        "formula": "",
        "codeAlignment": "",
        "execution": "",
        "consistency": "",
        "citationReview": "",
        "color": None,
        "issues": [],
    }
    return key, steps, template
