"""Run this validator from the trusted base checkout, never from an incoming PR."""
import hashlib, hmac, json, os, re, subprocess, sys, urllib.request
from pathlib import Path

BASE=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(BASE))
from pipeline.validate_skills import validate
from skill.scripts.intervals import audit
from radar.collect import catalogue, require

BANNED=re.compile(r'^(?:__proto__|constructor|prototype|email|feedback|problem|password|secret|token|authorization|api_?key|pdfPath|images|imageUrl|evidenceId)$',re.I)
LEAK=re.compile(r'[\w.+-]+@[\w.-]+\.[a-zA-Z]{2,}|/(Users|Volumes|home|private|tmp)/|github_pat_|gh[pousr]_[A-Za-z0-9]{15}|[?&](token|api_key|access_token)=|^\s*(javascript:|file:|data:)',re.I)
SHOT=r'evidence/([0-9a-f]{64})\.png'
SUB=r'data/submissions/[a-f0-9]{32}/'
SIX=['metadata_fetch','pdf_parse','rule_check','llm_deep_review','grade_and_evidence','local_output']

def clean(obj):
    if isinstance(obj,dict):
        for k,v in obj.items():
            require(not BANNED.search(k),'禁止身份凭据、反馈或私密字段')
            if k=='localPath':
                require(re.fullmatch(SHOT,v),'截图必须在本次提交内')
            clean(k)
            clean(v)
    elif isinstance(obj,list):
        for item in obj: clean(item)
    elif isinstance(obj,str):
        require(not LEAK.search(obj),'疑似私密信息或非法链接')

def papers(row):
    return row['panorama']['papers']

def keys(p):
    return {k+':'+re.sub(r'\s+','',str(p[k])).casefold() for k in ('title','doi','arxivId','dblpKey') if p.get(k)}

def check_submission(path, protected):
    require(path.stat().st_size<3500000,'结果过大')
    d=json.loads(path.read_text())
    clean(d)
    require(set(d)<=set('input result person program panorama scanLog contributor requestId'.split()),'未知顶层字段')
    require(all(str(d['result'].get(k) or '').strip() for k in ['personName','program','time','paper']),'结果四字段')
    require(d['person']['school'].strip() and d['contributor']['modelName'].strip() and d['input'],'缺少学校、模型或输入')
    if 'requestId' in d:
        require(re.fullmatch(r'request_[0-9a-f-]{36}',d['requestId']),'提报编号格式')
    logs={}
    for s in d['scanLog']['steps']:
        logs.setdefault(s['paperId'],[]).append(s)
    refs={path}
    checked=0
    for p in papers(d):
        require(p['title'].strip() and p['authors'],'论文信息不完整')
        r=p.get('report') or {}
        if not r.get('color'): continue
        require(not protected.intersection(keys(p)),'禁止覆盖已有报告')
        protected.update(keys(p))
        checked+=1
        steps=logs[p['paperId']]
        require([s['step'] for s in steps]==SIX,'缺少六步扫描记录')
        digest=steps[0]['pdf']['pdfHash']
        require(re.fullmatch('[a-f0-9]{64}',digest) and r['pdfHash']==digest,'PDF 哈希不一致')
        require(r['status']=='completed' and r['color'] in ['green','yellow','red'],'结论无效')
        require(bool(r['issues'])==(r['color']!='green'),'分级和问题不符')
        if r['issues']:
            critical = any(i.get('severity')=='critical' for i in r['issues'])
            require((r['color']=='red')==critical,'分级与实质影响不一致')
        for issue in r['issues']:
            require(issue.get('severity') in ('major','critical') and isinstance(issue.get('impactOnConclusion'),str) and issue['impactOnConclusion'].strip(),'请说明对比较或结论的实质影响')
            if issue.get('calculation'):
                computed=audit(issue['calculation'])
                require(not computed['overlap'],'可由舍入解释的结果不得作为疑点')
                require(issue.get('bounds',computed)==computed,'请核对原始显示精度及派生区间')
            for field,limit in [('type',20),('headline',36),('summary',36)]:
                value=issue.get(field)
                require(isinstance(value,str) and re.search('[一-鿿]',value) and len(value)<=limit,
                        f'请提供中文 {field}，至多 {limit} 字')
            require(issue['description'].strip() and issue['screenshots'],'缺少问题证据')
            captions=set()
            for shot in issue['screenshots']:
                caption=shot.get('caption')
                require(isinstance(caption,str) and 0<len(caption)<=20 and caption.strip()
                        and caption.strip()!=issue['description'].strip() and caption.strip() not in captions,
                        '每张图须有单独的定位图注，至多 20 字')
                captions.add(caption.strip())
                require(shot['pdfHash']==digest and 1<=shot['page']<=shot['pageCount'],'页码或截图版本不符')
                match=re.fullmatch(SHOT,shot['localPath'])
                require(match and shot['sourceUrl'].startswith('https://'),'截图来源无效')
                file=path.parent/shot['localPath']
                require(not file.is_symlink() and file.stat().st_size<=4000000,'证据过大或无效')
                b=file.read_bytes()
                require(hashlib.sha256(b).hexdigest()==match[1] and b.startswith(b'\x89PNG\r\n\x1a\n') and b.endswith(b'IEND\xaeB`\x82'),'PNG 内容不一致')
                refs.add(file)
    require(checked>0,'没有已核查的论文')
    require(refs=={p for p in path.parent.rglob('*') if p.is_file()},'有未引用附件')
    return d

def validate_pr(root,base,login):
    def git(*args):
        return subprocess.check_output(['git','-C',str(root),*args]).decode()
    changes=git('diff','--no-renames','--name-status','-z',base,'HEAD').strip('\0').split('\0')
    require(changes and all(s=='A' for s in changes[::2]),'共建仅允许新增文件')
    paths=changes[1::2]
    for f in paths:
        require((root/f).is_file() and not (root/f).is_symlink() and (root/f).resolve().is_relative_to(root.resolve()),'路径异常')
    if all(re.fullmatch(r'data/radar/[a-z0-9-]+\.json',f) for f in paths):
        catalogue(root/'data/radar')
        return
    if all(re.fullmatch(r'skills/[a-z0-9-]+/(manifest.json|SKILL.md|icon.svg)',f) for f in paths):
        items=validate(root/'skills')
        for name in {f.split('/')[1] for f in paths}:
            row=next(r for r in items if r['id']==name)
            require(row['category']=='community' and row['author'].lower()==login.lower(),'作者须与 PR 身份一致')
        return
    require(all(re.fullmatch(SUB+'(result\\.json|'+SHOT+')',f) for f in paths) and len({f.split('/')[2] for f in paths})==1,'仅允许一份核查，或单独提交武器、雷达')
    path=root/paths[0].split('/evidence/')[0].split('/result.json')[0]/'result.json'
    require(str(path.relative_to(root)) in paths,'不能修改已合并数据')
    protected=set()
    for row in json.loads((root/'data/seed.json').read_text()):
        for p in papers(row):
            if (p.get('report') or {}).get('color'): protected.update(keys(p))
    for other in (root/'data/submissions').glob('*/result.json'):
        if other!=path:
            for p in papers(json.loads(other.read_text())):
                if (p.get('report') or {}).get('color'): protected.update(keys(p))
    return path,check_submission(path,protected)

def envelope(pr,path,payload):
    repo=pr['base']['repo']['full_name']
    commit=pr['merge_commit_sha']
    for p in papers(payload):
        for i in (p.get('report') or {}).get('issues',[]):
            for s in i['screenshots']:
                s['imageUrl']=f'https://raw.githubusercontent.com/{repo}/{commit}/{path.parent}/'+s.pop('localPath')
    return dict(repo=repo,pr=pr['number'],login=pr['user']['login'],mergedAt=pr['merged_at'],commit=commit,
                payload=payload,requestId=payload.get('requestId'))

def sync(doc):
    key=os.environ.get('YATN_SECRET','')
    require(key,'尚未配置 GITHUB_WEBHOOK_SECRET')
    raw=json.dumps(doc,ensure_ascii=False,separators=(',',':')).encode()
    signature='sha256='+hmac.new(key.encode(),raw,'sha256').hexdigest()
    request=urllib.request.Request('https://you-are-the-next.vercel.app/api/github/merge',data=raw,
        headers={'Content-Type':'application/json','X-Hub-Signature-256':signature})
    with urllib.request.urlopen(request,timeout=45) as response:
        print('同步结果',json.load(response)['status'])

if __name__=='__main__':
    pr=json.loads(Path(os.environ['GITHUB_EVENT_PATH']).read_text())['pull_request']
    merged=sys.argv[1]=='merge'
    root=Path.cwd()
    result=validate_pr(root,'HEAD^1' if merged else pr['base']['sha'],pr['user']['login'])
    if merged and result:
        path,payload=result
        sync(envelope(pr,path.relative_to(root),payload))
    if merged and not result:
        print('No scan submitted. No callback, mail or points.')
    print('Validated')
