"""Classify exact venue matches from the CCF list and ICORE portal."""

import html
import re
from functools import lru_cache

from core import ROOT, norm, read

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


@lru_cache(maxsize=1)
def indexes():
    by_key, by_name, icore = {}, {}, {}
    data = read(ROOT / "references/venues.json")
    for short, title, key, grade, url in data["CCF"]:
        row = (short, title, grade, url, key)
        if key:
            by_key.setdefault(key, row)
        for name in (short, title):
            if norm(name):
                by_name.setdefault(norm(name), row)
    for short, title, grade, url in data["ICORE2026"]:
        for name in (short, title):
            if norm(name):
                icore.setdefault(norm(name), (title, grade, url))
    return by_key, by_name, icore


def classify(fetch, p):
    if p.get("venueType") not in ("main", "journal") or not p.get("venue"):
        return []
    by_key, by_name, icore = indexes()
    key = "/".join(str(p.get("dblpKey") or "").split("/")[:2])
    name = norm(p["venue"])
    out = []
    row = by_key.get(key) or by_name.get(name)
    if row and (not key or not row[-1] or key == row[-1]) and fetch.enabled("ccf"):
        short, title, grade, url, _ = row
        out.append(dict(catalogue="CCF", grade=grade, sourceUrl=url, title=title))
        name = norm(short) or name
    if fetch.enabled("icore") and p["venueType"] == "main" and name in icore:
        title, grade, url = icore[name]
        out.append(dict(catalogue="ICORE2026", grade=grade, sourceUrl=url, title=title))
    return out
