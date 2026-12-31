"""Run from any CWD. Cold uv setup, scanning and review stay outside the host shell timeout."""

import argparse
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


def main(argv):
    # The child is started only after the parent creates the job directory.
    if argv[:1] == ["_run"]:
        if len(argv) < 3 or not (Path(argv[1]) / "status.json").is_file():
            raise SystemExit("内部任务缺少启动记录，请使用 start 创建任务。")
        launch(Path(argv[1]).resolve(), ["_run", *argv[2:]])
        return

    parser = argparse.ArgumentParser(
        description="You Are The Next · 后台任务启动器",
        epilog="示例：python3 launch.py start job-1 programs   /   python3 launch.py status job-1",
    )
    actions = parser.add_subparsers(dest="action", required=True)
    start = actions.add_parser("start", help="新建任务并立即返回进程与状态文件位置")
    start.add_argument("folder", type=Path, metavar="JOB", help="尚未使用的任务目录")
    start.add_argument("command", choices=("programs", "roster", "search", "scan",
                                           "batch", "worker", "report", "issues", "claim"))
    start.add_argument("options", nargs=argparse.REMAINDER, help="原样传给该子命令的参数")
    status = actions.add_parser("status", help="读取已有任务的 status.json")
    status.add_argument("folder", type=Path, metavar="JOB", help="启动时指定的任务目录")
    args = parser.parse_args(argv)
    folder = args.folder.resolve()
    try:
        if args.action == "status":
            if not (folder / "status.json").is_file():
                parser.error("没有找到该任务的 status.json，请检查 JOB 目录。")
            launch(folder, ["status"])
        else:
            launch(folder, ["start", args.command, *args.options])
    except FileExistsError:
        parser.error("任务目录已存在。查询进度请用 status，新任务请换一个目录。")
    except OSError as exc:
        parser.error(f"任务目录或启动环境不可用：{exc.strerror}")


if __name__ == "__main__":
    main(sys.argv[1:])
