"""Source adapters. Coverage is logged per request; a failed request never means zero results."""

import hashlib
import json
import multiprocessing
from concurrent.futures import ProcessPoolExecutor
import os
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import quote

import requests
from core import as_list, norm, now, school_names, uid, uniq, variants
from defusedxml import ElementTree as ET

DB = "https://api.dblp.org/v1/"
SS = "https://api.semanticscholar.org/graph/v1/"
OA = "https://api.openalex.org/"
CR = "https://api.crossref.org/works"
OR = "https://api2.openreview.net/"
ORCID = "https://pub.orcid.org/v3.0/"
ARX = "https://export.arxiv.org/api/query"
RATE = {
    "dblp": 0.52,
    "semantic_scholar": 1.05,
    "arxiv": 3.05,
    "crossref": 1.05,
    "orcid": 0.12,
}
LOCKS = {}
LAST = {}
PAUSED = {}
# Share one request limit across paper processes, including nested citation lookups.
NETWORK_SLOTS = threading.BoundedSemaphore(4)


def use_slots(slots):
    global NETWORK_SLOTS
    NETWORK_SLOTS = slots


def paper_pool(jobs):
    ctx = multiprocessing.get_context()
    return ProcessPoolExecutor(
        max_workers=max(1, min(4, jobs)),
        mp_context=ctx,
        initializer=use_slots,
        initargs=(ctx.BoundedSemaphore(4),),
    )


def eid(s):
    return str(s or "").rstrip("/").split("/")[-1] or None


def doi(s):
    m = re.search(r"10\.\d{4,9}/[^\s<>\"#?]+", str(s or ""), re.IGNORECASE)
    return m[0].rstrip(".,;").lower() if m else None


def arxiv(s):
    m = re.search(
        r"(?:arxiv[:/. ]+|/abs/|/pdf/|^)(\d{4}\.\d{4,5})(?:v\d+)?",
        str(s or ""),
        re.IGNORECASE,
    )
    return m[1] if m else None


def author_name(name):
    return re.sub(r" \d{4}$", "", str(name or "")).strip()


def parallel(items, func, threads=4):
    with ThreadPoolExecutor(max_workers=min(4, threads)) as pool:
        return list(pool.map(func, items))


class Fetch:
    def __init__(self, root, sources=None, timeout=15):
        self.cache = (
            Path(os.environ["YATN_CACHE_DIR"])
            if os.getenv("YATN_CACHE_DIR")
            else Path(root) / "cache"
        )
        self.cache.mkdir(parents=True, exist_ok=True)
        self.log = []
        self.allowed = set(sources.split(",")) if sources else None
        self.timeout = timeout

    def enabled(self, src):
        return self.allowed is None or src in self.allowed

    def request(self, src, url, params=None, fmt="json", *, body=None, deadline=None):
        if not self.enabled(src):
            return None
        params = dict(params or {})
        query = requests.Request("GET", url, params=params).prepare().url
        key = uid(
            query + fmt + (json.dumps(body, sort_keys=True) if body is not None else "")
        )
        row = {"source": src, "url": query, "startedAt": now()}
        if body is not None:
            row.update(method="POST", batchSize=len(body["ids"]), batchKey=key)
        start = time.monotonic()
        headers = {
            "User-Agent": "you-are-the-next/0.1",
            "Accept": "application/json" if fmt == "json" else "*/*",
        }
        # Credentials are never placed in request logs.
        if src == "dblp":
            params["app"] = "yatn_0.1"
        if src == "openalex":
            key_oa = os.getenv("OPENALEX_API_KEY") or os.getenv("OPENALEX_KEY")
            if key_oa:
                params["api_key"] = key_oa
            if os.getenv("CONTACT_EMAIL"):
                params["mailto"] = os.environ["CONTACT_EMAIL"]
        if src == "semantic_scholar":
            key_s2 = os.getenv("S2_API_KEY") or os.getenv("SEMANTIC_SCHOLAR_API_KEY")
            if key_s2:
                headers["x-api-key"] = key_s2
        if src == "openreview" and os.getenv("OPENREVIEW_TOKEN"):
            headers["Authorization"] = "Bearer " + os.environ["OPENREVIEW_TOKEN"]
        if src == "crossref" and os.getenv("CONTACT_EMAIL"):
            params["mailto"] = os.environ["CONTACT_EMAIL"]
        if src in ("unpaywall", "ieee", "serpapi"):
            secret, param = {
                "unpaywall": ("CONTACT_EMAIL", "email"),
                "ieee": ("IEEE_API_KEY", "apikey"),
                "serpapi": ("SERPAPI_KEY", "api_key"),
            }[src]
            if not os.getenv(secret):
                self.log.append(dict(row, status="missing_config", field=secret))
                return None
            params[param] = os.environ[secret]
        path = self.cache / key
        try:
            lock = LOCKS.setdefault(src, threading.Lock())
            if not lock.acquire(
                timeout=-1 if deadline is None else max(0, deadline - time.monotonic())
            ):
                row.update(status="timeout")
                return None
            try:
                if path.is_file():
                    blob = path.read_bytes()
                    row.update(cached=True)
                else:
                    if time.monotonic() < PAUSED.get(src, 0):
                        row.update(status="backoff")
                        return None
                    delay = max(
                        0, LAST.get(src, 0) + RATE.get(src, 0.12) - time.monotonic()
                    )
                    timeout = self.timeout
                    if deadline is not None:
                        timeout = min(timeout, 4, deadline - time.monotonic() - delay)
                        if timeout < 0.25:
                            row.update(status="timeout")
                            return None
                    time.sleep(delay)
                    LAST[src] = time.monotonic()
                    kwargs = dict(params=params, headers=headers, timeout=timeout)
                    if not NETWORK_SLOTS.acquire(
                        timeout=None
                        if deadline is None
                        else max(0, deadline - time.monotonic())
                    ):
                        row.update(status="timeout")
                        return None
                    try:
                        if deadline is not None:
                            remaining = deadline - time.monotonic()
                            if remaining <= 0:
                                row.update(status="timeout")
                                return None
                            kwargs["timeout"] = min(remaining, timeout)
                        res = (
                            requests.get(url, **kwargs)
                            if body is None
                            else requests.post(url, json=body, **kwargs)
                        )
                    finally:
                        NETWORK_SLOTS.release()
                    row["http"] = res.status_code
                    if res.status_code == 429:
                        retry = res.headers.get("Retry-After", "")
                        PAUSED[src] = time.monotonic() + (
                            int(retry) if retry.isdecimal() else 60
                        )
                    res.raise_for_status()
                    blob = res.content
                if fmt == "xml":
                    value = ET.fromstring(blob)
                elif fmt == "pdf":
                    if b"%PDF-" not in blob[:1024]:
                        raise ValueError("invalid_pdf")
                    value = blob
                elif fmt == "text":
                    value = blob.decode("utf-8", "replace")
                else:
                    value = json.loads(blob)
                if not row.get("cached"):
                    import tempfile

                    with tempfile.NamedTemporaryFile(
                        dir=self.cache, delete=False
                    ) as tmp:
                        tmp.write(blob)
                    Path(tmp.name).replace(path)
                row.update(
                    status="ok",
                    bytes=len(blob),
                    sha256=hashlib.sha256(blob).hexdigest(),
                )
                return value
            finally:
                lock.release()
        except (OSError, ValueError, ET.ParseError, requests.RequestException) as exc:
            row.update(status="failed", error=type(exc).__name__)
            return None
        finally:
            row["elapsedMs"] = round((time.monotonic() - start) * 1000)
            self.log.append(row)


def db_info(fetch, pid):
    doc = fetch.request("dblp", DB + "pid/" + quote(pid, safe="/") + ".xml", fmt="xml")
    if doc is None:
        return {}, []
    links = [s.text for s in doc.findall("person/url") if s.text]
    candidate = {
        "source": "dblp",
        "name": author_name(doc.get("name")),
        "dblpPid": pid,
        "orcid": next((eid(s) for s in links if "orcid.org/" in s), None),
        "affiliations": [
            s.text for s in doc.findall("person/note[@type='affiliation']")
        ],
        "links": links,
        "chineseName": doc.findtext("person/note[@type='uname']"),
    }
    papers = []
    for item in doc.findall("./r/*"):
        key = item.get("key", "")
        if item.tag not in ("article", "inproceedings", "incollection"):
            continue
        urls = [e.text for e in item.findall("ee") if e.text]
        ids = {
            author_name(a.text): a.get("orcid")
            for a in item.findall("author")
            if a.get("orcid")
        }
        authors = [author_name(a.text) for a in item.findall("author")]
        person = next((a for a in item.findall("author") if a.get("pid") == pid), None)
        paper_doi = next((doi(s) for s in urls if doi(s)), None)
        ax = next((arxiv(s) for s in urls if arxiv(s)), None)
        title = item.find("title")
        if title is None:
            continue
        papers.append(
            {
                "title": "".join(title.itertext()).rstrip("."),
                "year": int(item.findtext("year") or 0),
                "authors": authors,
                "authorOrcids": ids,
                "authorOrcid": person.get("orcid") if person is not None else None,
                "dblpKey": key,
                "ownerPid": pid,
                "doi": paper_doi,
                "arxivId": ax,
                "source": "dblp",
                "venue": item.findtext("booktitle") or item.findtext("journal") or "",
                "pdfUrl": next((u for u in urls if u.lower().endswith(".pdf")), None),
                "links": {
                    "dblp": "https://dblp.org/rec/" + key,
                    "original": next(iter(urls), None),
                },
            }
        )
    return candidate, papers


def db_hits(fetch, kind, text):
    result = []
    while True:
        obj = fetch.request(
            "dblp",
            DB + "search/" + kind + "/api",
            {"q": text, "format": "json", "h": 1000, "f": len(result)},
        )
        hits = (obj or {}).get("result", {}).get("hits", {})
        rows = as_list(hits.get("hit"))
        result.extend(h["info"] for h in rows if h.get("info"))
        if not rows or len(result) >= int(hits.get("@total", 0)):
            break
    return result


def people(fetch, q):
    names = uniq([*as_list(q.get("nameVariants")), *variants(q.get("personName"))])
    latin = [n for n in names if n.isascii() and not re.search(r"\b[A-Z]\.", n)]
    if not latin:
        return []
    valid = {norm(n) for n in latin}

    def lookup(src):
        found = []
        if not fetch.enabled(src):
            return found
        for n in latin:
            if src == "dblp":
                for h in db_hits(fetch, "author", n):
                    name = author_name(h.get("author"))
                    if norm(name) not in valid:
                        continue
                    notes = as_list((h.get("notes") or {}).get("note"))
                    found.append(
                        {
                            "source": src,
                            "name": name,
                            "dblpPid": h.get("url", "").split("/pid/")[-1],
                            "affiliations": [
                                o.get("text")
                                for o in notes
                                if o.get("@type") == "affiliation"
                            ],
                            "chineseName": next(
                                (
                                    o.get("text")
                                    for o in notes
                                    if o.get("@type") == "uname"
                                ),
                                None,
                            ),
                        }
                    )
            elif src == "semantic_scholar":
                obj = fetch.request(
                    src,
                    SS + "author/search",
                    {
                        "query": n,
                        "fields": "name,affiliations,homepage,externalIds,paperCount",
                        "limit": 100,
                    },
                )
                for a in (obj or {}).get("data", []):
                    if norm(a.get("name")) in valid:
                        found.append(
                            {
                                "source": src,
                                "name": a["name"],
                                "semanticScholarId": a["authorId"],
                                "orcid": (a.get("externalIds") or {}).get("ORCID"),
                                "affiliations": a.get("affiliations") or [],
                                "homepage": a.get("homepage"),
                            }
                        )
            elif src == "openalex":
                obj = fetch.request(src, OA + "authors", {"search": n, "per_page": 100})
                for a in (obj or {}).get("results", []):
                    if norm(a["display_name"]) in valid:
                        found.append(
                            {
                                "source": src,
                                "name": a["display_name"],
                                "openAlexId": eid(a["id"]),
                                "orcid": eid(a.get("orcid")),
                                "affiliations": [
                                    v["institution"]["display_name"]
                                    for v in a.get("affiliations", [])
                                ],
                                "affiliationYears": a.get("affiliations", []),
                            }
                        )
            elif src == "orcid":
                parts = n.split()
                query = f'given-names:"{parts[0]}" AND family-name:"{parts[-1]}"'
                if q.get("school"):
                    query += (
                        " AND ("
                        + " OR ".join(
                            f'affiliation-org-name:"{v}"' for v in school_names(q)
                        )
                        + ")"
                    )
                obj = fetch.request(
                    src, ORCID + "expanded-search/", {"q": query, "rows": 100}
                )
                for a in (obj or {}).get("expanded-result") or []:
                    name = (
                        (a.get("given-names") or "")
                        + " "
                        + (a.get("family-names") or "")
                    )
                    if norm(name) in valid:
                        found.append(
                            {
                                "source": src,
                                "name": name,
                                "orcid": a["orcid-id"],
                                "affiliations": a.get("institution-name") or [],
                            }
                        )
            elif src == "openreview":
                obj = fetch.request(src, OR + "profiles/search", {"fullname": n})
                for a in (obj or {}).get("profiles", []):
                    c = a["content"]
                    found.append(
                        {
                            "source": src,
                            "name": n,
                            "openReviewId": a["id"],
                            "orcid": eid(c.get("orcid")),
                            "homepage": c.get("homepage"),
                            "affiliations": [
                                h.get("institution", {}).get("name")
                                for h in c.get("history", [])
                            ],
                        }
                    )
            if fetch.log and any(
                t["source"] == src and t.get("http") in (401, 403, 429)
                for t in fetch.log
            ):
                break
        return found

    rows = parallel(
        ["dblp", "semantic_scholar", "openalex", "orcid", "openreview"], lookup
    )
    return list({json.dumps(o, sort_keys=True): o for r in rows for o in r}.values())


def ss_paper(x):
    ids = x.get("externalIds") or {}
    return {
        "title": x.get("title"),
        "source": "semantic_scholar",
        "year": x.get("year"),
        "doi": doi(ids.get("DOI")),
        "arxivId": ids.get("ArXiv"),
        "venue": x.get("venue") or "",
        "authors": [a.get("name") for a in x.get("authors") or []],
        "pdfUrl": (x.get("openAccessPdf") or {}).get("url"),
        "links": {"semanticScholar": x.get("url")},
    }


def oa_paper(x):
    authors = x.get("authorships") or []
    loc = x.get("primary_location") or {}
    return {
        "title": x.get("display_name"),
        "source": "openalex",
        "year": x.get("publication_year"),
        "venue": (loc.get("source") or {}).get("display_name") or "",
        "doi": doi(x.get("doi")),
        "type": x.get("type"),
        "retracted": x.get("is_retracted"),
        "authors": [a["author"].get("display_name") for a in authors],
        "authorOrcids": {
            a["author"].get("display_name"): eid(a["author"].get("orcid"))
            for a in authors
            if a["author"].get("orcid")
        },
        "authorships": [
            {
                "name": a["author"].get("display_name"),
                "position": a.get("author_position"),
                "corresponding": a.get("is_corresponding"),
                "institutions": [
                    i.get("display_name") for i in a.get("institutions", [])
                ],
            }
            for a in authors
        ],
        "pdfUrl": (x.get("best_oa_location") or {}).get("pdf_url"),
        "links": {"openAlex": x["id"], "original": loc.get("landing_page_url")},
    }


def cr_paper(x):
    names = [
        (" ".join([a.get("given", ""), a.get("family", "")])).strip()
        or a.get("name", "")
        for a in x.get("author") or []
    ]
    return {
        "title": next(iter(x.get("title") or []), ""),
        "doi": doi(x.get("DOI")),
        "authors": names,
        "source": "crossref",
        "authorOrcids": {
            n: eid(a.get("ORCID"))
            for n, a in zip(names, x.get("author") or [])
            if a.get("ORCID")
        },
        "venue": next(iter(x.get("container-title") or []), ""),
        "year": x.get("published", {}).get("date-parts", [[None]])[0][0],
        "updates": x.get("update-to", []),
        "type": x.get("type"),
        "links": {"original": x.get("URL")},
    }


def ax_papers(fetch, query):
    doc = fetch.request("arxiv", ARX, query, "xml")
    out = []
    for item in doc.findall("{*}entry") if doc is not None else []:
        link = item.findtext("{*}id") or ""
        aid = arxiv(link)
        if aid:
            out.append(
                {
                    "title": " ".join(item.findtext("{*}title").split()),
                    "year": int(item.findtext("{*}published")[:4]),
                    "authors": [a.text for a in item.findall("{*}author/{*}name")],
                    "source": "arxiv",
                    "arxivId": aid,
                    "doi": doi(item.findtext("{*}doi")),
                    "venue": "arXiv",
                    "pdfUrl": "https://arxiv.org/pdf/" + eid(link),
                    "links": {"arxiv": "https://arxiv.org/abs/" + eid(link)},
                }
            )
    return out


SS_FIELDS = "title,venue,year,authors,url,externalIds,openAccessPdf"


def paper_search(fetch, p):
    title = p.get("title") or ""
    d = p.get("doi") or doi(title)
    ax = p.get("arxivId") or arxiv(title)

    def lookup(src):
        if not fetch.enabled(src):
            return []
        if src == "crossref" and (d or not ax):
            obj = (
                fetch.request(
                    src,
                    CR + ("/" + quote(d, safe="/") if d else ""),
                    {} if d else {"query.title": title, "rows": 3},
                )
                or {}
            )
            msg = obj.get("message") or {}
            return [cr_paper(x) for x in ([msg] if d and msg else msg.get("items", []))]
        if src == "semantic_scholar":
            key = "DOI:" + d if d else "ARXIV:" + ax if ax else "search/match"
            obj = (
                fetch.request(
                    src,
                    SS + "paper/" + key,
                    {"fields": SS_FIELDS, **({} if d or ax else {"query": title})},
                )
                or {}
            )
            return [
                ss_paper(x)
                for x in ([obj] if obj.get("title") else obj.get("data", []))
            ]
        if src == "openalex" and (d or not ax):
            obj = (
                fetch.request(
                    src,
                    OA
                    + "works"
                    + ("/https://doi.org/" + quote(d, safe="/") if d else ""),
                    {} if d else {"search": title, "per_page": 3},
                )
                or {}
            )
            return [
                oa_paper(x)
                for x in ([obj] if obj.get("id") else obj.get("results", []))
            ]
        if src == "arxiv" and (ax or not d):
            return ax_papers(
                fetch,
                {"id_list": ax}
                if ax
                else {"search_query": 'ti:"' + title + '"', "max_results": 3},
            )
        if src == "dblp" and title and not ax and not p.get("dblpKey"):
            rows = db_hits(fetch, "publ", d or title)
            return [
                {
                    "source": src,
                    "dblpKey": h.get("key"),
                    "title": h.get("title"),
                    "doi": doi(h.get("doi")),
                    "authors": [
                        author_name(a["text"] if isinstance(a, dict) else a)
                        for a in as_list(h.get("authors", {}).get("author"))
                    ],
                    "venue": h.get("venue"),
                    "year": int(h.get("year") or 0),
                    "links": {"dblp": h.get("url")},
                }
                for h in rows
            ]
        if src == "openreview" and title and not doi(title) and not arxiv(title):
            obj = (
                fetch.request(src, OR + "notes/search", {"term": title, "limit": 5})
                or {}
            )
            records = []
            for note in obj.get("notes", []):
                c = {
                    k: v.get("value") if isinstance(v, dict) else v
                    for k, v in note["content"].items()
                }
                records.append(
                    {
                        "source": src,
                        "title": c.get("title"),
                        "venue": c.get("venue"),
                        "authors": c.get("authors") or [],
                        "decision": c.get("decision"),
                        "links": {
                            "openReview": "https://openreview.net/forum?id="
                            + note["id"]
                        },
                    }
                )
            return records
        if (
            src == "ieee"
            and d
            and d.startswith("10.1109/")
            and os.getenv("IEEE_API_KEY")
        ):
            obj = (
                fetch.request(
                    src,
                    "https://ieeexploreapi.ieee.org/api/v1/search/articles",
                    {"doi": d, "format": "json"},
                )
                or {}
            )
            return [
                {
                    "source": src,
                    "title": x["title"],
                    "doi": doi(x["doi"]),
                    "venue": x.get("publication_title"),
                    "year": x.get("publication_year"),
                    "authors": [
                        a["full_name"] for a in x.get("authors", {}).get("authors", [])
                    ],
                    "links": {"ieee": x.get("html_url")},
                }
                for x in obj.get("articles", [])
            ]
        return []

    rows = parallel(
        [
            "dblp",
            "semantic_scholar",
            "openalex",
            "crossref",
            "openreview",
            "arxiv",
            "ieee",
        ],
        lookup,
    )
    result = [
        r
        for arr in rows
        for r in arr
        if r.get("title")
        and (
            (d and r.get("doi") == d)
            or (ax and r.get("arxivId") == ax)
            or (title and norm(r["title"]) == norm(title))
        )
    ]
    if d and os.getenv("CONTACT_EMAIL"):
        oa = (
            fetch.request(
                "unpaywall", "https://api.unpaywall.org/v2/" + quote(d, safe="/")
            )
            or {}
        )
        url = (oa.get("best_oa_location") or {}).get("url_for_pdf")
        if url:
            for r in result:
                r["pdfUrl"] = r.get("pdfUrl") or url
    return result


def author_papers(fetch, c):
    def lookup(src):
        out = []
        if src == "dblp" and c.get("dblpPid"):
            return db_info(fetch, c["dblpPid"])[1]
        if src == "semantic_scholar" and c.get("semanticScholarId"):
            offset = 0
            while True:
                obj = (
                    fetch.request(
                        src,
                        SS + "author/" + str(c["semanticScholarId"]) + "/papers",
                        {"fields": SS_FIELDS, "limit": 1000, "offset": offset},
                    )
                    or {}
                )
                out.extend(ss_paper(x) for x in obj.get("data", []))
                if not obj.get("next"):
                    break
                offset = obj["next"]
        if src == "openalex" and c.get("openAlexId"):
            page = 1
            while True:
                obj = (
                    fetch.request(
                        src,
                        OA + "works",
                        {
                            "filter": "authorships.author.id:"
                            + c["openAlexId"]
                            + ",type:!dissertation",
                            "page": page,
                            "per_page": 100,
                        },
                    )
                    or {}
                )
                out.extend(oa_paper(x) for x in obj.get("results", []))
                if 100 * page >= obj.get("meta", {}).get("count", 0) or not obj.get(
                    "results"
                ):
                    break
                page += 1
        if src == "arxiv" and c.get("name"):
            start = 0
            while True:
                rows = ax_papers(
                    fetch,
                    {
                        "search_query": 'au:"' + c["name"] + '"',
                        "max_results": 100,
                        "start": start,
                    },
                )
                out.extend(rows)
                if len(rows) < 100:
                    break
                start += len(rows)
        if src == "openreview" and c.get("openReviewId"):
            obj = (
                fetch.request(
                    src, OR + "notes", {"content.authorids": c["openReviewId"]}
                )
                or {}
            )
            for note in obj.get("notes", []):
                d = {
                    k: v.get("value") if isinstance(v, dict) else v
                    for k, v in note["content"].items()
                }
                out.append(
                    {
                        "title": d.get("title"),
                        "authors": d.get("authors") or [],
                        "venue": d.get("venue"),
                        "source": src,
                        "decision": d.get("decision"),
                        "links": {
                            "openReview": "https://openreview.net/forum?id="
                            + note["id"]
                        },
                    }
                )
        if src == "serpapi" and os.getenv("SERPAPI_KEY") and c.get("name"):
            obj = (
                fetch.request(
                    src,
                    "https://serpapi.com/search.json",
                    {"engine": "google_scholar", "q": 'author:"' + c["name"] + '"'},
                )
                or {}
            )
            for x in obj.get("organic_results", []):
                out.append(
                    {
                        "source": src,
                        "title": x["title"],
                        "links": {"scholar": x.get("link")},
                        "authors": [
                            a["name"]
                            for a in x.get("publication_info", {}).get("authors", [])
                        ],
                    }
                )
        return out

    return [
        r
        for arr in parallel(
            ["dblp", "openalex", "semantic_scholar", "arxiv", "openreview", "serpapi"],
            lookup,
        )
        for r in arr
    ]
