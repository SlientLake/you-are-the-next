import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import issue_bridge as bridge

class BridgeTests(unittest.TestCase):
    def setUp(self):
        self.rid="request_83dc9aca-58d4-4ad8-be0b-1217ab02b4bd"
        self.fields=dict(personName="样例", school="示例学校",program="示例计划",year="2026",
                         paperTitles=["Sample"],requestId=self.rid)
        self.issue=dict(number=18, user=dict(login="reporter"), state="open",
                        title="[report-request] 样例", labels=[],
                        body="```json\n"+json.dumps(self.fields)+"\n```")
        self.pr=dict(number=20,body="核查完成\n\nCloses #18",
                     base={"repo":{"full_name":"demo/project"}})
        self.receipt=dict(status="saved",personId="person_"+"a"*24,issueNumber=18,
                          papers=[dict(paperId="paper_"+c*24,title="Title|[link](x) @sample",
                                       color=color,href="https://example.org/test(1)") for c,color in
                                  zip("abc",["green","yellow","red"])])
        self.doc=dict(repo="demo/project",requestId=self.rid)
        self.comments=[]
        self.calls=[]

    def test_minimal_issue(self):
        fields = {k:self.fields[k] for k in ("requestId", "personName", "paperTitles")}
        def parse(d):
            return bridge.fields_of(dict(self.issue, body=self.issue["body"].replace(json.dumps(self.fields), json.dumps(d))))
        self.assertEqual(parse(fields), fields)
        for entry in (dict(fields, personName=" "), dict(fields, paperTitles=[]), dict(fields, email="private")):
            with self.assertRaises(ValueError):
                parse(entry)

    def api(self, repo, path, data=None, method=None):
        self.assertEqual(repo,"demo/project")
        if path=="issues/18":return self.issue
        if path=="issues/18/labels":
            self.issue["labels"]=[dict(name=data["labels"][0])]
            return []
        if path.startswith("issues/18/comments?"):return self.comments
        if path=="issues/18/comments":
            self.comments.append(dict(id=9,body=data["body"],user={"login":"github-actions[bot]"}))
            return self.comments[-1]
        self.fail(path)

    def post(self, route, payload):
        self.calls.append(route)
        if route=="issue":
            self.assertEqual(payload["fields"],self.fields)
            return dict(requestId=self.rid,issueNumber=18)
        self.assertEqual(payload["issueNumber"],18)
        return self.receipt

    def test_validate_and_retry(self):
        with patch.object(bridge,"github",self.api),patch.object(bridge,"signed",self.post):
            bridge.bind("demo/project",self.issue,"opened")
            self.assertEqual(self.issue["labels"],[dict(name="report-request")])
            self.issue["state"]="closed" # GitHub may have processed Closes first.
            for status in ("saved","duplicate"):
                self.receipt["status"]=status
                issue=bridge.linked_issue(self.pr,self.doc)
                bridge.sync_scan(self.pr,self.doc,issue)
        self.assertEqual(self.calls,["issue","issue","merge","issue","merge"])
        self.assertEqual(len(self.comments),1)
        body=self.comments[0]["body"]
        self.assertIn("本次核查 3 篇",body)
        self.assertIn("通过 1 篇，存疑 1 篇，严重问题 1 篇",body)
        self.assertIn("?person=person_",body)
        self.assertEqual(body.count("?paper=paper_"),3)
        self.assertNotIn("@sample",body)
        self.assertIn("test%281%29",body)

    def test_reject_cross_link_or_missing_binding(self):
        with patch.object(bridge,"github",self.api):
            for doc,body in [(dict(requestId="other"),"Closes #18"),({},"Closes #18"),
                             (self.doc,"Closes #18\nCloses #19"),(self.doc,"Closes other/repo#18")]:
                with self.assertRaises(ValueError):bridge.linked_issue(dict(self.pr,body=body),doc)
        self.assertIsNone(bridge.linked_issue(dict(self.pr,body=None),{}))
        for invalid in [dict(pull_request={}),dict(body="plain"),dict(body="```json\n"+json.dumps(dict(self.fields,email="hidden"))+"\n```")]:
            with self.assertRaises(ValueError):bridge.fields_of(dict(self.issue,**invalid))

    def test_no_comment_on_sync_failure(self):
        with patch.object(bridge,"github",self.api),patch.object(bridge,"signed",self.post):
            for change in [dict(issueNumber=99), dict(status="failed"),dict(papers=[])]:
                self.receipt.update(change)
                with self.assertRaises(ValueError):
                    bridge.sync_scan(self.pr,self.doc,self.issue)
                self.receipt.update(issueNumber=18,status="saved")
        self.assertFalse(self.comments)

    def test_closed_before_opened(self):
        with tempfile.TemporaryDirectory() as cwd, patch.object(bridge,"github",self.api), patch.object(bridge,"signed",self.post) as submit:
            event=Path(cwd)/"event.json"
            self.issue["state"]="closed"
            event.write_text(json.dumps(dict(action="opened",issue=self.issue)))
            with patch.dict(os.environ,{"GITHUB_EVENT_PATH":str(event),"GITHUB_REPOSITORY":"demo/project"}):
                bridge.receive()
            self.assertEqual(self.calls,["issue","issue"])
            self.assertEqual(self.issue["labels"],[{"name":"report-request"}])

    def test_probe_is_restricted_to_self_authored_test_issue(self):
        with tempfile.TemporaryDirectory() as cwd, patch.object(bridge,"github",self.api), patch.object(bridge,"signed",self.post):
            event=Path(cwd)/"event.json"
            event.write_text(json.dumps(dict(inputs={"issue":"18","probe":"true"})))
            with patch.dict(os.environ,{"GITHUB_EVENT_PATH":str(event),"GITHUB_REPOSITORY":"demo/project",
                                        "GITHUB_EVENT_NAME":"workflow_dispatch","GITHUB_ACTOR":"reporter"}):
                with self.assertRaises(ValueError):bridge.receive()
                self.fields["personName"]="系统联调（非真实人员）"
                self.issue["body"]="```json\n"+json.dumps(self.fields)+"\n```"
                with patch.dict(os.environ,{"GITHUB_ACTOR":"another"}):
                    with self.assertRaises(ValueError):bridge.receive()
                bridge.receive()
                bridge.receive()
                self.assertEqual(len(self.comments),1)
                self.assertEqual(self.calls,["issue","issue"])
                self.assertNotIn("核查结果已上线",self.comments[0]["body"])

    def test_no_label_when_binding_fails(self):
        with patch.object(bridge,"signed",return_value={"issueNumber":11}),patch.object(bridge,"github") as git:
            with self.assertRaises(ValueError):bridge.bind("demo/project",self.issue,"opened")
            git.assert_not_called()

    def test_forged_comment_cannot_suppress_bot(self):
        msg=bridge.format_reply(20,self.receipt)
        self.comments=[dict(id=1,user={"login":"user"},body=msg)]
        with patch.object(bridge,"github",self.api):
            bridge.publish_reply("demo/project",18,msg)
        self.assertEqual(len(self.comments),2)

if __name__=="__main__":
    unittest.main()
