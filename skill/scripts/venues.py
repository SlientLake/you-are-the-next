"""Classify exact venue matches from the CCF list and ICORE portal."""

import html
import re

from core import norm

CCF = "https://www.ccf.org.cn/Academic_Evaluation/"
ICORE = "https://portal.core.edu.au/conf-ranks/"
CATEGORIES = [
    "AI",
    "ARCH_DCP_SS",
    "CGAndMT",
    "CN",
    "Cross_Compre_Emerging",
    "DM_CS",
    "HCIAndPC",
    "NIS",
    "TCS",
    "TCSE_SS_PDL",
]


def plain(text):
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", text)).split())


def ccf_table(source):
    sections = re.split(r"<h3\b[^>]*>\s*([ABC])类\s*</h3>", source)
    for grade, section in zip(sections[1::2], sections[2::2]):
        for row in re.findall(r"<li\b[^>]*>(.*?)</li>", section, flags=re.DOTALL):
            cells = re.findall(r"<div\b[^>]*>(.*?)</div>", row, flags=re.DOTALL)
            if len(cells) < 3 or not plain(cells[0]).isdigit():
                continue
            name, full = plain(cells[1]), plain(cells[2])
            key = re.search(r"/db/(conf|journals)/([^/?#]+)", row)
            yield name, full, key[1] + "/" + key[2] if key else "", grade


def icore_table(source):
    for row in re.findall(r"<tr\b[^>]*>.*?</tr>", source, flags=re.DOTALL):
        cells = [
            plain(cell)
            for cell in re.findall(r"<td\b[^>]*>(.*?)</td>", row, flags=re.DOTALL)
        ]
        if len(cells) >= 4 and cells[2] == "ICORE2026":
            link = re.search(r"/conf-ranks/(\d+)/", row)
            yield cells[1], cells[0], cells[3], ICORE + link[1] + "/" if link else ICORE


def classify(fetch, p):
    if p.get("venueType") not in ("main", "journal") or not p.get("venue"):
        return []
    key = "/".join(str(p.get("dblpKey") or "").split("/")[:2])
    name = str(p["venue"])
    out = []
    if fetch.enabled("ccf"):
        if not hasattr(fetch, "ccf_rows"):
            fetch.ccf_rows = []
            for section in CATEGORIES:
                url = CCF + section + "/"
                page = fetch.request("ccf", url, fmt="text") or ""
                fetch.ccf_rows.extend(
                    (n, title, k, g, url) for n, title, k, g in ccf_table(page)
                )
        for short, title, k, grade, url in fetch.ccf_rows:
            if (k and key and k == key) or norm(name) in {norm(title), norm(short)}:
                if key and k and k != key:
                    continue
                out.append(
                    {
                        "catalogue": "CCF",
                        "grade": grade,
                        "sourceUrl": url,
                        "title": title,
                    }
                )
                name = short or name
                break
    if fetch.enabled("icore") and p.get("venueType") == "main":
        query = {
            "search": name,
            "by": "acronym" if len(name) < 20 else "title",
            "source": "ICORE2026",
            "sort": "atitle",
            "page": 1,
        }
        page = fetch.request("icore", ICORE, query, fmt="text") or ""
        for short, title, grade, url in icore_table(page):
            if norm(name) in (norm(short), norm(title)):
                out.append(
                    {
                        "catalogue": "ICORE2026",
                        "grade": grade,
                        "sourceUrl": url,
                        "title": title,
                    }
                )
                break
    return out
