"""Validate declarative weapon submissions without loading contributors' code."""
import json
from pathlib import Path
import re
import sys
from xml.etree import ElementTree as ET

ROOT = Path(__file__).resolve().parents[1] / "skills"
OFFICIAL = {"core", "citations", "figures", "tables", "formula", "code"}
UNSAFE = re.compile(
    r"(?:curl|wget|osascript|sudo|eval|chmod|powershell|rm\s+-rf|printenv)\b|"
    r"\b(?:sh|bash|zsh|python\d*|node)\s+-|(?:\.ssh/|\.env\b|API_KEY|_TOKEN|"
    r"ignore (?:all |the )?previous|忽略.{0,6}(指令|规则)|<script|javascript:|data:|"
    r"\$\(|\|\s*(bash|sh)\b|\bexec\s*\()",re.I
)


def require(test, detail):
    if not test:
        raise ValueError(detail)


def check(folder):
    name=folder.name
    require(not folder.is_symlink() and re.fullmatch("[a-z][a-z0-9-]{1,47}", name), "无效武器路径")
    require({p.name for p in folder.iterdir()} == {"manifest.json","SKILL.md","icon.svg"}, "武器仅允许三份声明文件")
    for p in folder.iterdir():
        require(not p.is_symlink() and p.is_file() and p.stat().st_size < 32768, str(p))
    raw=(folder/"manifest.json").read_text(encoding="utf8")
    doc=(folder/"SKILL.md").read_text(encoding="utf8")
    data=json.loads(raw)
    required={"id","name","description","author","license","icon","category","version","tags"}
    require(required <= set(data) <= required | {"source"}, "清单字段不符")
    require(all(isinstance(data[k],str) and 0<len(data[k].strip())<=240 for k in required-{"tags"}), name)
    require(isinstance(data["tags"],list) and 1<=len(data["tags"])<=6 and
            all(isinstance(t,str) and 0<len(t)<=20 for t in data["tags"]), "无效标签")
    require(data["id"]==name and data["icon"]=="icon.svg" and
            re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9-]{0,38}",data["author"]), "无效标识")
    require(re.fullmatch(r"\d+\.\d+\.\d+", data["version"]), "版本格式错误")
    expected="core" if name=="core" else "official" if name in OFFICIAL else "external" if name=="geng" else "community"
    require(data["category"]==expected,"禁止冒充官方武器")
    if name in OFFICIAL:
        require(data["license"]=="MITNC-1.0", "自有模块许可不一致")
    if name=="geng":
        require(data["author"]=="wooly99" and data.get("source")=="https://github.com/wooly99/geng-academic-fraud-detector", name)
    elif "source" in data:
        require(re.fullmatch("https://github.com/"+data["author"]+"/[a-zA-Z0-9_][-a-zA-Z0-9_.]*", data["source"]), "只允许作者仓库")
    require(doc.startswith("---\nname: yatn-"+name+"\ndescription: ") and "\n---\n" in doc and
            not UNSAFE.search(doc+"\n"+json.dumps(data,ensure_ascii=False)), "检查元数据或危险指令 "+name)
    svg=(folder/"icon.svg").read_text(encoding="utf8")
    require("<!" not in svg and "<?" not in svg and "&" not in svg, "SVG 不允许实体或声明")
    tree=ET.fromstring(svg)
    ns="{http://www.w3.org/2000/svg}"
    require(tree.tag==ns+"svg" and tree.get("viewBox")=="0 0 24 24" and len(tree)>0, "图标格式错误")
    for el in tree.iter():
        require(el.tag in {ns+k for k in ("svg","path","rect","circle","line","g","polygon","polyline")}, "图标节点不允许")
        require(not (el.text or "").strip() and not (el.tail or "").strip(), "图标不能包含文本")
        for key,v in el.attrib.items():
            require(key in {"d","viewBox","fill","stroke","stroke-linejoin","stroke-linecap","stroke-width","points",
                            "x","y","x1","x2","y1","y2","cx","cy","r","rx","ry","width","height"} and
                    re.fullmatch(r"[a-zA-Z0-9 ,.#-]+", v), "图标属性不允许")
    return data


def validate(root):
    require(not root.is_symlink() and root.is_dir(), "缺少 skills")
    rows=[check(p) for p in sorted(root.iterdir()) if p.name!="README.md"]
    require(OFFICIAL <= {r["id"] for r in rows}, "缺少官方模块")
    return rows


if __name__=="__main__":
    print(len(validate(Path(sys.argv[1]) if len(sys.argv)>1 else ROOT)), "skills validated")
