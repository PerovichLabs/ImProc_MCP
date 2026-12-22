# SPDX-License-Identifier: Apache-2.0
"""
improc_mcp._runjob -- runs one ImProc command and records how it ended.

    python -m improc_mcp._runjob <job folder>

Started by the server, detached from it, so that a conversion of several hours does not end when the client
closes the server. Reads <job folder>/job.json (keys: command, env), runs the command with its output in
<job folder>/console.txt, rewrites <job folder>/heartbeat every second while the command runs, stops the command
when <job folder>/cancel appears, and at the end writes <job folder>/exit.json (exit_code, ended_utc, cancelled).
The exit code is the one of the ImProc command, unchanged.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import signal
import subprocess
import sys
import time


def write_json_atomic(path: str, obj) -> None:
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf8") as fh:
        json.dump(obj, fh, indent=1)
    os.replace(tmp, path)


def utc_now() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")


def stop_tree(proc: subprocess.Popen) -> None:
    """Stop the command and the processes it started (the workers of --jobs)."""
    if proc.poll() is not None:
        return
    if os.name == "nt":
        subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
    else:
        try:
            os.killpg(proc.pid, signal.SIGTERM)
        except ProcessLookupError:
            return
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) != 1:
        print("usage: python -m improc_mcp._runjob <job folder>", file=sys.stderr)
        return 2
    folder = argv[0]
    with open(os.path.join(folder, "job.json"), encoding="utf8") as fh:
        job = json.load(fh)
    env = dict(os.environ)
    env.update(job.get("env") or {})
    heartbeat, cancel = os.path.join(folder, "heartbeat"), os.path.join(folder, "cancel")
    cancelled, error = False, None
    with open(os.path.join(folder, "console.txt"), "ab") as console:
        try:
            proc = subprocess.Popen(job["command"], cwd=folder, env=env, stdin=subprocess.DEVNULL,
                                    stdout=console, stderr=subprocess.STDOUT,
                                    start_new_session=(os.name != "nt"))
        except OSError as err:
            write_json_atomic(os.path.join(folder, "exit.json"),
                              {"exit_code": None, "ended_utc": utc_now(), "cancelled": False,
                               "error": f"the command could not be started: {err}"})
            return 2
        while True:
            with open(heartbeat, "w", encoding="utf8") as fh:
                fh.write(utc_now())
            try:
                proc.wait(timeout=1.0)
                break
            except subprocess.TimeoutExpired:
                pass
            if not cancelled and os.path.exists(cancel):
                cancelled = True
                stop_tree(proc)
        code = proc.returncode
    write_json_atomic(os.path.join(folder, "exit.json"),
                      {"exit_code": code, "ended_utc": utc_now(), "cancelled": cancelled, "error": error})
    return 0


if __name__ == "__main__":
    sys.exit(main())
