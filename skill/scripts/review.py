"""Evidence creation and six-step per-paper scanner. The invoking Agent performs step 4."""

import hashlib
import io
from fractions import Fraction
from intervals import audit
import os
import re
import statistics
import time
from collections import Counter
from pathlib import Path

import pymupdf as fitz
import requests
from citations import check_refs
from core import norm, now, save, uid, uniq
from defusedxml import ElementTree as ET
from digest import tables_on_page, write_digest
from PIL import Image, ImageOps
from resolve import merge_works
from sources import paper_search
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
            op = {
                "+": "sum",
                "−": "difference",
                "-": "difference",
                "*": "product",
                "×": "product",
                "/": "ratio",
            }[m[2]]
            # Bare integer equations are exact arithmetic, not rounded table cells.
            values = [m[1], m[3], m[4]]
            if all(v.isdigit() for v in values):
                values = [{"exact": v} for v in values]
            try:
                result = audit(
                    dict(operation=op, values=values[:2], reported=values[2])
                )
            except ValueError:
                continue
            if not result["overlap"]:
                a, b = Fraction(m[1]), Fraction(m[3])
                computed = {
                    "sum": a + b,
                    "difference": a - b,
                    "product": a * b,
                    "ratio": a / b if b else None,
                }[op]
                results.append(
                    {
                        "type": "arithmetic",
                        "text": m[0],
                        "computed": int(computed)
                        if computed.denominator == 1
                        else str(computed),
                        "bounds": result,
                    }
                )
        values = re.findall(r"(?<![\w.])\d+(?:\.\d+)?(?![\w.])", line)
        if len(values) >= 7:
            numbers = list(map(Fraction, values))
            delta = [a - b for a, b in zip(numbers[1:], numbers)]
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


def layout_references(doc):
    existing = doc["references"]
    if doc["grobid"]["status"] == "ok" and any(
        i["type"] == "biblStruct" for i in doc["grobid"]["items"]
    ):
        return existing
    blocks = []
    begun = False
    end = False
    for page in doc["pages"]:
        for block in page["blocks"]:
            text = block["text"].strip()
            if not begun:
                marker = re.search(
                    r"(?im)^(?:(?:[0-9.]+\s+)?(?:bibliographic(?:al)?\s+)?references|bibliography)\s*$",
                    text,
                )
                if not marker:
                    continue
                text = text[marker.end() :].strip()
                begun = True
            if re.match(r"^(?:[A-Z]\.?\s*\n[A-Z]|[A-Z]\.\d+\s+)", text) or re.match(
                r"(?i)^(?:appendix|appendices|supplementary (?:information|material)|publisher.s note|acknowledg(?:e)?ments)\b",
                text,
            ):
                end = True
                break
            if (
                not text
                or re.fullmatch(r"\d+", text)
                or re.match(
                    r"^(Published as a conference paper|Under review as a conference paper|Journal of King Saud|768\nPage )",
                    text,
                )
            ):
                continue
            blocks.append((block["bbox"][0], text))
        if end:
            break
    if not blocks or re.match(r"^\[\d+\]", blocks[0][1]):
        return existing
    # Each column's left edge repeats for each new hanging-indent reference.
    columns = Counter(round(x) for x, t in blocks)
    bases = [
        x
        for x, k in columns.items()
        if k >= 3
        and sum(columns[v] for v in range(x + 6, x + 18)) >= 3
        and not any(columns[v] > 5 for v in range(x - 16, x - 5))
    ]
    if not bases:
        return existing
    pieces = []
    for x, text in blocks:
        if not pieces or (
            min(abs(x - b) for b in bases) < 2
            and (text[0].isupper() or text[0].isnumeric() or text.startswith("van "))
        ):
            pieces.append([text])
        else:
            pieces[-1].append(text)
    refs = []
    for group in pieces:
        s = " ".join(re.sub(r"(?<=\w)-\n(?=[a-z])", "", "\n".join(group)).split())
        if len(s) > 36 and re.search(r"\b(?:19|20)\d\d[a-z]?\b", s):
            refs.append(s)
    if len(refs) > len(existing) and len(refs) >= 4:
        return list(dict.fromkeys(refs))
    return existing


def parse_pdf(path, use_grobid=False):
    tei = grobid(path) if use_grobid else {"status": "disabled", "items": []}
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
                if item["width"] * item["height"] > 20000000:
                    images[-1]["error"] = "pixel_limit"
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
                {
                    "page": number,
                    "text": text,
                    "blocks": blocks,
                    "images": images,
                    "tables": tables_on_page(page, text),
                }
            )
    all_text = "\n".join(x["text"] for x in pages)
    refs = [row["text"] for row in tei["items"] if row["type"] == "biblStruct"]
    if not refs:
        split = re.split(
            r"(?im)^\s*(?:[0-9.]+\s+)?(?:references|bibliography|参考文献)\s*$",
            all_text,
        )
        if len(split) > 1:
            refs = split_references(split[-1])
            bracketed = re.split(
                r"(?m)(?=^\[[^\]\n]{2,95}?(?:19|20)\d{2}[a-z]?\]\s)", split[-1]
            )
            named = [
                " ".join(v.replace("-\n", "").split())
                for v in bracketed
                if v.startswith("[")
            ]
            if len(named) >= 4 and len(named) > len(refs):
                refs = named
    refs = layout_references({"pages": pages, "references": uniq(refs), "grobid": tei})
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
        fitz.Rect(w[:4])
        for w in words
        if re.fullmatch(r"(?:Table|表)\d*[:.：]?", w[4], re.I)
        and w[1] <= target.y1
        and w[0] <= target.x1
    ]
    hinted = bool(re.search(r"表|table", str(loc.get("location", "")), re.I))
    if not labels and not hinted:
        return None
    # Horizontal rules in booktabs tables bound the header, even in borderless cells.
    rules = [
        p["rect"]
        for p in page.get_drawings()
        if p.get("rect") is not None
        and p["rect"].width > 65
        and p["rect"].height < 3
        and p["rect"].x0 <= target.x1
        and p["rect"].x1 >= target.x0
        and p["rect"].y0 < target.y1
    ]
    above = [r for r in rules if r.y1 <= target.y0 + 2]
    if not hinted and not any(0 < target.y0 - r.y0 < 100 for r in above):
        return None
    anchor = max((r.y0 for r in labels if r.x0 <= target.x1), default=target.y0 - 115)
    nearby = [r for r in above if r.y0 >= anchor - 2] if labels else above
    if nearby:
        top = min(nearby, key=lambda r: r.y0)
        return fitz.Rect(
            top.x0, min(top.y0, anchor) if labels else top.y0 - 32, top.x1, target.y1
        )
    if hinted:
        # Borderless table: include the column labels even for a narrow cell.
        nearby = [fitz.Rect(w[:4]) for w in words if anchor - 2 <= w[1] <= target.y1]
        context = fitz.Rect(target.x0, anchor, target.x1, target.y1)
        for word in nearby:
            context |= word
        return context


def locate_row(page, text):
    """Only accept a unique, contiguous sequence of verbatim cells on one baseline."""
    if "|" not in text or "…" in text:
        return None
    tokens = [
        w
        for cell in text.strip("|").split("|")
        for w in cell.strip().strip("*").split()
    ]
    if len(tokens) < 3:
        return None
    words = page.get_text("words")
    choices = []
    for first in words:
        if first[4] != tokens[0]:
            continue
        line = sorted(
            (w for w in words if abs((w[1] + w[3] - first[1] - first[3]) / 2) < 3),
            key=lambda w: w[0],
        )
        start = line.index(first)
        cells = line[start : start + len(tokens)]
        if [w[4] for w in cells] == tokens:
            box = fitz.Rect(first[:4])
            for w in cells:
                box |= fitz.Rect(w[:4])
            choices.append(box)
    return choices[0] if len(choices) == 1 else None


# Legacy reviews sometimes only carry an English category. Preserve their
# evidence and grading, but never use a machine key as visible copy.
LABELS = {
    "arithmetic": "数值复算",
    "speedup_arithmetic": "加速倍率",
    "ablation_arithmetic": "消融实验复算",
    "payload_accounting": "有效载荷计算",
    "mean_error": "均值计算",
    "ratio_error": "倍率计算",
    "figure_text_inconsistency": "图文对照",
    "numerical_inconsistency": "数值对照",
    "experimental_evidence_gap": "实验证据",
    "evaluation_protocol": "评测规则",
    "formula_derivation": "公式推导",
    "citation_mismatch": "引文对应",
}


def clean_text(value):
    return " ".join(value.split()) if isinstance(value, str) else ""


def chinese(value):
    return bool(re.search(r"[\u4e00-\u9fff]", value)) and not re.search(
        r"[a-zA-Z]+_[a-zA-Z]+", value
    )


def issue_label(value, default="原文核对"):
    value = clean_text(value)
    if chinese(value) and len(value) <= 20:
        return value
    return LABELS.get(value.lower(), default)


def issue_copy(finding):
    description = clean_text(finding["description"])
    if not description:
        raise ValueError("缺少问题说明")
    label = issue_label(finding["type"])
    headline = clean_text(finding.get("headline") or finding.get("title"))
    summary = clean_text(finding.get("summary"))
    # A missing short field in a saved draft must not change the grade or
    # turn a clipped number or incomplete quotation into a new claim.
    if not chinese(headline) or len(headline) > 36:
        headline = (
            label
            if re.search(r"不符|不一致|错误|缺口|缺失|不成立|矛盾", label)
            else f"{label}仍需核实"
        )
    if not chinese(summary) or len(summary) > 36 or summary.endswith(("...", "…")):
        first = description.partition("。")[0]
        if chinese(first) and len(first) < 36 and not first.endswith(("...", "…")):
            summary = first + "。"
        else:
            page = int(finding["screenshots"][0]["page"])
            summary = f"相关证据见论文第{page}页的红框。"
    return {
        "type": label,
        "headline": headline,
        "summary": summary,
        "description": description,
    }


def short_caption(loc, page, description, used):
    """Keep each caption tied to a verified page, never to the issue prose."""
    supplied = clean_text(loc.get("caption"))
    location = clean_text(loc.get("location"))
    prefix = f"第{page}页"
    candidates = [supplied]
    if location and location != description:
        candidates.append(
            location if location.startswith(prefix) else f"{prefix} · {location}"
        )
        # Preserve an exact source locator when its full explanation is long.
        locator = re.search(
            r"第[\d.]+节|附录[A-Z][\d.]*|(?:表|图|式|定理|命题|假设)\s*[(（]?[\dIVX]+(?:\.\d+)*[)）]?",
            location,
        )
        if locator:
            candidates.append(f"{prefix} · {locator.group()}")
    if "block" in loc:
        candidates.append(f"{prefix} · 原文块{loc['block']}")
    for caption in candidates:
        if (
            chinese(caption)
            and len(caption) <= 20
            and caption != description
            and caption not in used
            and not caption.endswith(("...", "…"))
        ):
            return caption
    # The page was checked against the PDF. Never guess a section or table.
    number = len(used) + 1
    while True:
        caption = f"{prefix} · 红框{number}"
        if caption not in used and caption != description:
            return caption
        number += 1


def screenshot(path, loc, meta, root, description="", used_captions=None):
    with fitz.open(path) as doc:
        page_number = int(loc["page"])
        if not 1 <= page_number <= len(doc):
            raise ValueError("PDF 页码超出范围")
        page = doc[page_number - 1]
        if "block" in loc:
            blocks = [b for b in page.get_text("blocks") if b[6] == 0]
            idx = loc["block"]
            if type(idx) is not int or not 0 <= idx < len(blocks):
                raise ValueError("证据块不存在")
            target = fitz.Rect(blocks[idx][:4])
        elif loc.get("targetBox") or loc.get("bbox"):
            target = fitz.Rect(loc.get("targetBox") or loc["bbox"])
        else:
            matches = page.search_for(loc["text"])
            index = int(loc.get("index", 0))
            if not matches and index == 0:
                target = locate_row(page, loc["text"])
                if target is None:
                    raise ValueError("证据原文未命中，请使用该版本同页的文字或坐标")
            elif 0 <= index < len(matches):
                target = matches[index]
            else:
                raise ValueError("证据索引超出范围")
        target = target & (page.rect * page.derotation_matrix)
        if target.is_empty:
            raise ValueError("证据区域超出页面")
        clip = (target + (-24, -24, 24, 24)) & (page.rect * page.derotation_matrix)
        context = table_context(page, target, loc)
        if context is not None:
            clip = (clip | (context + (-8, -8, 8, 0))) & (
                page.rect * page.derotation_matrix
            )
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
        caption=short_caption(loc, page_number, description, used_captions or set()),
        location=loc.get("location") or loc.get("text") or str(target),
        detectionTool="PyMuPDF " + str(fitz.__version__),
        createdAt=now(),
    )


def screen_issue(finding):
    """Filter display precision before asking whether the discrepancy is material."""
    kind = finding["type"]
    description = finding["description"]
    check = finding.get("calculation")
    note = {"type": issue_label(kind, "备注"), "description": description}
    if check:
        bounds = audit(check)
        note.update(calculation=check, bounds=bounds)
        if bounds["overlap"]:
            # A correct total cannot audit a separate attribution claim. Do not
            # treat contradictory agent output as a passing or failed paper.
            impact = str(finding.get("impactOnConclusion") or "")
            if re.search(
                r"区间(?:完全)?不相交|区间(?:并)?不重叠|disjoint intervals",
                impact,
                re.I,
            ):
                raise ValueError(
                    "说理与复算区间冲突，请核对 calculation 是否指向同一项主张"
                )
            return dict(note, reason="理论区间与报告值的显示区间相交，可由舍入解释")
    impact = finding.get("impactOnConclusion")
    if (
        finding.get("severity") not in {"major", "critical"}
        or not isinstance(impact, str)
        or not impact.strip()
        or impact.strip().lower()
        in {"n/a", "none", "unknown", "待定", "无", "无影响", "不明确"}
        or re.search(
            r"不影响(?:核心|主要|论文)?(?:结论|排名|胜负)|无实质影响|does not affect (?:the )?(?:ranking|conclusion)",
            impact,
            re.I,
        )
    ):
        return dict(note, reason="未说明对核心结论或比较的实质影响")
    if not check and re.search(
        r"arithmetic|ratio_error|mean_error|算术|数值复算|加速倍率|消融实验复算"
        r"|(?:均值|倍率|合计|加和|降幅|增幅)(?:计算|错误)",
        kind,
        re.IGNORECASE,
    ):
        raise ValueError("算术问题缺少带原始显示精度的 calculation")
    return None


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
    used_captions = set()
    notes = []
    for note in review.get("minorNotes") or []:
        if isinstance(note, str):
            note = {"description": note}
        if not isinstance(note, dict) or not note.get("description"):
            raise ValueError("minorNotes 缺少说明")
        notes.append(
            {
                "type": issue_label(note.get("type"), "备注"),
                "description": note["description"],
                "reason": note.get("reason") or "不影响核心结论",
            }
        )
    if not review.get("issues") and review["color"] != "green":
        return pending
    for finding in review.get("issues", []):
        minor = screen_issue(finding)
        if minor:
            notes.append(minor)
            continue
        if not finding.get("screenshots"):
            return pending
        fields = issue_copy(finding)
        shots = []
        for item in finding["screenshots"]:
            shot = screenshot(
                pdf, item, meta, root, fields["description"], used_captions
            )
            used_captions.add(shot["caption"])
            shots.append(shot)
        issues.append(
            {
                **fields,
                "severity": finding["severity"],
                "impactOnConclusion": finding["impactOnConclusion"].strip(),
                **(
                    {
                        "calculation": finding["calculation"],
                        "bounds": audit(finding["calculation"]),
                    }
                    if finding.get("calculation")
                    else {}
                ),
                "screenshots": shots,
            }
        )
    color = (
        "red"
        if any(i["severity"] == "critical" for i in issues)
        else "yellow"
        if issues
        else "green"
    )
    return {
        "color": color,
        "minorNotes": notes,
        "issues": issues,
        "status": "completed",
        "checkedAt": now(),
    }


def inspect_paper(fetch, p, root, reviews, ref_limit=None, use_grobid=False):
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
            parsed = parse_pdf(pdf, use_grobid)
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
    started = time.monotonic()
    checks = check_refs(fetch, refs[:ref_limit], p)
    ref_ms = round(1000 * (time.monotonic() - started))
    code = pull_code(
        fetch,
        [p["codeUrl"]] if p.get("codeUrl") else parsed.get("repositories", []),
        folder,
    )
    step(
        "rule_check",
        "ok"
        if parsed
        and refs
        and len(checks) == len(refs)
        and all(row["status"] == "verified" for row in checks)
        else "partial",
        references=checks,
        referencesMs=ref_ms,
        partialRefs=len(refs) - sum(r["status"] == "verified" for r in checks),
        referencesTotal=len(refs),
        findings=parsed.get("findings", []),
        code=code,
    )
    write_digest(folder, p, parsed, steps[2])
    grade_paper(p, root, steps, reviews.get(key) or {})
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
        "minorNotes": [],
        "issues": [],
    }
    return key, steps, template


def grade_paper(p, root, steps, review):
    key = steps[0]["paperId"]
    meta = steps[0]["pdf"]
    rules = steps[2]
    checks = rules["references"]
    refs = rules["referencesTotal"]
    pdf = root / "papers" / key / "paper.pdf"
    if meta and hashlib.sha256(pdf.read_bytes()).hexdigest() != meta["pdfHash"]:
        raise ValueError("核查期间原文发生变化")
    parsed = steps[1]["status"] == "ok"

    def step(name, status, **details):
        steps.append(dict(step=name, paperId=key, status=status, at=now(), **details))

    verified = bool(p.get("bibliographicVerified") and parsed and len(checks) == refs)
    reason = review.get("reason")
    if review.get("stages") and review["stages"][-1]["status"] != "ok":
        reason = review["stages"][-1].get("error") or "模型记录不全"
    if review.get("color") == "green" and not refs and not review.get("citationReview"):
        verified = False
        reason = "未提取到引用，缺少 citationReview"
    elif len(checks) < refs:
        reason = "参考文献仅完成部分检索，需取消 --ref-limit 后复核"
    elif review and not review.get("citationReview"):
        reason = (
            (str(reason) + "。") if reason else ""
        ) + "缺少 citationReview，引用核验覆盖见 partialRefs"
    try:
        report = report_from_agent(review, meta, pdf, root, verified)
    except (KeyError, TypeError, ValueError, AttributeError, RuntimeError) as exc:
        if not review.get("stages") or review.get("pdfHash") != meta.get("pdfHash"):
            raise
        reason = "模型证据需要复核 " + str(exc)[:100]
        report = {"color": None, "issues": [], "status": "pending"}
    if report.get("color") == "green" and not refs and not review.get("citationReview"):
        report = {"color": None, "issues": [], "status": "pending"}
        reason = "未提取到引用，缺少 citationReview"
    report.update(partialRefs=rules["partialRefs"], referencesTotal=refs)
    step(
        "llm_deep_review",
        "ok" if report["color"] else "pending",
        stages=review.get("stages", []),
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
        minorNotes=report.get("minorNotes", []),
    )
    step("local_output", "ok", reportStatus=report["status"])
    if reason:
        report["reason"] = reason
    if report["color"]:
        report.update(
            modelName=review["modelName"],
            execution=review.get("execution"),
            pdfVersion=meta["pdfVersion"],
            pdfHash=meta["pdfHash"],
        )
    p.update(paperId=key, report=report)
