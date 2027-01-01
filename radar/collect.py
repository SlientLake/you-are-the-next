"""Publish only reviewed, structured summaries from a Codex browser session."""
import argparse
import datetime as dt
import fcntl
import hashlib
import json
import re
import subprocess
import sys
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
REPO = 'SlientLake/you-are-the-next'
TAGS = {'人物履历', '圈内热议', '学术争议', '人才计划', '论文复核', '公开回应'}
FIELDS = {'platform': 10, 'title': 54, 'author': 70, 'publishedAt': 35, 'summary': 240, 'url': 350}
OPTIONAL = {'school': 80, 'program': 80, 'year': 4, 'personName': 60,
            'paperTitle': 320, 'paperId': 70, 'personId': 70, 'shareCode': 300}
PRIVATE = re.compile(r'\b[\w.+-]+@[\w.-]+\.[a-zA-Z]+|(?<!\d)1[3-9]\d{9}(?!\d)|/Users/|xsec_token|gh[pousr]_|github_pat_|[\x00-\x08\x0b-\x1f]', re.I)
def require(ok, msg):
    if not ok:
        raise ValueError(msg)

def validate(row):
    require(isinstance(row, dict) and not set(row) - (FIELDS.keys() | OPTIONAL.keys() | {'points','tags','id'}), '不支持的字段')
    for key, size in {**FIELDS, **OPTIONAL}.items():
        if key in OPTIONAL and key not in row:
            continue
        value = row.get(key)
        require(isinstance(value,str) and 0 < len(value.strip()) <= size, '核对字段 '+key)
    for field, limit in [('tags', 3), ('points', 4)]:
        a = row.get(field)
        require(isinstance(a,list) and 1 <= len(a) <= limit and all(isinstance(t,str) and 0<len(t.strip())<=120 for t in a), field)
    require(set(row['tags']) <= TAGS, '请使用中立标签')
    body = ' '.join([row['title'], row['summary'], *row['points']])
    require(not re.search('实锤|造假者|造假石锤|骗子|人肉|罪证|坐实造假|确认造假', body), '请中立转述')
    require(not PRIVATE.search(json.dumps({k:v for k,v in row.items() if k!='url'},ensure_ascii=False)), '移除私人信息')
    stamp = dt.datetime.fromisoformat(row['publishedAt'].replace('Z','+00:00'))
    require(len(row['publishedAt'])==10 or stamp.tzinfo, '时间缺少时区')
    require(stamp.date() <= dt.date.today()+dt.timedelta(days=1),'未来日期')
    url = urlsplit(row['url'])
    require(url.scheme=='https' and not url.query and not url.fragment, '仅允许无跟踪参数的原帖')
    if row['platform']=='X':
        match = re.fullmatch(r'/[a-zA-Z0-9_]{1,15}/status/(\d{6,22})', url.path)
        require(url.netloc=='x.com' and match and 'shareCode' not in row, '请使用 X 原帖链接')
        prefix = 'x'
    else:
        match = re.fullmatch(r'/explore/([0-9a-f]{24})', url.path)
        require(row['platform']=='小红书' and url.netloc=='www.xiaohongshu.com' and match, '请使用小红书笔记原链')
        if 'shareCode' in row:
            code = row['shareCode']
            require(re.search(r'https?://xhslink\.com/[a-zA-Z0-9/_-]+',code) and
                    not re.search(r'https?://(?!xhslink\.com/)',code),'分享口令必须取自原帖')
        prefix = 'xhs'
    if 'year' in row:
        require(re.fullmatch(r'20\d\d',row['year']),'计划年份')
    for key in ['paperId','personId']:
        if key in row:
            require(re.fullmatch(key[:-2]+'_[0-9a-f]{24}',row[key]),key)
    ident = prefix+'-'+match[1]
    require(row.get('id',ident)==ident,'帖子 id 不符')
    return {**row,'id':ident}

def filename(item):
    return item['publishedAt'][:10]+'-'+item['id']+'.json'

def catalogue(folder):
    items = {}
    for path in sorted(folder.glob('*.json')):
        require(not path.is_symlink() and path.stat().st_size<=16384, '雷达文件异常')
        item = validate(json.loads(path.read_text()))
        require(path.name==filename(item) and item['id'] not in items, '雷达命名或重复')
        items[item['id']] = item
    return sorted(items.values(), key=lambda i:i['publishedAt'],reverse=True)

def gh(path, data=None):
    cmd = ['gh','api','repos/'+REPO+'/'+path]
    if data is not None:
        cmd += ['--method','POST','--input','-']
    out = subprocess.run(cmd, input=json.dumps(data) if data else None, text=True,
                         stdout=subprocess.PIPE,check=True,timeout=75)
    return json.loads(out.stdout)

def publish(items, api=gh):
    # Build a tree from upstream main. Never stage the scheduler's working directory.
    head = api('commits/main')
    tree = api('git/trees/'+head['commit']['tree']['sha']+'?recursive=1')
    require(not tree['truncated'], '远端清单不完整')
    names = [e['path'] for e in tree['tree'] if e['path'].startswith('data/radar/')]
    pending = api('pulls?state=open&per_page=100')
    require(len(pending)<100,'待处理 PR 超出一页')
    for pr in pending:
        if pr['head']['ref'].startswith('radar/'):
            names.extend(f['filename'] for f in api('pulls/'+str(pr['number'])+'/files?per_page=100'))
    new = [item for item in items if not any(n.endswith('-'+item['id']+'.json') for n in names)]
    if not new:
        return None
    entries = [{'path':'data/radar/'+filename(i),'mode':'100644','type':'blob',
                'content':json.dumps(i,ensure_ascii=False,indent=2)+'\n'} for i in new]
    branch = 'radar/'+dt.date.today().isoformat()+'-'+hashlib.sha256(json.dumps(entries).encode()).hexdigest()[:12]
    title = '热点雷达 · '+str(len(new))+' 条公开讨论'
    ref = api('git/trees',{'base_tree':head['commit']['tree']['sha'],'tree':entries})
    commit = api('git/commits',{'tree':ref['sha'],'parents':[head['sha']],'message':title})
    try:
        api('git/refs',{'ref':'refs/heads/'+branch,'sha':commit['sha']})
    except subprocess.CalledProcessError:
        # A previous run may have created the branch and lost its PR response.
        require(api('commits/'+branch)['commit']['tree']['sha']==ref['sha'],'分支内容不一致')
    return api('pulls',{'base':'main','head':branch,'title':title,
                        'body':'只含公开来源与摘要。请逐条核对发布时间、归属和原帖链接，合并前不发布。'})['html_url']

def run(rows, folder, submit=False):
    require(isinstance(rows,list) and len(rows)<=12,'每批最多 12 条')
    seen = {i['id'] for i in catalogue(folder)}
    unique = {}
    for row in rows:
        item = validate(row)
        if item['id'] not in seen:
            unique.setdefault(item['id'],item)
    items = list(unique.values())
    url = publish(items) if submit and items else None
    # The private draft is retriable. Only an approved merge updates the public catalogue.
    if not submit:
        folder.mkdir(exist_ok=True, parents=True)
        for item in items:
            (folder/filename(item)).write_text(json.dumps(item,ensure_ascii=False,indent=2)+'\n')
    return {'received':len(rows),'unique':len(items),'pullRequest':url}

def main():
    p = argparse.ArgumentParser()
    p.add_argument('batch',type=Path)
    p.add_argument('--submit',action='store_true')
    p.add_argument('--output',type=Path,default=ROOT/'private/radar/preview/data/radar')
    args = p.parse_args()
    base = ROOT/'private/radar'
    base.mkdir(exist_ok=True,parents=True)
    with (base/'lock').open('w') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        result={'at':dt.datetime.now().astimezone().isoformat(),'mode':'pr' if args.submit else 'preview'}
        try:
            rows=json.loads(args.batch.read_text())
            require(isinstance(rows,list) and len(rows)<=12,'每批最多 12 条')
            verified=[validate(row) for row in rows]
            # Leads remain private even when the public radar PR is approved.
            sys.path.insert(0,str(ROOT))
            from pipeline.lead_queue import append_signals
            result['candidateAdds']=append_signals(verified,ROOT/'private/B15/roster-candidates.json')
            result.update(run(verified,ROOT/'data/radar' if args.submit else args.output,args.submit))
        except Exception as error:
            result['error'] = type(error).__name__
            raise
        finally:
            with (base/'runs.jsonl').open('a') as log:
                print(json.dumps(result),file=log)
            print(json.dumps(result))

if __name__=='__main__':
    main()
