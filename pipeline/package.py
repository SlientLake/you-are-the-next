"""Build deterministic standalone bundles with selected review guides and the shared scanner."""
import argparse
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo
from validate_skills import validate

root = Path(__file__).resolve().parents[1]


def package(dest, selected=None):
    rows = {r["id"]:r for r in validate(root / "skills")}
    names = set(selected) if selected is not None else {
        k for k,r in rows.items() if r["category"] in {"core", "official"}
    }
    names.add("core")
    if not names <= rows.keys():
        raise ValueError("未知武器 " + ", ".join(sorted(names - rows.keys())))
    if any(rows[k]["category"] == "external" for k in names):
        raise ValueError("外部工具请通过原作者链接单独安装")
    paths = {f"modules/{k}/{path.name}":path for k in names for path in (root/"skills"/k).iterdir()}
    paths["LICENSE"] = root / "LICENSE"
    paths["references/programs.json"] = root/"pipeline/programs.json"
    for pattern in ["SKILL.md","requirements.txt","scripts/*.py","references/*.md","references/venues.json","query-cases.json","agents/*.yaml"]:
        for p in (root/"skill").glob(pattern):
            paths[p.relative_to(root/"skill").as_posix()]=p
    links="\n".join("- ["+rows[k]["name"]+"](modules/"+k+"/SKILL.md)" for k in sorted(names))
    dest.parent.mkdir(parents=True, exist_ok=True)
    with ZipFile(dest,"w") as archive:
        for key,path in sorted(paths.items()):
            data=path.read_bytes()
            if key=="SKILL.md":
                data+=("\n## 本包选定的核查指南\n\n"+links+"\n").encode()
            archive.writestr(ZipInfo("you-are-the-next/"+key),data,compress_type=ZIP_DEFLATED)
    with ZipFile(dest) as archive:
        if archive.testzip() is not None:
            raise ValueError("安装包损坏")
        return len(archive.namelist())


if __name__ == "__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--skills", help="逗号分隔的武器 ID，底座始终保留")
    parser.add_argument("--output",type=Path,default=root/"private/you-are-the-next.zip")
    args=parser.parse_args()
    print(args.output,package(args.output,args.skills.split(",") if args.skills else None),args.output.stat().st_size)
