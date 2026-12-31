"""Shared, deterministic transformations for §3–5."""

import hashlib
import itertools
import json
import re
import unicodedata
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit

FIELDS = ("personName", "program", "time", "paper")
ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "references/programs.json"
if not SOURCE.exists():
    SOURCE = ROOT.parent / "pipeline/programs.json"


def now():
    return datetime.now().astimezone().isoformat(timespec="milliseconds")


def read(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def save(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(
        json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    tmp.replace(path)


def uid(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:20]


def norm(s):
    return re.sub(r"[\W_]+", "", unicodedata.normalize("NFKC", str(s or "")).casefold())


def uniq(seq):
    return list(dict.fromkeys(v for v in seq if v))


def as_list(obj):
    if obj is None:
        return []
    return obj if isinstance(obj, list) else [obj]


def query(data):
    result = dict(data)
    for key, value in {
        "time": data.get("year"),
        "personName": data.get("name"),
        "paper": next(iter(data.get("paperTitles") or []), None),
    }.items():
        if not result.get(key):
            result[key] = value
    for key in FIELDS:
        result[key] = str(result.get(key) or "").strip() or None
    if sum(bool(result[k]) for k in FIELDS) < 3:
        raise ValueError(
            "人名、计划、时间、paper 至少提供三项。还可补充 "
            + "、".join(k for k in FIELDS if not result[k])
        )
    return result


ALIASES = {
    1: ["腾讯青云计划", "Tencent Qingyun"],
    3: ["腾讯青云奖学金"],
    7: ["Top Seed", "字节跳动 Top Seed"],
    8: ["字节跳动筋斗云"],
    9: ["ByteDance Scholarship"],
    10: ["AliStar", "阿里巴巴阿里星"],
    13: ["AIR", "ARF"],
    14: ["CCF-AIR 青年基金"],
    16: ["青橙奖"],
    18: ["Ant Star"],
    20: ["蚂蚁InTech科技奖", "蚂蚁InTech奖学金"],
    22: ["华为天才少年"],
    27: ["Baidu Scholarship"],
    29: ["美团北斗计划"],
    32: ["京东TGT"],
    35: ["快手快Star"],
    38: ["小红书REDstar"],
    43: ["微软学者", "Microsoft Research Asia Fellowship"],
    45: ["谷歌博士奖学金"],
    46: ["SenseTime Scholarship"],
    51: ["B-UP"],
    55: ["O-Star"],
    59: ["Kimi穿越计划"],
}


def programs():
    result = []
    for row in read(SOURCE):
        i, company, name, kind = (row[k] for k in ("序号", "公司", "名称", "类型"))
        short = re.sub(r"（.*?）", "", name).strip()
        aliases = uniq([short, *re.split(r"\s*/\s*|、", short), *ALIASES.get(i, [])])
        raw = row["名单查找渠道 + 检索语句"]
        visibility = row["是否公开名单"].replace("*", "")
        category = next(
            (
                t
                for t in ["科研基金", "奖学金", "奖项", "招聘", "竞赛", "实习"]
                if t in kind
            ),
            kind,
        )
        lead = i in {17, 31, 53, 54, 64, 65, 68}
        priority = (
            4
            if lead
            else 1
            if "公开" in visibility or "公布获奖" in visibility
            else 3
            if "招聘" in kind
            else 2
        )
        result.append(
            {
                "id": f"p{i:03d}",
                "company": company,
                "name": name,
                "aliases": aliases,
                "type": kind,
                "category": category,
                "target": row["对象"],
                "startYear": row["首次年份"],
                "scaleOrAmount": row["规模/金额"],
                "fields": row["方向"],
                "rosterVisibility": visibility,
                "priority": priority,
                "researchOnly": lead,
                "channel": raw,
                "searchQueries": uniq(
                    re.findall(r"\x60([^\x60]+)\x60", raw)
                    + (
                        []
                        if lead
                        else [
                            f'site:edu.cn "{short}" {company} 入选',
                            f'"{short}" {company} 获奖名单',
                        ]
                    )
                ),
                "links": re.findall(r"\]\((https?://[^)]+)\)", row["链接"]),
            }
        )
    return sorted(result, key=lambda p: (p["priority"], p["id"]))


def find_program(name):
    if not name:
        return {}
    return next(
        (
            p
            for p in programs()
            if norm(name) in {norm(s) for s in [p["id"], p["name"], *p["aliases"]]}
        ),
        {},
    )


def roster(rows):
    grouped = {}
    for obj in rows:
        p = find_program(obj.get("programId") or obj.get("program"))
        row = dict(obj)
        row["personName"] = obj.get("personName") or obj.get("name")
        row["program"] = obj.get("program") or p.get("name")
        row["programId"] = obj.get("programId") or p.get("id")
        row["time"] = str(obj.get("time") or obj.get("year") or "")
        identity = (
            row["personName"],
            row.get("school"),
            row["programId"] or row["program"],
            row["time"],
            row.get("orcid"),
            row.get("department"),
            row.get("advisor"),
        )
        merged = grouped.setdefault(identity, dict(row, sources=[]))
        for source in as_list(obj.get("sources")) + as_list(obj.get("sourceUrls")):
            item = (
                {"url": source, "kind": "unknown"}
                if isinstance(source, str)
                else source
            )
            if (
                item
                and item.get("url")
                and item["url"] not in [s["url"] for s in merged["sources"]]
            ):
                merged["sources"].append(item)
    for entry in grouped.values():
        evidence = {}
        for src in entry["sources"]:
            origin = (
                src.get("origin")
                or src.get("originalUrl")
                or urlsplit(src["url"]).hostname
                or src["url"]
            )
            evidence.setdefault(origin, set()).add(src.get("kind"))
        official = any("official" in kinds for kinds in evidence.values())
        authorities = {k for k, v in evidence.items() if {"official", "authority"} & v}
        personal = {k for k, v in evidence.items() if "self" in v}
        level = (
            "A"
            if official or len(authorities) >= 2
            else "B"
            if authorities and personal - authorities
            else "C"
            if evidence and all(v == {"community"} for v in evidence.values())
            else None
        )
        entry.update(
            sourceUrls=[s["url"] for s in entry["sources"]],
            sourceConfidence=level,
            independentSources=len(evidence),
            sourceEvidence={k: sorted(filter(None, v)) for k, v in evidence.items()},
        )
    return sorted(
        grouped.values(), key=lambda x: (x.get("programId") or "", x.get("time") or "")
    )


def variants(name):
    if not name:
        return []
    if re.search(r"[\u3400-\u9fff]", name):
        from pypinyin import Style, pinyin

        split = (
            2
            if name[:2]
            in {"欧阳", "司马", "诸葛", "上官", "夏侯", "慕容", "司徒", "皇甫", "东方"}
            else 1
        )
        choices = pinyin(name, style=Style.NORMAL, heteronym=True)
        if name[0] in {"单", "曾", "区", "仇", "解", "查", "乐"}:
            choices[0].insert(
                0,
                {
                    "单": "shan",
                    "曾": "zeng",
                    "区": "ou",
                    "仇": "qiu",
                    "解": "xie",
                    "查": "zha",
                    "乐": "yue",
                }[name[0]],
            )
        forms = []
        for parts in itertools.islice(itertools.product(*choices), 24):
            family = "".join(parts[:split]).capitalize()
            given = "".join(parts[split:]).capitalize()
            if not given:
                continue
            hyphen = "-".join(t.capitalize() for t in parts[split:])
            forms.extend(
                [
                    f"{given} {family}",
                    f"{family} {given}",
                    f"{hyphen} {family}",
                    f"{family} {hyphen}",
                    f"{given[0]}. {family}",
                    f"{given} {family[0]}.",
                ]
            )
        return uniq(forms + [name])
    parts = name.split()
    return uniq(
        [
            name,
            " ".join(parts[::-1]),
            f"{parts[0][0]}. {parts[-1]}" if len(parts) > 1 else None,
        ]
    )


SCHOOLS = [
    ["清华大学", "清华", "Tsinghua University", "Tsinghua Univ.", "THU"],
    ["北京大学", "北大", "Peking University", "PKU"],
    ["浙江大学", "浙大", "Zhejiang University", "ZJU"],
    ["上海交通大学", "上海交大", "Shanghai Jiao Tong University", "SJTU"],
    [
        "中国科学技术大学",
        "中国科大",
        "University of Science and Technology of China",
        "USTC",
    ],
    ["复旦大学", "复旦", "Fudan University"],
    ["南京大学", "南大", "Nanjing University", "NJU"],
    ["香港大学", "The University of Hong Kong", "University of Hong Kong", "HKU"],
    ["香港中文大学", "香港中大", "Chinese University of Hong Kong", "CUHK"],
    ["香港科技大学", "Hong Kong University of Science and Technology", "HKUST"],
    ["北京航空航天大学", "北航", "Beihang University", "BUAA"],
    ["中国科学院", "Chinese Academy of Sciences", "CAS"],
    ["南洋理工大学", "Nanyang Technological University", "NTU"],
]


def school_names(q):
    school = q.get("school") or ""
    return uniq(
        [
            school,
            *as_list(q.get("schoolAliases")),
            *next((r for r in SCHOOLS if norm(school) in map(norm, r)), []),
        ]
    )


def school_match(q, affiliations):
    names = school_names(q)
    return any(
        norm(a) == norm(b) or len(norm(a)) > 4 and norm(a) in norm(b)
        for a in names
        for b in affiliations
    )


def window(q):
    year = re.search(r"\d{4}", str(q.get("time")))
    if not year:
        return None
    return (int(q.get("startYear") or int(year[0]) - 4), int(year[0]) + 1)
