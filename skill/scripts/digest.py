"""Bound each section independently so long tables never displace review gaps."""

import json
import re


def clip(text, size):
    raw = text.encode("utf8")
    if len(raw) <= size:
        return text
    return raw[: size - 5].decode("utf8", "ignore") + " …"


def write_digest(folder, paper, parsed, rules):
    pages = parsed.get("pages", [])
    text = "\n".join(p["text"] for p in pages[:2])
    abstract = re.split(r"(?i)\babstract\b|摘要", text, maxsplit=1)[-1]
    abstract = re.split(r"(?i)\bintroduction\b|关键词|引言", abstract, maxsplit=1)[0]
    formulas, tables = [], []
    for page in pages:
        number = page["page"]
        formulas.extend(
            f"p{number} {line}"
            for line in page["text"].splitlines()
            if re.search("[=∑∏∈∫≤≥≈]", line)
        )
        for table in page.get("tables", []):
            tables.append(f"p{number}\n" + table)
    checks = rules["references"]
    missing = [
        f"{n}. {r['reference'][:220]}"
        for n, r in enumerate(checks, 1)
        if not r["sources"]
    ]
    code = [
        f"{c['repo']} {c['status']} {c.get('commit', '')}"
        + "\n"
        + "\n".join(f"{k} → {v}" for k, v in c.get("files", {}).items())
        for c in rules["code"]
    ]
    sections = [
        ("题名", paper["title"], 500),
        ("摘要", " ".join((paper.get("abstract") or abstract).split()), 2000),
        ("表格", "\n\n".join(tables), 3900),
        ("公式片段", "\n".join(formulas), 1600),
        (
            "规则线索",
            "\n".join(json.dumps(x, ensure_ascii=False) for x in rules["findings"]),
            1500,
        ),
        (
            f"未命中引用 {len(missing)} / 已检查 {len(checks)} / 共 {rules['referencesTotal']}，未双源 {rules['partialRefs']}",
            "\n".join(missing),
            2350,
        ),
        ("代码入口", "\n".join(code), 1200),
        (
            "结论片段",
            " ".join(
                re.split(r"(?i)\bconclusions?\b", "\n".join(p["text"] for p in pages))[
                    -1
                ].split()
            )
            if any("conclusion" in p["text"].lower() for p in pages)
            else "",
            950,
        ),
    ]
    content = "\n\n".join(
        "## " + key + "\n" + clip(value or "未提取", limit)
        for key, value, limit in sections
    )
    (folder / "digest.md").write_bytes(clip(content, 15000).encode("utf8"))


def tables_on_page(page, text):
    if not re.search(r"(?im)^\s*(?:table|表)\s*[\dIVX]+", text):
        return []
    try:
        try:
            finder = page.find_tables(use_layout=False)
        except TypeError:
            finder = page.find_tables()
        found = [
            t.to_markdown()
            for t in finder.tables
            if t.row_count > 1 and t.col_count > 1
        ]
        if found:
            return found
    except (RuntimeError, ValueError, IndexError, TypeError, AttributeError):
        pass
    # Booktabs lines often have no vertical cell separators. Keep the exact
    # reading order and coordinates in a two-column excerpt, never infer cells.
    rows = []
    for block in page.get_text("blocks"):
        if block[6] == 0 and len(re.findall(r"\b\d+\.\d+\b", block[4])) >= 2:
            excerpt = " ".join(block[4].split()).replace("|", "\\|")
            rows.append(f"|{round(block[1])}|{excerpt}|")
    return (
        ["|y|数值原文片段（列关系待核）|\n|---|---|\n" + "\n".join(rows)]
        if rows
        else []
    )
