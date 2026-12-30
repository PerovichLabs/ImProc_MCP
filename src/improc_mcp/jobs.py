# SPDX-License-Identifier: Apache-2.0
"""Jobs: ImProc commands started in the background, and what is known about how they ended."""
from __future__ import annotations

import datetime as dt
import json
import os
import re
import subprocess
import sys
import time

from ._runjob import in_rounds, open_to_read, utc_now, write_json_atomic

JOB_ID = re.compile(r"^\d{8}-\d{6}-[0-9a-f]{6}$")
HEARTBEAT_MAX_AGE = 30.0            # seconds without a heartbeat after which a job without exit.json is "lost"
# seconds a started job may take to write its first heartbeat. The start itself can be slow: on Windows it goes
# through PowerShell and the WMI service, and a virus scanner reads every program on its first run
START_MAX_AGE = 300.0
NOT_YET_TEXT = ("the process that runs ImProc has not reported yet: it is still starting, or it ended before its first "
                f"report, which cannot be told apart now. If it does not report within {int(START_MAX_AGE)} s of the start, "
                "the job is shown as lost")

RUNNING, FINISHED, CANCELLED, LOST = "running", "finished", "cancelled", "lost"

LOST_TEXT = (f"The process that runs ImProc has not reported for more than {int(HEARTBEAT_MAX_AGE)} s and left no exit "
             "code: most likely it ended (the computer was shut down, or the process was stopped from outside). "
             "Nothing is known about the result beyond ImProc's own records")
NEVER_TEXT = (f"The process that runs ImProc has not reported at all within {int(START_MAX_AGE)} s of the start and left no "
              "exit code: most likely it ended before its first report (the computer was shut down, or the process was "
              "stopped from outside). Nothing is known about the result beyond ImProc's own records")
LOST_RUN = "; treat the run as failed and run it again: ImProc resumes and skips the series it had verified."
LOST_FORCED = "; treat the run as failed."            # what to do is said with FORCED_TEXT
LOST_CHECK = ". This is not a result: nothing is known about the files from this check; run it again."


class JobError(Exception):
    """A job cannot be started, or is not known."""


def _record(path: str, wait: float | None = None) -> dict:
    """job.json or exit.json of a job; `wait` as in _runjob.patiently."""
    try:
        with open_to_read(path, encoding="utf8", wait=wait) as fh:
            found = json.load(fh)
    except PermissionError as err:                  # it says how the job ended, so without it nothing can be said
        raise JobError(f"the job record {path} cannot be opened at this moment ({err}): nothing can be said about this "
                       "job until it can; ask again") from err
    except ValueError as err:                       # for example empty after a power cut
        raise JobError(f"the job record {path} is damaged ({err}): nothing is known about this job") from err
    if not isinstance(found, dict):
        raise JobError(f"the job record {path} is damaged: nothing is known about this job")
    return found


def read_tail(path: str, lines: int, start: int = 0, end: int | None = None, max_bytes: int = 400_000) -> list:
    """The last `lines` lines of a text file between the bytes `start` and `end` (None: to its end); [] if the file is
    absent."""
    if lines <= 0 or not os.path.isfile(path):
        return []
    size = os.path.getsize(path)
    if end is not None:
        size = min(size, end)
    start = min(max(start, 0), size)
    begin = max(start, size - max_bytes)
    with open_to_read(path, "rb") as fh:
        fh.seek(begin)
        data = fh.read(size - begin)
    text = data.decode("utf8", errors="replace").splitlines()
    if begin > start and text:
        text = text[1:]                              # the first line is cut
    return text[-lines:]


BREAKAWAY, WMI, CHILD, SESSION = "breakaway", "wmi", "child", "session"
# Windows: a client may hold this server in a Job Object that ends every process in it when the client closes
# (the MCP Python SDK does). The runner is therefore started outside that job: first with the breakaway flag
# (refused unless the job allows it), then through WMI (the process is then created by the WMI service, not by
# this server), and only if both fail as an ordinary child process, which the job record then says.
START_METHODS = (BREAKAWAY, WMI, CHILD) if os.name == "nt" else (SESSION,)
# What a client is told about the start. First whether the job depends on the client, then what was tried before: read
# without that, "breakaway: the process is still in a Job Object" was taken for the state of a job that WMI had started.
GOES_ON_TEXT = "the job goes on when the client or this server is closed; improc_cancel_job stops it"
CHILD_TEXT = ("this job could not be started outside the process group of the client: it ends, without an exit "
              "code, if the client that started this server is closed before the job has ended")

# The folders of a conda environment that its activation puts first on the PATH on Windows, in conda's order
CONDA_FOLDERS = ("", r"Library\mingw-w64\bin", r"Library\usr\bin", r"Library\bin", "Scripts", "bin")


def activated_path(python: str) -> dict:
    """{"PATH": ...} as activation makes it, when `python` is the Python of a conda environment on Windows; else {}.

    A client starts everything by its path, and nothing is activated. That is enough for most libraries, but some look for
    others on the PATH at their first use: the libiomp5md.dll of conda-forge, which MKL needs for the first calculation
    with matrices, passes its calls on to libomp.dll. Not found there, the process ends at once with 0xC06D007F. The
    folders must be the first ones: another program can have a library with the same name."""
    folder = os.path.dirname(os.path.abspath(python))
    if os.name != "nt" or not os.path.isdir(os.path.join(folder, "conda-meta")):
        return {}
    first = [os.path.join(folder, part) if part else folder for part in CONDA_FOLDERS]
    known = {os.path.normcase(path) for path in first}
    rest = [path for path in os.environ.get("PATH", "").split(os.pathsep)
            if path and os.path.normcase(path.rstrip("\\")) not in known]
    return {"PATH": os.pathsep.join(first + rest)}


_WMI_SCRIPT = (
    "$e = @(); foreach ($d in [Environment]::GetEnvironmentVariables().GetEnumerator()) "
    "{ if ($d.Key -notlike 'IMPROC_MCP_START_*') { $e += ($d.Key + '=' + $d.Value) } }; "
    "$s = New-CimInstance -ClassName Win32_ProcessStartup -ClientOnly "
    "-Property @{ShowWindow=[uint16]0; EnvironmentVariables=[string[]]$e}; "
    "$r = Invoke-CimMethod -ClassName Win32_Process -MethodName Create -Arguments "
    "@{CommandLine=$env:IMPROC_MCP_START_COMMAND; CurrentDirectory=$env:IMPROC_MCP_START_FOLDER; "
    "ProcessStartupInformation=$s}; "
    "Write-Output ('IMPROC_MCP_STARTED ' + $r.ReturnValue + ' ' + $r.ProcessId)")


def _popen(runner: list, folder: str, **flags) -> subprocess.Popen:
    return subprocess.Popen(runner, cwd=folder, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL, close_fds=True, **flags)


def _in_a_job(handle) -> bool:
    """Is the process in any Job Object? If that cannot be asked, yes: the start is then not trusted."""
    import ctypes
    from ctypes import wintypes
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.IsProcessInJob.argtypes = (wintypes.HANDLE, wintypes.HANDLE, ctypes.POINTER(wintypes.BOOL))
    kernel32.IsProcessInJob.restype = wintypes.BOOL
    result = wintypes.BOOL()
    if not kernel32.IsProcessInJob(int(handle), None, ctypes.byref(result)):
        return True
    return bool(result.value)


def _start_breakaway(runner: list, folder: str) -> None:
    """The breakaway flag gives no error where only some of the nested jobs allow it, so the runner is held
    back until it is seen to be in no job at all."""
    proc = subprocess.Popen(runner + ["--hold"], cwd=folder, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL, close_fds=True,
                            creationflags=subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW
                            | subprocess.CREATE_BREAKAWAY_FROM_JOB)
    try:
        if _in_a_job(proc._handle):
            raise OSError("not possible here (a new process stays in a Job Object)")
        proc.stdin.write(b"go\n")
    finally:
        proc.stdin.close()                 # without "go" the runner ends and has done nothing


def _start_wmi(runner: list, folder: str) -> None:
    """Win32_Process.Create with the environment of this server (a process made by WMI does not inherit it)."""
    shell = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "WindowsPowerShell", "v1.0",
                         "powershell.exe")
    env = dict(os.environ, IMPROC_MCP_START_COMMAND=subprocess.list2cmdline(runner),
               IMPROC_MCP_START_FOLDER=folder)
    run = subprocess.run([shell, "-NoProfile", "-NonInteractive", "-Command", _WMI_SCRIPT], env=env,
                         capture_output=True, text=True, timeout=120, stdin=subprocess.DEVNULL,
                         creationflags=subprocess.CREATE_NO_WINDOW)
    line = next((ln for ln in run.stdout.splitlines() if ln.startswith("IMPROC_MCP_STARTED ")), "")
    given = line.split()[1:2]               # the return value; none when WMI refused the call, for PowerShell then goes on
    if given != ["0"]:
        raise OSError("Win32_Process.Create did not start the process: "
                      + (f"return value {given[0]}" if given else (run.stderr or run.stdout).strip()[-500:]))


def _start_child(runner: list, folder: str) -> None:
    _popen(runner, folder, creationflags=subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW)


def _start_session(runner: list, folder: str) -> None:
    _popen(runner, folder, start_new_session=True)


_START = {BREAKAWAY: _start_breakaway, WMI: _start_wmi, CHILD: _start_child, SESSION: _start_session}


class JobStore:
    """One folder per job under `state_dir`. The folder is the only state: a server that is started again finds
    the jobs of the server before it."""

    def __init__(self, state_dir: str):
        self.state_dir = os.path.abspath(state_dir)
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
        now = dt.datetime.now(dt.timezone.utc)
        while True:             # the time with its microseconds: ids sort in the order in which the jobs were started
            job_id = now.strftime("%Y%m%d-%H%M%S-") + f"{now.microsecond:06x}"
            folder = os.path.join(self.state_dir, job_id)
            try:
                os.makedirs(folder)
                break
            except FileExistsError:
                now += dt.timedelta(microseconds=1)
        job = {"job_id": job_id, "kind": kind, "command": [str(c) for c in command], "started_utc": utc_now(),
               "started_at": now.timestamp(),              # with its fraction: records.written_since
               "env": {"PYTHONUNBUFFERED": "1", "PYTHONUTF8": "1", **activated_path(command[0])}, **details}
        # by file, not by -m: the runner needs nothing but the standard library, and no PYTHONPATH is set that
        # the ImProc command would inherit
        runner = [sys.executable, os.path.join(os.path.dirname(os.path.abspath(__file__)), "_runjob.py"), folder]
        failed = []
        for method in START_METHODS:
            # written before each attempt: the runner reads job.json as soon as it runs
            start = {"method": method, "goes_on_without_the_client": method != CHILD}
            start.update({"warning": CHILD_TEXT} if method == CHILD else {"meaning": GOES_ON_TEXT})
            if failed:
                start["tried_before_and_not_used"] = failed
            write_json_atomic(os.path.join(folder, "job.json"), {**job, "start": start})
            try:
                _START[method](runner, folder)
                break
            except (OSError, subprocess.SubprocessError) as err:
                failed.append(f"{method}: {err}")
        else:
            write_json_atomic(os.path.join(folder, "exit.json"),
                              {"exit_code": None, "ended_utc": utc_now(), "cancelled": False,
                               "error": "the job could not be started: " + "; ".join(failed)})
        return self.get(job_id)

    def get(self, job_id: str, wait: float | None = None) -> dict:
        """The job with its state: running, finished (exit_code is ImProc's), cancelled or lost. `wait`: how long a
        record is asked for again that cannot be opened (see _runjob.patiently)."""
        folder = self.folder(job_id)
        job = _record(os.path.join(folder, "job.json"), wait)
        job.pop("env", None)
        job["console_file"] = os.path.join(folder, "console.txt")
        exit_file = os.path.join(folder, "exit.json")
        if os.path.isfile(exit_file):
            end = _record(exit_file, wait)
            job.update(state=CANCELLED if end.get("cancelled") else FINISHED, exit_code=end.get("exit_code"),
                       ended_utc=end.get("ended_utc"))
            for key in ("error", "heartbeat_problems", "tables_after", "run_log_end", "run_log_mark"):
                if end.get(key) or end.get(key) == 0:
                    job[key] = end[key]
            return job
        beat = os.path.join(folder, "heartbeat")
        reported = os.path.isfile(beat)
        if reported:
            try:                            # the runner's own clock; on a share the file time is the server's
                with open_to_read(beat, encoding="utf8", wait=wait) as fh:
                    last = dt.datetime.fromisoformat(fh.read().strip()).timestamp()
            except (OSError, ValueError):   # the file is empty for a moment while it is written
                last = os.path.getmtime(beat)
            alive = time.time() - last <= HEARTBEAT_MAX_AGE
        else:
            alive = time.time() - os.path.getmtime(os.path.join(folder, "job.json")) <= START_MAX_AGE
            if alive:
                job["note"] = NOT_YET_TEXT
        if alive:
            job.update(state=RUNNING, exit_code=None)
        else:
            job.update(state=LOST, exit_code=None,
                       error=(LOST_TEXT if reported else NEVER_TEXT)
                       + (LOST_FORCED if "--force" in (job.get("command") or []) else LOST_RUN if job.get("kind") in ("catalog", "convert") else LOST_CHECK))
        return job

    def list(self, damaged: list | None = None) -> list:
        """All jobs, newest first. One whose record cannot be read must not stop the work on all others: it is left
        out, and its id is added to `damaged`."""
        names = [name for name in sorted(os.listdir(self.state_dir), reverse=True)
                 if JOB_ID.match(name) and os.path.isfile(os.path.join(self.state_dir, name, "job.json"))]
        out = []
        for name, job in in_rounds(lambda name: self.get(name, wait=0), names, (JobError, OSError)).items():
            if isinstance(job, dict):
                out.append(job)
            elif damaged is not None:
                damaged.append(name)
        return out

    def cancel(self, job_id: str) -> dict:
        folder = self.folder(job_id)
        # also for a job shown as lost: its command may go on, and only the reports of it be missing
        if self.get(job_id)["state"] in (RUNNING, LOST):
            with open(os.path.join(folder, "cancel"), "w", encoding="utf8") as fh:
                fh.write(utc_now())
        return self.get(job_id)

    def console_lines(self, job_id: str, text: str) -> list:
        """Every line of the whole console output of a job that holds a text."""
        with open_to_read(os.path.join(self.folder(job_id), "console.txt"), encoding="utf8", errors="replace") as fh:
            return [line.rstrip() for line in fh if text in line]

    def console_tail(self, job_id: str, lines: int) -> list:
        return read_tail(os.path.join(self.folder(job_id), "console.txt"), lines)
