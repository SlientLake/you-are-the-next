"""Author resolution, attribution and version grouping per PRD §5.4–5.7."""

import re

from core import (
    as_list,
    find_program,
    norm,
    school_match,
    school_names,
    uniq,
    variants,
    window,
)
from sources import (
    OA,
    arxiv,
    author_name,
    author_papers,
    db_info,
    doi,
    paper_search,
    people,
)

IDS = (
    "orcid",
    "dblpPid",
    "semanticScholarId",
    "openAlexId",
    "openReviewId",
    "googleScholarId",
    "homepage",
)
NONPAPER = re.compile(
    r"^(?:supplementary (?:material|data)|erratum|correction[: ]|corrigendum|acknowledg[e]?ment to reviewers|reviewer acknowledg|book review)|学位论文|毕业论文",
    re.IGNORECASE,
)


def merge_people(rows):
    groups = []
    for row in rows:
        group = dict(
            row, sources=uniq(as_list(row.get("sources")) + [row.get("source")])
        )
        for other in groups[:]:
            if not any(group.get(k) and group[k] == other.get(k) for k in IDS):
                continue
            if any(
                other.get(k) and group.get(k) and group[k] != other[k]
                for k in ("orcid", "dblpPid")
            ):
                continue
            groups.remove(other)
            for key in ("affiliations", "sources", "links"):
                group[key] = uniq(as_list(group.get(key)) + as_list(other.get(key)))
            for k, v in other.items():
                if not group.get(k):
                    group[k] = v
        groups.append(group)
    return groups


def hit(p, needle):
    if not needle:
        return False
    return bool(
        (doi(needle) and doi(needle) == p.get("doi"))
        or (arxiv(needle) and arxiv(needle) == p.get("arxivId"))
        or norm(needle) == norm(p.get("title"))
    )


def score(q, c):
    evidence = {}
    if any(q.get(k) and q[k] == c.get(k) for k in IDS):
        evidence["identityMatch"] = 30
    if c.get("homepageOverlap", 0) >= 0.5:
        evidence["homepageOverlap"] = 25
    win = window(q)
    records = c.get("affiliationYears") or []
    date_match = any(
        win
        and win[0] <= y <= win[1]
        and school_match(q, [r.get("institution", {}).get("display_name")])
        for r in records
        for y in (r.get("years") or [])
    )
    if date_match or c.get("datedAffiliationMatch"):
        evidence["affiliationAndYear"] = 20
    if c.get("coauthorMatch"):
        evidence["coauthors"] = 15
    if c.get("fieldMatch"):
        evidence["field"] = 5
    if date_match or c.get("timeMatch"):
        evidence["time"] = 5
    if c.get("timeConflict"):
        evidence["conflict"] = -20
    conflict = any(
        c.get(k) and q.get(k) and q[k] != c[k] for k in ("orcid", "dblpPid")
    ) or (
        c.get("chineseName")
        and re.search(r"[\u3400-\u9fff]", q.get("personName") or "")
        and norm(c["chineseName"]) != norm(q["personName"])
    )
    return dict(
        c,
        confidence=max(0, min(100, sum(evidence.values()))),
        signals=evidence,
        schoolMatch=school_match(q, c.get("affiliations") or []),
        identityConflict=bool(conflict),
    )


def complete_query(q, roster, seed):
    authors = {norm(n) for p in seed for n in p.get("authors", [])}
    for f in ("personName", "time", "program"):
        if q.get(f):
            continue

        def matches(x):
            if q.get("time") and str(x.get("time")) != str(q["time"]):
                return False
            different_program = q.get("program") and norm(q["program"]) != norm(
                x.get("program")
            )
            if different_program and (
                not x.get("programId")
                or x.get("programId") != find_program(q["program"]).get("id")
            ):
                return False
            if q.get("personName"):
                return norm(q["personName"]) == norm(x.get("personName"))
            return any(norm(n) in authors for n in variants(x.get("personName")))

        matches_found = [row for row in roster if matches(row)]
        values = uniq(x.get(f) for x in matches_found)
        if len(values) == 1:
            q[f] = values[0]
            if len(matches_found) == 1:
                for k, v in matches_found[0].items():
                    if not q.get(k):
                        q[k] = v
        elif f == "personName":
            q["authorChoices"] = uniq(n for p in seed for n in p.get("authors", []))
    return q


def identify(fetch, q, seed):
    if not q.get("personName"):
        return {}, []
    if q.get("school") and not q.get("ror") and fetch.enabled("openalex"):
        aliases = school_names(q)
        full = next((alias for alias in aliases if "University" in alias), q["school"])
        result = (
            fetch.request(
                "openalex", OA + "institutions", {"search": full, "per_page": 5}
            )
            or {}
        )
        for org in result.get("results", []):
            names = uniq(
                [
                    org.get("display_name"),
                    *as_list(org.get("display_name_alternatives")),
                    *as_list(org.get("display_name_acronyms")),
                ]
            )
            if any(norm(v) == norm(full) for v in names):
                q["ror"] = org.get("ror")
                q["schoolAliases"] = uniq(aliases + names)
                break
    raw = as_list(q.get("candidates")) or people(fetch, q)
    if q.get("dblpPid") and not any(c.get("dblpPid") == q["dblpPid"] for c in raw):
        raw.append(
            {"source": "input", "dblpPid": q["dblpPid"], "name": q["personName"]}
        )
    db = [
        c
        for c in raw
        if c.get("dblpPid")
        and (not q.get("dblpPid") or c["dblpPid"] == q.get("dblpPid"))
    ]
    for c in db:
        if (
            len(db) == 1
            or school_match(q, c.get("affiliations", []))
            or c.get("chineseName") == q["personName"]
            or (len(db) <= 20 and seed)
        ):
            profile, works = db_info(fetch, c["dblpPid"])
            c.update(profile)
            c["paperMatch"] = any(hit(p, q.get("paper")) for p in works)
            home = {norm(t) for t in q.get("homepageTitles") or []}
            if home:
                c["homepageOverlap"] = len(
                    home & {norm(w["title"]) for w in works}
                ) / len(home)
            c["coauthorMatch"] = bool(
                q.get("advisor") and any(q["advisor"] in p["authors"] for p in works)
            )
    candidates = [score(q, c) for c in merge_people(raw)]
    candidates.sort(
        key=lambda c: (
            not c["identityConflict"],
            c["confidence"],
            bool(c.get("paperMatch")),
            c["schoolMatch"],
        ),
        reverse=True,
    )
    allowed = [c for c in candidates if not c["identityConflict"]]
    strong = [c for c in allowed if "identityMatch" in c["signals"]]
    if len(strong) == 1:
        return strong[0], candidates
    anchored = [
        c
        for c in allowed
        if c.get("paperMatch")
        or c["schoolMatch"]
        and (
            c.get("chineseName") == q["personName"]
            or len(c["sources"]) > 1
            or c["confidence"] >= 20
        )
    ]
    if len(anchored) == 1:
        return anchored[0], candidates
    aligned = [
        c
        for c in allowed
        if len(c["sources"]) > 1
        and c.get("orcid")
        and (not q.get("school") or c["schoolMatch"])
        and c.get("dblpPid")
    ]
    if len(aligned) == 1 and not anchored and len(db) == 1:
        return aligned[0], candidates
    if q.get("orcid") and not strong and not candidates:
        return score(
            q, {"name": q["personName"], "orcid": q["orcid"], "sources": ["input"]}
        ), candidates
    return {}, candidates


def venue(p):
    name = str(p.get("venue") or "")
    key = p.get("dblpKey") or ""
    if "workshop" in name.lower() or re.search(
        r"\b(CVPRW|ICCVW|ECCVW|AC[LM]W)\b", name
    ):
        return "workshop"
    if "findings" in name.lower():
        return "findings"
    if re.search(r"arxiv|^corr$", name, re.IGNORECASE) or key.startswith(
        "journals/corr/"
    ):
        return "arxiv"
    if key.startswith("journals/") or p.get("type") in ("journal-article", "journal"):
        return "journal"
    if key.startswith("conf/") or p.get("type") == "proceedings-article":
        return "main"
    return p.get("venueType") or (
        "arxiv" if p.get("arxivId") and not p.get("doi") else "other"
    )


def keys(p):
    out = [(k, p[k]) for k in ("doi", "arxivId", "dblpKey", "workId") if p.get(k)]
    name = norm(p.get("title"))
    first = norm(author_name((p.get("authors") or [""])[0]))
    if name and first:
        out.append(("title", name, first, str(p.get("year") or "")))
    return out


def merge_works(rows):
    groups = []
    index = {}
    for p in rows:
        if (
            not p.get("title")
            or NONPAPER.search(p["title"])
            or str(p.get("type")).lower()
            in (
                "dissertation",
                "thesis",
                "phdthesis",
                "mastersthesis",
                "openthesis",
                "erratum",
                "supplementary-material",
            )
        ):
            continue
        tokens = keys(p)
        if p.get("authors"):
            tokens.append(("version", norm(p["title"]), norm(p["authors"][0])))
        matches = {index[k] for k in tokens if k in index}
        target = min(matches, default=len(groups))
        if target == len(groups):
            groups.append([])
        for source in matches - {target}:
            groups[target].extend(groups[source])
            groups[source] = []
            for k in list(index):
                if index[k] == source:
                    index[k] = target
        groups[target].append(p)
        for k in tokens:
            index[k] = target
    merged = []
    for group in groups:
        if not group:
            continue
        group.sort(
            key=lambda p: (
                venue(p) in ("main", "journal", "findings", "workshop"),
                bool(p.get("dblpKey")),
                bool(p.get("doi")),
                bool(p.get("authors")),
            ),
            reverse=True,
        )
        result = dict(group[0])
        versions = []
        links = {}
        for p in group:
            for k, v in p.items():
                if v and not result.get(k):
                    result[k] = v
            for k, v in (p.get("links") or {}).items():
                if v:
                    links.setdefault(k, v)
            record = {
                k: p.get(k)
                for k in (
                    "title",
                    "source",
                    "doi",
                    "arxivId",
                    "dblpKey",
                    "venue",
                    "year",
                    "links",
                    "pdfUrl",
                    "decision",
                    "updates",
                    "retracted",
                )
                if p.get(k) is not None
            }
            if record not in versions:
                versions.append(record)
        if result.get("arxivId"):
            links.setdefault("arxiv", "https://arxiv.org/abs/" + result["arxivId"])
        if result.get("doi"):
            links.setdefault("original", "https://doi.org/" + result["doi"])
        sources = uniq(
            p.get("source") for p in group if p.get("source") not in ("input", "manual")
        )
        result.update(
            versions=versions,
            links=links,
            sources=sources,
            venueType=venue(group[0]),
            bibliographicVerified=len(sources) >= 2,
            retracted=any(p.get("retracted") for p in group)
            if any(p.get("retracted") is not None for p in group)
            else None,
            updates=[item for p in group for item in p.get("updates", [])],
        )
        result["authorIdsBySource"] = [
            p["authorOrcids"] for p in group if p.get("authorOrcids")
        ]
        merged.append(result)
    return merged


def assign(q, c, rows):
    names = {
        norm(n)
        for n in uniq(
            [
                *variants(q.get("personName")),
                c.get("name"),
                *as_list(q.get("nameVariants")),
            ]
        )
        if "." not in n
    }
    # A mismerged profile may contain an internally consistent second lab.
    # Build the collaboration network from independently linked works only.
    home = uniq(as_list(q.get("homepageTitles")) + as_list(q.get("homepagePaperIds")))
    anchors = uniq([q.get("paper"), *as_list(q.get("paperTitles"))])
    expected = c.get("orcid") or q.get("orcid")
    coauthors = {norm(n) for n in [q.get("advisor"), *as_list(q.get("coauthors"))] if n}
    for p in rows:
        identifiers = uniq(
            [
                p.get("authorOrcid"),
                *[
                    v
                    for d in p.get("authorIdsBySource", [])
                    for k, v in d.items()
                    if norm(k) in names
                ],
            ]
        )
        if expected and any(v != expected for v in identifiers):
            continue
        affiliated = any(
            norm(a.get("name")) in names and school_match(q, a["institutions"])
            for a in p.get("authorships", [])
        )
        linked = (
            any(hit(p, key) for key in home + anchors)
            or (expected and expected in identifiers)
            or (affiliated and bool(c))
        )
        if linked and any(norm(n) in names for n in p.get("authors", [])):
            coauthors.update(norm(a) for a in p["authors"] if norm(a) not in names)
    accepted, uncertain = [], []
    for p in rows:
        ordered = p.get("authors") or []
        matches = [i for i, n in enumerate(ordered) if norm(author_name(n)) in names]
        orcids = uniq(
            [
                p.get("authorOrcid"),
                *[
                    v
                    for d in p.get("authorIdsBySource", [])
                    for k, v in d.items()
                    if norm(k) in names
                ],
            ]
        )
        known = bool(expected and expected in orcids)
        conflict = bool(expected and any(v != expected for v in orcids))
        network = uniq(
            a for a in ordered if norm(a) not in names and norm(a) in coauthors
        )
        signed = any(
            norm(a.get("name")) in names and school_match(q, a["institutions"])
            for a in p.get("authorships", [])
        )
        own = bool(c.get("dblpPid") and c["dblpPid"] == p.get("ownerPid"))
        topic = any(norm(t) in norm(p["title"]) for t in as_list(q.get("topics")))
        anchor = any(hit(p, title) for title in anchors)
        listed = any(hit(p, title) for title in home)
        p["attributionEvidence"] = {
            "authorPositions": [i + 1 for i in matches],
            "orcids": orcids,
            "coauthors": network,
            "affiliationMatch": signed,
            "topicMatch": topic,
            "profileMatch": own,
            "anchor": anchor,
            "homepageMatch": listed,
        }
        if conflict:
            status = "conflict"
        elif matches and (
            known
            or (signed and bool(c))
            or (listed and bool(p.get("sources")))
            or (own and (anchor or (network and topic) or len(network) > 1))
            or (anchor and p.get("bibliographicVerified") and c and c.get("paperMatch"))
            or (
                network
                and topic
                and (p.get("bibliographicVerified") or len(network) > 1)
            )
        ):
            status = "confirmed"
        else:
            status = "unresolved"
        p["attributionStatus"] = status
        if status != "confirmed":
            p["reason"] = ("署名 ORCID 与已核实标识冲突" if conflict else
                           "未匹配到作者署名" if not matches else
                           "单位、公开主页或合作者等独立归属依据不足")
        (accepted if status == "confirmed" else uncertain).append(p)
    return accepted, uncertain


def discover(fetch, q, roster=(), limit=None):
    anchors = uniq([q.get("paper"), *as_list(q.get("paperTitles"))])
    seed = [dict(p, source=p.get("source") or "input") for p in q.get("papers") or []]
    for title in anchors:
        seed.extend(paper_search(fetch, {"title": title}))
    complete_query(q, roster, seed)
    c, candidates = identify(fetch, q, seed)
    rows = seed + (author_papers(fetch, c) if c else [])
    for version_group in q.get("versionGroups") or []:
        for paper in rows:
            if any(hit(paper, identifier) for identifier in version_group["versions"]):
                paper["workId"] = version_group["id"]
    works = merge_works(rows)
    works.sort(
        key=lambda p: (any(hit(p, a) for a in anchors), p.get("year") or 0),
        reverse=True,
    )
    accepted, uncertain = assign(q, c, works)
    if limit is not None:
        accepted = accepted[:limit]
    return c, candidates, accepted, uncertain
