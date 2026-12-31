"""Export the approved manifest and public posts. Run before packaging web/."""
import argparse
import json
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from radar.collect import REPO, catalogue

def generate(source, public, radar, publish=False):
    sys.path.insert(0, str(source/'pipeline'))
    from validate_skills import validate
    rows = validate(source/'skills')
    programs = json.loads((source/'pipeline/programs.json').read_text())
    if len(programs)!=68:
        raise ValueError('请核对计划原表')
    items = catalogue(radar)
    dest = public/'weapons'
    if not publish: dest.mkdir(parents=True,exist_ok=True)
    for row in rows:
        name = row['id']
        if publish:
            row["icon"]=f"https://raw.githubusercontent.com/{REPO}/main/skills/{name}/icon.svg"
            continue
        shutil.copyfile(source/'skills'/name/'icon.svg',dest/(name+'.svg'))
        row['icon'] = '/weapons/'+name+'.svg'
    rows.sort(key=lambda row: ['core','official','external','community'].index(row['category']))
    (public/'portal.json').write_text(json.dumps(dict(repo=REPO,recruitment=json.loads((ROOT/"data/recruitment.json").read_text()),skills=rows,radar=items,programs=programs),ensure_ascii=False,indent=2)+'\n')
    print(len(programs),'programs',len(rows),'skills',len(items),'radar posts')

if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('--source', type=Path,default=ROOT)
    p.add_argument('--public', type=Path,default=ROOT/'web/public')
    p.add_argument('--radar', type=Path,default=ROOT/'data/radar')
    p.add_argument('--publish',action='store_true')
    args=p.parse_args()
    generate(args.source,ROOT/"data" if args.publish else args.public,args.radar,args.publish)
