"""Offline review of our GitHub checks. No external PRs, emails or browser writes."""
import json, unittest, tempfile, hashlib
from pathlib import Path
from check import check_submission,envelope,keys,SIX
from radar.collect import validate as post, run, publish

class Community(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.x={'title':'示例讨论','summary':'作者介绍了项目。帖子提供了论文线索。','points':['只描述原帖'],
            'author':'example','platform':'X','url':'https://x.com/example/status/1234567','publishedAt':'2026-01-01','tags':['圈内热议']}
        self.red={**self.x,'platform':'小红书','url':'https://www.xiaohongshu.com/explore/'+'b'*24,'shareCode':'示例 http://xhslink.com/a/example'}
    def test_publish(self):
        def stub(path,data):
            self.assertEqual(data['base'],'main')
            return {'html_url':'test'}
        calls=[]
        def api(path, data=None):
            calls.append(path)
            if path=='commits/main':return {'sha':'0','commit':{'tree':{'sha':'1'}}}
            if path.startswith('git/trees/'):return {'tree':[],'truncated':False}
            if path.startswith('pulls?'):return []
            if path=='git/trees':
                self.assertTrue(all(e['path'].startswith('data/radar/') for e in data['tree']))
            if path=='pulls':return stub(path,data)
            return {'sha':'2'}
        self.assertEqual(publish([post(self.x),post(self.red)],api),'test')
        self.assertEqual(calls.count('pulls'),1)
    def test_dedup(self):
        self.assertEqual(run([self.x,self.x,self.red],self.root)['unique'],2)
        self.assertEqual(run([self.red,self.x],self.root)['unique'],0)
    def test_private(self):
        for r in [dict(self.x,summary='demo@example.org'),dict(self.red,shareCode='https://invalid.org/'),dict(self.x,email='test'),dict(self.x,url=self.x['url']+'?token=1')]:
            with self.assertRaises(ValueError):post(r)
    def test_pr(self):
        # A real public PNG lets the validator check the same bytes as the uploaded evidence.
        src=next((Path(__file__).parents[1]/'data/evidence').glob('*.png'),None)
        if not src:src=next((Path(__file__).parents[1]/'web/public/evidence').glob('*.png'))
        b=src.read_bytes()
        file='evidence/'+hashlib.sha256(b).hexdigest()+'.png'
        (self.root/'evidence').mkdir()
        (self.root/file).write_bytes(b)
        digest='c'*64
        shot=dict(caption='第1页·表1总分',pdfHash=digest,page=1,pageCount=2,localPath=file,sourceUrl='https://example.org/paper')
        issue=dict(severity='major',impactOnConclusion='Changes the ordering',description='表中三行分数相加为六，合计栏写成了八。',type='数值复算',headline='表中合计多算了两分',summary='三行总分为六，合计栏记为八。',screenshots=[shot])
        paper=dict(title='sample',authors=['Tester'],paperId='test',report=dict(color='yellow',status='completed',pdfHash=digest,issues=[issue]))
        steps=[dict(paperId='test',step=s,pdf=dict(pdfHash=digest)) for s in SIX]
        result=dict(input={'paper':'sample'},result=dict(personName='Tester',paper='sample',program='Test',time='2026'),
            contributor=dict(modelName='Example'),person=dict(school='school'),panorama=dict(papers=[paper]),scanLog=dict(steps=steps))
        f=self.root/'result.json'
        f.write_text(json.dumps(result))
        checked=check_submission(f,set())
        pr=dict(base=dict(repo=dict(full_name='demo/test')),merge_commit_sha='a'*40,number=3,user=dict(login='verified'),merged_at='2026-01-02')
        body=envelope(pr,Path('data/submissions/check/result.json'),checked)
        self.assertIn('raw.githubusercontent.com/demo/test/'+'a'*40,json.dumps(body))
        with self.assertRaises(ValueError):check_submission(f,keys(paper))
        for bad in [dict(result,email='private'),dict(result,scanLog=dict(steps=steps[1:]))]:
            f.write_text(json.dumps(bad))
            with self.assertRaises(ValueError):check_submission(f,set())
        for entry in (dict(impactOnConclusion=''),dict(calculation=dict(operation='mean',values=['1.0','3.0'],reported='2.0'))):
            altered=issue.copy()
            issue.update(entry)
            f.write_text(json.dumps(result))
            with self.assertRaises(ValueError):check_submission(f,set())
            issue.clear()
            issue.update(altered)
        for entry in (dict(headline=''),dict(type='arithmetic'),dict(summary='过'*37),
                      dict(screenshots=[shot,shot]),dict(screenshots=[dict(shot,caption='长'*21)]),
                      dict(screenshots=[dict(shot,caption=issue['description'])])):
            altered=issue.copy()
            issue.update(entry)
            f.write_text(json.dumps(result))
            with self.assertRaises(ValueError):check_submission(f,set())
            issue.clear()
            issue.update(altered)
        shot['pdfHash']='d'*64
        f.write_text(json.dumps(result))
        with self.assertRaises(ValueError):check_submission(f,set())
        shot['pdfHash']=digest
        f.write_text(json.dumps(result))
        (self.root/file).unlink()
        with self.assertRaises(FileNotFoundError):check_submission(f,set())
if __name__=='__main__':unittest.main()
