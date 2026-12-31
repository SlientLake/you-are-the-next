"""REST transport, independent of the local search and checks."""

import copy
from pathlib import Path
from urllib.parse import quote

import requests
from core import FIELDS, query, save


class Site:
    def __init__(self, base, token=None):
        if not base or not base.startswith(("http://", "https://")):
            raise ValueError(
                "站内查询、共建和 worker 需要设置 YATN_BASE_URL 或 --base-url"
            )
        self.base = base.rstrip("/") + "/api/"
        self.token = token

    def call(self, method, path, **kwargs):
        if path.startswith("jobs/") or path == "evidence":
            if not self.token:
                raise ValueError("worker 需要 WORKER_TOKEN")
            kwargs["headers"] = {"Authorization": "Bearer " + self.token}
        r = requests.request(method, self.base + path, timeout=60, **kwargs)
        r.raise_for_status()
        return r.json()

    def lookup(self, data):
        q = query(data)
        params = {k: q[k] for k in FIELDS if q[k]}
        found = self.call("GET", "persons/search", params=dict(params, mode="skill"))
        people = found.get("persons", [])
        if len(people) != 1:
            return found
        person = people[0]
        panorama = self.call(
            "GET", "persons/" + quote(str(person["personId"]), safe="")
        )
        for paper in panorama.get("panorama", {}).get("papers", []):
            pid = paper.get("paperId") or paper.get("id")
            if not pid:
                continue
            # Full panoramas embed reports. Retrieve only missing details.
            report = paper.get("report")
            if not isinstance(report, dict) or "issues" not in report:
                report = self.call("GET", "papers/" + quote(str(pid), safe="") + "/report")
            paper["report"] = report
            for issue in report.get("issues", []):
                ids = issue.get("screenshotIds") or []
                if ids and not issue.get("screenshots"):
                    issue["screenshots"] = [
                        self.call("GET", "evidence/" + quote(str(i), safe=""))
                        for i in ids
                    ]
                for shot in issue.get("screenshots", []):
                    path = shot.get("imageUrl") or ""
                    if path.startswith("/") and not path.startswith("//"):
                        shot["imageUrl"] = self.base.removesuffix("/api/") + path
        return panorama

    def upload(self, payload, root, request_id, lease_id=None):
        if not request_id or not self.token:
            raise ValueError("仅私有核查任务可直接上传")
        root = Path(root).resolve()
        data = copy.deepcopy(payload)
        uploaded = {}
        for paper in data["panorama"]["papers"]:
            paper.pop("pdfPath", None)
            for issue in paper["report"]["issues"]:
                for shot in issue["screenshots"]:
                    rel = shot.pop("localPath", None)
                    if rel:
                        path = (root / rel).resolve()
                        if (
                            not path.is_relative_to(root / "evidence")
                            or path.suffix.lower() != ".png"
                        ):
                            raise ValueError("截图路径与本次扫描不匹配")
                        if rel not in uploaded:
                            with path.open("rb") as stream:
                                uploaded[rel] = self.call(
                                    "POST",
                                    "evidence",
                                    files={"file": (path.name, stream, "image/png")},
                                )
                        shot.update(uploaded[rel])
                issue["screenshotIds"] = [
                    shot["evidenceId"] for shot in issue["screenshots"]
                ]
        target = "jobs/" + quote(str(request_id), safe="") + "/complete"
        data["leaseId"] = lease_id
        receipt = self.call("POST", target, json=data)
        save(root / "receipt.json", receipt)
        return receipt
