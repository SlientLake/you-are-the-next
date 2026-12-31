"""Argument validation must work without importing the scanner or installing uv."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest

LAUNCH = Path(__file__).resolve().parents[1] / "skill/scripts/launch.py"


class Launcher(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="yatn job ")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def cli(self, *args):
        return subprocess.run([sys.executable, str(LAUNCH), *args], cwd=self.root,
                              text=True, capture_output=True, timeout=10,
                              env=dict(os.environ, YATN_USE_PYTHON="1"))

    def test_help_works_from_any_directory(self):
        for args in [("--help",), ("-h",), ("start","--help"), ("status","--help")]:
            result = self.cli(*args)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("usage:", result.stdout)
        self.assertEqual(list(self.root.iterdir()), [])

    def test_invalid_invocations_leave_no_job(self):
        for args in [(), ("start",), ("status",), ("status","missing"),
                     ("start","job"), ("start","job","bogus"), ("other","job")]:
            result = self.cli(*args)
            self.assertEqual(result.returncode, 2)
            self.assertIn("usage:", result.stderr)
            self.assertNotIn("Traceback", result.stderr)
        self.assertEqual(list(self.root.iterdir()), [])

    def test_start_status_and_existing_directory(self):
        r = self.cli("start", "job one", "programs", "--filter", "腾讯")
        self.assertEqual(r.returncode, 0, r.stderr)
        status = Path(json.loads(r.stdout)["status"])
        self.assertEqual(status.resolve(), (self.root/"job one/status.json").resolve())
        end = time.monotonic()+30
        while time.monotonic()<end:
            record = json.loads(self.cli("status","job one").stdout)
            if record["state"] not in ("running","starting"):
                break
            time.sleep(0.15)
        self.assertEqual(record["state"], "exited", record)
        output = json.loads((status.parent/"response.json").read_text())
        self.assertTrue(output)
        self.assertTrue(all("腾讯" in str(row) for row in output))
        retry = self.cli("start", "job one", "programs")
        self.assertEqual(retry.returncode, 2)
        self.assertNotIn("Traceback", retry.stderr)
        self.assertEqual(json.loads(status.read_text()), record)
