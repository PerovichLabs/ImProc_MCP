# SPDX-License-Identifier: Apache-2.0
"""Jobs: ImProc commands started in the background, and what is known about how they ended."""
from __future__ import annotations

import datetime as dt
import json
import os
import re
import secrets
import subprocess
import sys
import time

from ._runjob import utc_now, write_json_atomic

JOB_ID = re.compile(r"^\d{8}-\d{6}-[0-9a-f]{6}$")
HEARTBEAT_MAX_AGE = 30.0            # seconds without a heartbeat after which a job without exit.json is "lost"

RUNNING, FINISHED, CANCELLED, LOST = "running", "finished", "cancelled", "lost"

LOST_TEXT = ("The process that ran ImProc ended without recording an exit code (the computer was shut down, or the "
             "process was stopped from outside). Nothing is known about the result beyond ImProc's own records; "
             "treat the run as failed and run it again: ImProc resumes and skips the series it had verified.")


class JobError(Exception):
    """A job cannot be started, or is not known."""


def read_tail(path: str, lines: int, start: int = 0, max_bytes: int = 400_000) -> list:
    """The last `lines` lines of a text file, read from byte `start` on; [] if the file is absent."""
    if lines <= 0 or not os.path.isfile(path):
        return []
    size = os.path.getsize(path)
    start = min(max(start, 0), size)
    begin = max(start, size - max_bytes)
    with open(path, "rb") as fh:
        fh.seek(begin)
        data = fh.read()
    text = data.decode("utf8", errors="replace").splitlines()
    if begin > start and text:
        text = text[1:]                              # the first line is cut
    return text[-lines:]


class JobStore:
    """One folder per job under `state_dir`. The folder is the only state: a server that is started again finds
    the jobs of the server before it."""

    def __init__(self, state_dir: str):
        self.state_dir = os.path.realpath(state_dir)
        os.makedirs(self.state_dir, exist_ok=True)

    def folder(self, job_id: str) -> str:
        if not isinstance(job_id, str) or not JOB_ID.match(job_id):
            raise JobError(f"{job_id!r} is not a job id")
        path = os.path.join(self.state_dir, job_id)
        if not os.path.isfile(os.path.join(path, "job.json")):
            raise JobError(f"no job {job_id}")
        return path

    def start(self, kind: str, command: list, details: dict) -> dict:
        """Start `command` detached and return the job as `get` gives it."""
        job_id = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%d-%H%M%S-") + secrets.token_hex(3)
        folder = os.path.join(self.state_dir, job_id)
        os.makedirs(folder)
        job = {"job_id": job_id, "kind": kind, "command": [str(c) for c in command], "started_utc": utc_now(),
               "env": {"PYTHONUNBUFFERED": "1", "PYTHONUTF8": "1"}, **details}
        write_json_atomic(os.path.join(folder, "job.json"), job)
        flags = {}
        if os.name == "nt":
            flags["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW
        else:
            flags["start_new_session"] = True
        # by file, not by -m: the runner needs nothing but the standard library, and no PYTHONPATH is set that
        # the ImProc command would inherit
        runner = os.path.join(os.path.dirname(os.path.abspath(__file__)), "_runjob.py")
        subprocess.Popen([sys.executable, runner, folder], cwd=folder,
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         close_fds=True, **flags)
        return self.get(job_id)

    def get(self, job_id: str) -> dict:
        """The job with its state: running, finished (exit_code is ImProc's), cancelled or lost."""
        folder = self.folder(job_id)
        with open(os.path.join(folder, "job.json"), encoding="utf8") as fh:
            job = json.load(fh)
        job.pop("env", None)
        job["console_file"] = os.path.join(folder, "console.txt")
        exit_file = os.path.join(folder, "exit.json")
        if os.path.isfile(exit_file):
            with open(exit_file, encoding="utf8") as fh:
                end = json.load(fh)
            job.update(state=CANCELLED if end.get("cancelled") else FINISHED, exit_code=end.get("exit_code"),
                       ended_utc=end.get("ended_utc"))
            if end.get("error"):
                job["error"] = end["error"]
            return job
        beat = os.path.join(folder, "heartbeat")
        last = os.path.getmtime(beat if os.path.isfile(beat) else os.path.join(folder, "job.json"))
        if time.time() - last <= HEARTBEAT_MAX_AGE:
            job.update(state=RUNNING, exit_code=None)
        else:
            job.update(state=LOST, exit_code=None, error=LOST_TEXT)
        return job

    def list(self) -> list:
        out = []
        for name in sorted(os.listdir(self.state_dir), reverse=True):
            if JOB_ID.match(name) and os.path.isfile(os.path.join(self.state_dir, name, "job.json")):
                out.append(self.get(name))
        return out

    def cancel(self, job_id: str) -> dict:
        folder = self.folder(job_id)
        if self.get(job_id)["state"] == RUNNING:
            with open(os.path.join(folder, "cancel"), "w", encoding="utf8") as fh:
                fh.write(utc_now())
        return self.get(job_id)

    def console_tail(self, job_id: str, lines: int) -> list:
        return read_tail(os.path.join(self.folder(job_id), "console.txt"), lines)
