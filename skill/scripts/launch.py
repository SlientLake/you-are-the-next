"""Run from any CWD. Cold uv setup, scanning and review stay outside the host shell timeout."""

import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve()
ROOT = HERE.parents[1]


def launch(folder, args):
    status = folder / "status.json"
    log = folder / "run.log"
    if args[0] == "status":
        print(status.read_text(encoding="utf8"))
        return
    if args[0] == "start":
        folder.mkdir(parents=True, exist_ok=False)
        status.write_text('{"state":"starting"}', encoding="utf8")
        kwargs = (
            {
                "creationflags": subprocess.CREATE_NEW_PROCESS_GROUP
                | subprocess.DETACHED_PROCESS
            }
            if os.name == "nt"
            else {"start_new_session": True}
        )
        with log.open("wb") as stream:
            proc = subprocess.Popen(
                [sys.executable, str(HERE), "_run", str(folder), *args[1:]],
                stdin=subprocess.DEVNULL,
                stdout=stream,
                stderr=subprocess.STDOUT,
                **kwargs,
            )
        print(json.dumps({"pid": proc.pid, "status": str(status)}, ensure_ascii=False))
        return
    if args[0] != "_run":
        raise ValueError("start or status")

    def update(state, **details):
        tmp = status.with_suffix(".tmp")
        tmp.write_text(json.dumps(dict(state=state, **details)), encoding="utf8")
        tmp.replace(status)

    start = time.monotonic()
    update("running", pid=os.getpid())
    try:
        cmd = [sys.executable]
        if shutil.which("uv") and not os.getenv("YATN_USE_PYTHON"):
            cmd = [
                "uv",
                "run",
                "--no-project",
                "--python",
                ">=3.11",
                "--with-requirements",
                str(ROOT / "requirements.txt"),
                "python",
            ]
        with (folder / "response.json").open("wb") as out:
            subprocess.run(
                [*cmd, str(ROOT / "scripts/yatn.py"), *args[1:]], check=True, stdout=out
            )
        update("exited", exitCode=0, seconds=round(time.monotonic() - start, 2))
    except (OSError, subprocess.SubprocessError) as exc:
        update(
            "failed",
            error=type(exc).__name__,
            exitCode=getattr(exc, "returncode", None),
        )
        raise


if __name__ == "__main__":
    launch(Path(sys.argv[2]).resolve(), [sys.argv[1], *sys.argv[3:]])
