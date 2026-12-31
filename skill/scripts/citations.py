"""Match extracted bibliography entries to source records, never by array position."""

import re
import time
from urllib.parse import quote

from core import norm, uniq
from sources import ARX, CR, OA, SS, arxiv, doi, eid, parallel


def check_refs(fetch, refs, paper=None):
    if not refs:
        return []
    p = paper or {}
    deadline = time.monotonic() + 12

    def request(*args, **kwargs):
        return fetch.request(*args, **kwargs, deadline=deadline)

    def alex():
        work = eid((p.get("links") or {}).get("openAlex"))
        key = work if re.fullmatch(r"W\d+", work or "") else None
        if not key and doi(p.get("doi")):
            key = "https://doi.org/" + quote(doi(p["doi"]), safe="/")
        if not key and p.get("arxivId"):
            key = "https://doi.org/10.48550/arxiv." + quote(p["arxivId"], safe="")
        if not key and p.get("title"):
            data = (
                request(
                    "openalex",
                    OA + "works",
                    {
                        "search": p["title"],
                        "per_page": 3,
                        "select": "title,id,referenced_works",
                    },
                )
                or {}
            )
            main = next(
                (
                    w
                    for w in data.get("results", [])
                    if norm(w.get("title")) == norm(p["title"])
                ),
                {},
            )
        elif not key:
            return []
        else:
            main = (
                request(
                    "openalex", OA + "works/" + key, {"select": "id,referenced_works"}
                )
                or {}
            )
        ids = uniq(eid(i) for i in main.get("referenced_works") or [])
        result = []
        for i in range(0, len(ids), 50):
            data = (
                request(
                    "openalex",
                    OA + "works",
                    {
                        "filter": "openalex:" + "|".join(ids[i : i + 50]),
                        "select": "id,title,doi",
                        "per_page": 50,
                    },
                )
                or {}
            )
            if not data:
                break
            result.extend(data.get("results") or [])
        return result

    def identifier(d, a):
        return "DOI:" + d if d else "ARXIV:" + a if a else None

    def scholar():
        main = identifier(doi(p.get("doi")), p.get("arxivId"))
        ids = uniq([main] + [identifier(doi(r), arxiv(r)) for r in refs])
        result = []
        for i in range(0, len(ids), 500):
            # Only the parent paper may contribute its bibliography.
            rows = (
                request(
                    "semantic_scholar",
                    SS + "paper/batch",
                    {
                        "fields": "title,externalIds,references.title,references.externalIds"
                    },
                    body={"ids": ids[i : i + 500]},
                )
                or []
            )
            if not isinstance(rows, list):
                break
            for row in rows:
                if not row:
                    continue
                ext = row.get("externalIds") or {}
                # A provider can omit, reorder or normalize requested IDs.
                if (
                    (doi(p.get("doi")) and doi(p.get("doi")) == doi(ext.get("DOI")))
                    or (p.get("arxivId") and p["arxivId"] == ext.get("ArXiv"))
                    or (p.get("title") and norm(p["title"]) == norm(row.get("title")))
                    or (main and len(ids) == 1 and len(rows) == 1 and not ext)
                ):
                    result.extend(row.get("references") or [])
                else:
                    result.append(row)
        return result

    oa, ss = parallel([alex, scholar], lambda f: f(), threads=2)
    rows = [dict(reference=r, sources=[], status="unresolved") for r in refs]

    def match(row, src, records):
        text = norm(row["reference"])
        d, a = doi(row["reference"]), arxiv(row["reference"])
        for item in records:
            if not item:
                continue
            ext = item.get("externalIds") or {}
            title = norm(item.get("title"))
            other = doi(item.get("doi") or ext.get("DOI"))
            if d and other and d != other:
                continue
            if a and ext.get("ArXiv") and a != arxiv(ext["ArXiv"]):
                continue
            if (
                (d and d == other)
                or (a and a == ext.get("ArXiv"))
                or (len(title) >= 12 and title in text)
            ):
                row["sources"].append(src)
                return

    for row in rows:
        match(row, "openalex", oa)
        match(row, "semantic_scholar", ss)
    # A verified match needs two distinct authorities, not two calls to one service.
    missing = [r for r in rows if len(r["sources"]) < 2]

    # One arXiv batch and at most three targeted Crossref lookups, even during outages.
    def preprints():
        ids = uniq(arxiv(r["reference"]) for r in missing)[:100]
        if ids:
            doc = request(
                "arxiv",
                ARX,
                {"id_list": ",".join(ids), "max_results": len(ids)},
                fmt="xml",
            )
            if doc is not None:
                records = [
                    {
                        "title": e.findtext("{*}title"),
                        "externalIds": {"ArXiv": arxiv(e.findtext("{*}id"))},
                    }
                    for e in doc.findall("{*}entry")
                ]
                for row in missing:
                    if arxiv(row["reference"]):
                        match(row, "arxiv", records)

    def crossref():
        targets = [
            r for r in missing if not arxiv(r["reference"]) or doi(r["reference"])
        ]
        for row in sorted(
            targets, key=lambda r: (not doi(r["reference"]), not r["sources"])
        )[:3]:
            text = row["reference"]
            d = doi(text)
            data = (
                request(
                    "crossref",
                    CR + "/" + quote(d, safe="/") if d else CR,
                    {} if d else {"query.bibliographic": text[:500], "rows": 2},
                )
                or {}
            )
            msg = data.get("message") or {}
            if isinstance(msg, dict):
                match(
                    row,
                    "crossref",
                    [
                        dict(title=(x.get("title") or [""])[0], doi=x.get("DOI"))
                        for x in ([msg] if d else msg.get("items", []))
                    ],
                )

    if missing:
        parallel([preprints, crossref], lambda f: f(), threads=2)
    for row in rows:
        row["status"] = (
            "verified"
            if len(row["sources"]) > 1
            else "single_source"
            if row["sources"]
            else "unresolved"
        )
    return rows
