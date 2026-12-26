# SPDX-License-Identifier: Apache-2.0
"""
What the server does, as plain functions (server.py puts them behind the Model Context Protocol).

Rules kept here:
  * ImProc is run through its documented command line, in a process of its own. Its outputs and records are
    therefore exactly those of ImProc, and its exit code is given back unchanged.
  * "ok" is true only for exit code 0.
  * A series is called verified only when its own <base>.conversion.json holds status "ok".
  * Every path a tool is given, and every path in a configuration it is given, must lie inside the configured
    root folders.
"""
from __future__ import annotations

import copy
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import time

import yaml

from . import IMPROC_VERSIONS, __version__, records
from ._runjob import (LOCK_NAME, close_lock, lock_text, log_mark, open_to_read, patiently, table_stamps,
                      take_lock)
from .jobs import CANCELLED, FINISHED, LOST, RUNNING, JobError, JobStore, activated_path, read_tail
from .roots import OutsideRoots, Roots

MAX_WAIT = 50.0            # seconds one tool call waits for a job at most; clients time a call out near one minute
MAX_ROWS = 500
MAX_JOBS = 50                # jobs in one list: each has several paths
REPORT_STEP = ("summary.json and conversion_log.csv are written by the report step, which has not run for this "
               "configuration (the default steps are catalog,convert). Run improc_convert with "
               "steps that include report, or read what=series_status, which needs only the conversion records")

PIPELINE_CODES = {
    0: "every requested step ran and no item failed",
    1: "at least one item failed, or nothing was selected, or the run was stopped by an error; see console and "
       "run.log. A source file that is incomplete is refused as a whole and its series count as failed here. A "
       "catalogue that finds no image series ends with this code too, and so does a run of which only a manifest could "
       "not be written (console: 'manifest for ... not written': its new files are then in no manifest)",
    2: "wrong command line or configuration, or the run could not start (for example no Java or Bio-Formats in "
       "ImProc's environment, or work_dir not writable); nothing was run",
    130: "the run was stopped from outside (Ctrl+C or a signal); failed. The series in work and those behind them were not "
         "converted, and no record says so: start the same steps again, with force if this run had it",
}
VERIFY_OUTPUT_CODES = {
    0: "every data file listed in the manifests (images, tables, metadata) has the recorded SHA-256, and no listed "
       "file is missing. A changed run record (a conversion.json or verify.json, a log, run_config.used.yaml, "
       "source_hashes.csv) does not change this code: the console names it in a line that begins with 'changed'",
    1: "at least one listed file differs or is missing. For a missing file that a later run replaced, the "
       "console line says where it was moved to (a folder _superseded)",
    2: "nothing was checked (wrong command line, no manifest found, or the target does not exist), or not everything: "
       "a manifest lists no file, or a manifest or a listed file could not be read (the console says which) and the check "
       "ended there. A file named CHANGED or MISSING above that line is a result; nothing is known about the others",
}
VERIFY_SERIES_CODES = {
    0: "the OME-TIFF holds the pixel planes and the compared metadata of the source series: verified",
    1: "not verified: the console names each check that failed in a line that begins with FAIL. That can be the pixels "
       "or only metadata, for example channel names or the pixel size; without such a line the manifest of the check "
       "could not be written",
    2: "nothing was verified: a file that cannot be read (also an OME-TIFF that is cut very short), a series that is not "
       "there, an output folder or a layout that ImProc refuses, or no Java or Bio-Formats in ImProc's environment (the "
       "console says which)",
}
QA_CODES = {
    0: "every series in scope was converted and analysed. A series that the catalogue holds back or leaves out is not in "
       "scope (improc_read_records what=overview names them). ImProc 1.3.1 reads only the status in the records: it does not "
       "see that an OME-TIFF or a figure is gone, or that the analysis is of an earlier image (ImProc 1.4.0 ends with code 1 "
       "then)",
    1: "not shown to be complete: at least one series in scope was not converted or not analysed, or its analysis is not "
       "complete or (ImProc 1.4.0) not of the present image (reports/qa_series_status.csv, columns conversion and analysis, "
       "says which: improc_read_records what=report_table; for an analysis run the step analyse again); or the scope is empty; "
       "or a table of the run is not there; or, with ImProc 1.4.0, only the manifest of this check could not be written "
       "(console: 'manifest for ... not written'). If a table is not there, the console says NOT VERIFIED and that nothing "
       "was checked: the check needs the steps render and analyse, which are not among the default steps of improc_convert",
    2: "wrong command line, or work_dir inside the code folder; nothing was checked",
}
CHECK_SOURCES_CODES = {
    0: "no vendor file was found to be incomplete. Files counted as 'not checked', 'ends in zeros' or 'not closed' "
       "do not change this code: read the counts in the console lines. 'not checked' says nothing about a file: "
       "ImProc knows the structure of .oib, .oir and .oif files (ImProc 1.3.1 also of .ims files), and of a .vsi without "
       ".ets files, not at all (it looks for zeros at their end only), or not that of this file",
    1: "at least one vendor file is incomplete or could not be read, or a folder could not be listed (a line 'ERROR a "
       "folder could not be listed': the files below it were not looked at), or no vendor file was found",
    2: "wrong command line, or a path that was not found; nothing was checked",
}
CODES = {"check_sources": CHECK_SOURCES_CODES, "catalog": PIPELINE_CODES, "convert": PIPELINE_CODES,
         "verify_output": VERIFY_OUTPUT_CODES, "verify_series": VERIFY_SERIES_CODES, "qa": QA_CODES}
PIPELINE_KINDS = ("catalog", "convert")
# How the line begins with which a check of ImProc gives its result (1.3.1 and 1.4.0). Without it exit code 1 is not the code of the
# check: it is also that of Python and Java for an error, and on Windows that of a process stopped from outside
RESULT_LINES = {"verify_output": "verify: ", "check_sources": "check_sources: ", "qa": ("qa_full_run: ", '{"scope"'),
                "verify_series": ("VERIFIED: ", "NOT VERIFIED: ")}
NO_RESULT = ("the command stopped before its end, with an error of Python or Java or from outside (see console_tail): "
             "this is not a result, and nothing is known about a file that no line before names. improc_environment "
             "says which version of ImProc is installed")
READ_ERROR = ("not verified: the check stopped before its end (the last lines of console_tail say why, if there was an "
              "error), so the OME-TIFF was not shown to be equal to its source. An OME-TIFF that is damaged or cut short "
              "ends the check in this way; so can the source file, too little Java heap (jvm_heap) or an output folder "
              "that cannot be written. improc_verify_output compares the OME-TIFF with its manifest")
NOT_LISTED = (". NOT CHECKED: {n} OME-TIFF(s) that no manifest in this folder lists (see ome_tiffs_not_checked), for example of a "
              "run that was stopped before it wrote its manifest, of another program, or listed in the manifest of a folder above "
              "this one. This check says nothing about them; improc_verify_series compares one of them with its source")
CUT_LINE = "the source file is incomplete"        # in the line of the log about such a file, refused or converted all the same
SUSPECT_LINE = "the source file may be incomplete"   # refused: convert.on_suspect_source: refuse (ImProc 1.4.0)
NOT_READ = "{name} could not be read just now: {err}. Another program can have it for itself for a while: ask again"
NO_CONSOLE = ("exit code 1 is the code of a check that found something, and also of one that stopped before its end. The console "
              "output, which tells the two apart, could not be read (see console_note): ask again before anything is said "
              "about the files")
NOT_LOOKED_FOR = (". It is not known whether this folder holds OME-TIFFs that no manifest lists: a manifest could not be read "
                  "(see ome_tiffs_not_checked)")
NO_LOG_LINES = ("no line of run.log is known to be of this job: the file cannot be read, it was removed or replaced since, or "
                "the job wrote none")
MEANWHILE = (". Job {job} was at work on this folder during the check: a file that it replaced counts as CHANGED or MISSING "
             "until it has ended and has written its manifests, and its new files are in no manifest yet. That is no "
             "damage: check again when the job has ended")
STOPPED_THERE = (". A run in this folder was stopped before its end, or goes on (see console_notes): files that it made again "
                 "count as CHANGED or MISSING, and that is no damage. Run the same steps to their end, with force if that run "
                 "had it, then check again")
STOPPED_JOB = (". Job {job}, a run with force on this folder, did not come to its end: with ImProc 1.3.1 a file that it had "
               "made again can count as CHANGED here, or as MISSING. That is no damage, but this check cannot tell it from "
               "damage. Run the same steps with force to their end, then check again")
# Exit codes with which Windows ends a process for a fault, those to be expected of Python, Java and their libraries
WINDOWS_FAULTS = {
    0xC0000005: "access violation",
    0xC0000017: "out of memory",
    0xC00000FD: "stack overflow",
    0xC0000135: "a library was not found at the start",
    0xC0000139: "a function was not found in a library at the start",
    0xC0000142: "a library could not be started",
    0xC0000374: "damaged heap",
    0xC0000409: "a library stopped the process for an error in it",
    0xC06D007E: "a library was not found when it was needed first",
    0xC06D007F: "a function was not found in a library when it was needed first",
    0xE06D7363: "an error in a C++ library that nothing caught",
}
# What Java says before it ends the process; on Windows that is then exit code 1, which is also ImProc's for a failed item
JAVA_CRASHED = ("A fatal error has been detected by the Java Runtime Environment",
                "There is insufficient memory for the Java Runtime Environment to continue")
JAVA_ENDED = ("CRASHED: Java ended the process, for an error in it or because the memory ran out, not ImProc (exit code 1; see "
              "console_tail)")
NO_REASON = ("the process ended with exit code 1, and ImProc gave no reason for it: most likely it was stopped from outside, on "
             "Windows for example with the Task Manager or taskkill")
# ImProc stopped itself, and then writes its manifests without a line about them
OWN_ERROR = "FATAL: run stopped by an exception"
OWN_STOP = "catalog stopped: "
# ImProc 1.4.0 refuses some runs before it does anything: why, and what to do, stands in this line and not in its last one
STOP_LINE = re.compile(r"(\[[^]]*\] )?(STOPPED: .*)")
WINDOWS_STOPS = {0xC000013A: "Ctrl+C, or its console was closed", 0x40010004: "for example at the end of the Windows session"}
RUN_ENDED = (". The run counts as failed{manifest}. A series whose record says ok is converted and verified all "
             "the same. What to do: the last lines of console_tail and run_log_tail say how far the run came; call "
             "improc_environment, which tries a calculation in the same way; when the cause is gone, start the same steps "
             "again{force}")
NO_END = ". It ended before it had written its manifests"
NO_MANIFEST = (": no manifest lists what it made, so improc_verify_output does not check it (exit code 2 when it finds no other "
               "manifest in the output folder)")
OLD_MANIFEST = (": those in the output folder are of earlier runs and do not list what this run made, so improc_verify_output "
                "can give a file that it replaced as CHANGED or MISSING")
EARLIER_RUN = "(of a run that was stopped"              # in a line about a manifest: see _wrote_manifests
CHECK_ENDED = (". This is not a result: run the check again. Nothing is known about a file that no line of console_tail names, "
               "unless the last line gives the counts or the verdict of the whole check. improc_environment tries a calculation "
               "in the same way as a check runs")
# A line of ImProc's console that warns: "WARNING ...", behind the time and the number of the file, or behind another sentence
WARNS = re.compile(r"(\[[^]]*\] )*(improc: )?WARNING\b|.*\. WARNING: ")
STEP_WARNS = re.compile(r"(\[[^]]*\] )*WARNING( [a-z]+)?: ")                  # of a whole step, not of one file or series
HEAP_MAY_FAIL = "Series of this file may fail with java.lang.OutOfMemoryError"      # none did, if the exit code is 0
# lines about a source file; not said again in exit_code_meaning when source_check names the file
IN_THE_RECORDS = ("Compare the file with the one that the microscope saved", "It is converted all the same")
# Each reason for which plain_success is false beside exit code 0 stands in exit_code_meaning behind this mark, with its key.
# What stands there without the mark is read as if it were no reason
NOT_PLAIN = ". NOT A PLAIN SUCCESS: "
WARNED = (NOT_PLAIN + "ImProc gave {n} warning(s), which the exit code does not count (see warnings{others}): images, "
          "figures or tables of this run or of an earlier one can be wrong or not there. Pass on what the lines say, and "
          "what to do about it")
OTHER_LINES = ("; of its {total} lines the others are told under source_check, or say that the Java heap can run out, which did "
               "not happen")
CUT_MARK = " [...] "
CUT_LINES = ("a line with [...] is shortened, and names are missing in it: improc_read_records what=run_log, name=WARNING gives "
             "the whole lines")
# render and analyse make nothing of a series without a verified OME-TIFF, and their exit code does not count it. How
# ImProc 1.3.1 and 1.4.0 say so:
LEFT_OUT = ("NOT rendered because their conversion is not verified", "render: no projection for ", "render: no PNG of ",
            ": not-verified (conversion status ")
NOTHING_MADE = (NOT_PLAIN + "{which}: there is no current PNG, figure or table of them, and the exit code does not "
                "say so")
OF_ANOTHER_FILE = (". A PNG, figure or table under the name of a series with status RECORD_OF_ANOTHER_SOURCE can show "
                   "the other source file, and is not to be taken for this series (see record_source in improc_read_records "
                   "what=series_status)")
LEFT_OUT_UNKNOWN = NOT_PLAIN + "what the catalogue left out is not known: a table cannot be read (see not_taken_in_unknown)"
# what source_check names beside exit code 0 when no run converted it, for example of an earlier run
CHECK_REASONS = {"incomplete": "{n} source file(s) were incomplete when a run with convert checked them",
                 "refused_suspect": "{n} source file(s) were refused because they may be incomplete",
                 "unknown": "the result of ImProc's check of the source files cannot be read"}
# the command did not come to its files: Python or Java did not start, or a part of ImProc is missing
NOT_STARTED = re.compile(r"Fatal Python error|Error occurred during initialization of VM|.*: No module named |"
                         r"(ImportError|ModuleNotFoundError|SyntaxError)\b")
FORCED_TEXT = (" This was a run with force: a series it had not finished keeps the output and record that it had before. "
               "If that record says ok, a run without force takes the series as done: start it again with force to replace "
               "it. Series without such a record are converted by any next run")

PLACEHOLDERS = (            # (key, pattern of the line in ImProc's template, group 1 = text before the value)
    ("sources", re.compile(r"^(\s+-\s+)'<data-root>'\s*$", re.M)),
    ("output_root", re.compile(r"^(output_root:\s+)'<output-root>'\s*$", re.M)),
    ("work_dir", re.compile(r"^(work_dir:\s+)'<output-root>/_pipeline'\s*$", re.M)),
    ("config_dir", re.compile(r"^(config_dir:\s+)'<folder for sessions\.csv>'\s*$", re.M)),
    ("timezone", re.compile(r"^(timezone:\s+)'<iana-time-zone>'\s*$", re.M)),
)

PROBE = r"""
import json, sys
out = {"python": sys.version.split()[0], "executable": sys.executable, "prefix": sys.prefix}
try:
    import improc
    out["improc_version"] = str(improc.__version__)
except Exception as err:
    out["improc_version"] = None
    out["improc_error"] = repr(err)
for key, name in (("bioformats_jar", "find_bioformats_jar"), ("jvm", "find_jvm")):
    try:
        from lmproc import bf
        out[key] = str(getattr(bf, name)())
    except Exception as err:
        out[key] = None
        out[key + "_error"] = str(err) or repr(err)
print("IMPROC_MCP_PROBE " + json.dumps(out))
"""

# a solution of equations and a product of matrices: what the fits of ImProc and every figure of matplotlib need. Ends with 97
# for a wrong result (OpenMP ends a process with 3); the process crashes when NumPy does not find the libraries that it
# calculates with
CALCULATION = """
import sys
import numpy
matrix = numpy.arange(4096.0).reshape(64, 64) + 4096 * numpy.eye(64)
ones = numpy.linalg.solve(matrix, matrix @ numpy.ones(64))
sys.exit(0 if abs(ones - 1).max() < 1e-6 else 97)
"""

# ends with 3 when this Python does not know the time zone; without any time zone data (Windows without the package
# tzdata) nothing can be said about the name, and it is left to ImProc
HAS_ZONE = """
import sys, zoneinfo
try:
    zoneinfo.ZoneInfo(sys.argv[1])
except Exception:
    sys.exit(3 if zoneinfo.available_timezones() else 0)
"""

# ends with 3 when this Python has no ImProc; imports nothing of it
HAS_IMPROC = ("import importlib.util as u, sys; "
              "sys.exit(3 if None in (u.find_spec('improc'), u.find_spec('lmproc')) else 0)")


class Refused(Exception):
    """The server does not do what was asked (the reason is the message)."""


def size(path: str):
    """Bytes of a file, None when it is gone or cannot be looked at."""
    try:
        return os.path.getsize(path)
    except OSError:
        return None


def lies_in(one, other) -> bool:
    """Whether a folder is the other one or lies inside it."""
    if not one or not other:
        return False
    keys = [os.path.normcase(os.path.realpath(p)) for p in (one, other)]
    try:
        return os.path.commonpath(keys) == keys[1]
    except ValueError:                           # on different drives
        return False


def overlap(one, other) -> bool:
    """Whether one of two folders is the other one or lies inside it."""
    return lies_in(one, other) or lies_in(other, one)


def ran_nothing(job: dict) -> bool:
    """Whether a job that has ended had changed nothing: ImProc refused to start, or its command was never started."""
    return job["state"] == FINISHED and (job["exit_code"] == 2 or any(
        text in job.get("error", "") for text in ("nothing was run", "could not be started")))


def selected(entries: list, command: list) -> list:
    """The series that a run took by --match, --match-base and --limit, chosen as ImProc does (select_todo in lmproc/cli.py)."""
    value = {name: command[command.index(name) + 1] for name in ("--match", "--match-base", "--limit") if name in command}
    for name, key in (("--match", "source"), ("--match-base", "out_base")):
        if name in value:
            entries = [e for e in entries if re.search(value[name], e[key] or "", re.I)]
    return entries[:int(value.get("--limit", 0)) or None]                    # 0 = no limit


def middle_out(text: str, most: int = 1500) -> str:
    """A long line without its middle: the names stand there, and what to do about them at the end."""
    return text if len(text) <= most else text[:most // 2] + CUT_MARK + text[-(most // 2):]


def meaning(kind: str, code) -> str:
    if code is None:
        return "no exit code was recorded"
    return CODES.get(kind, {}).get(code) or (
        f"{code} is not an exit code that ImProc documents for this command: the process ended in another way (stopped from "
        "outside, or an error outside ImProc); failed")


def how_it_ended(code) -> str | None:
    """How a process ended that the operating system ended, by its exit code; None for a code that a program gives itself.
    A negative code is a signal (Linux, macOS); Java ends the process of ImProc 1.3.1 with 129 or 143 for SIGHUP or SIGTERM."""
    if not isinstance(code, int):
        return None
    if code < 0 or code in (129, 143) and os.name != "nt":
        number = -code if code < 0 else code - 128
        try:
            name = signal.Signals(number).name
        except ValueError:
            name = f"signal {number}"
        if name in ("SIGHUP", "SIGINT", "SIGQUIT", "SIGTERM"):
            return f"STOPPED FROM OUTSIDE: the process was ended by {name} (exit code {code})"
        if name == "SIGKILL":
            return (f"KILLED: the process was ended by SIGKILL (exit code {code}), by hand or by the system, for example because "
                    "the memory ran out")
        return f"CRASHED: the process was ended by {name} (exit code {code}), not by ImProc"
    if code in WINDOWS_STOPS:
        return f"STOPPED FROM OUTSIDE: Windows ended the process ({WINDOWS_STOPS[code]}; exit code {code} = 0x{code:08X})"
    if 0x80000000 <= code < 0xF0000000:                # above: small negative numbers that a program can give itself
        fault = WINDOWS_FAULTS.get(code)
        return (f"CRASHED: Windows ended the process, not ImProc (exit code {code} = 0x{code:08X}"
                + (f": {fault})" if fault else ")"))
    return None


def manifest_stamps(*folders) -> dict:
    """Time and size of the manifest that ImProc writes into each of these folders at the end of a run; see table_stamps."""
    out = {}
    for folder in folders:
        try:
            st = os.stat(os.path.join(folder, "improc_manifest.json"))
            out[folder] = f"{st.st_mtime_ns} {st.st_size}"
        except OSError:
            out[folder] = None
    return out


class Api:
    def __init__(self, roots: Roots, state_dir: str, python: str | None = None):
        self.roots = roots
        self.jobs = JobStore(state_dir)
        self.python = python or sys.executable
        if os.path.dirname(self.python):         # jobs run in a folder of their own: a relative path would not do
            self.python = os.path.abspath(self.python)
        else:                                    # a bare name: Windows would look beside this server's Python first
            beside = os.path.dirname(sys.executable) if os.name == "nt" else ""       # and would find it there
            self.python = shutil.which(self.python) or beside and shutil.which(self.python, path=beside) or self.python

    # ------------------------------------------------------------------ helpers
    def _config(self, config_file: str) -> tuple:
        """(path, configuration) of a run configuration; refuses one that reaches outside the roots."""
        path = self.roots.inside(config_file, "config_file")
        if not os.path.isfile(path):
            raise Refused(f"config_file {path} does not exist")
        cfg = records.load_config(path)
        for what, value in records.config_paths(cfg, path):
            if not isinstance(value, str) or not value.strip():
                raise Refused(f"{what} in {path} is not set")
            if value.lstrip().startswith("<"):
                raise Refused(f"{what} in {path} is still the placeholder {value!r}")
            self.roots.inside(value, f"{what} in {path}")
        return path, cfg

    def _work_dir(self, config_file: str) -> str:
        return os.path.abspath(self._config(config_file)[1]["work_dir"])

    def _ask_python(self, *args, timeout: float) -> subprocess.CompletedProcess:
        """Run the chosen Python for a question. Not in the folder this server was started in: that can hold an
        `improc` folder (a clone of ImProc) which Python would then find here and not in the jobs."""
        return subprocess.run([self.python, *args], capture_output=True, text=True, timeout=timeout,
                              stdin=subprocess.DEVNULL, encoding="utf8", errors="replace", cwd=self.jobs.state_dir,
                              # as the jobs: a path can hold any letter
                              env=dict(os.environ, PYTHONUTF8="1", **activated_path(self.python)))

    def _needs_improc(self) -> None:
        """Refuse a run when the chosen Python has no ImProc. Python itself then ends `-m improc verify` with exit
        code 1, which is also ImProc's code for a file that differs: it must not be read as a result. Asked before
        every start, for ImProc can be removed while this server runs."""
        try:
            run = self._ask_python("-c", HAS_IMPROC, timeout=20)
        except (OSError, subprocess.TimeoutExpired):
            return                   # not started, or slow: the job then says what happened
        if run.returncode == 3:
            raise Refused(f"ImProc is not installed for {self.python}; nothing was run or checked. Install ImProc "
                          f"{' or '.join(IMPROC_VERSIONS)} with its conda environment, and name the Python of that environment in "
                          "IMPROC_MCP_PYTHON (or --python) if the server runs in another one")
        if run.returncode != 0:
            raise Refused(f"{self.python} does not work (exit code {run.returncode}); nothing was run or checked: "
                          f"{(run.stderr or run.stdout).strip()[-1000:]}")

    def _jobs_on(self, work_dir: str) -> list:
        """The jobs of this server that catalogue or convert into a work_dir, or check it; newest first."""
        key = os.path.normcase(os.path.realpath(work_dir))
        return [j for j in self.jobs.list()
                if j.get("work_dir") and os.path.normcase(os.path.realpath(j["work_dir"])) == key]

    def _later_run(self, job: dict) -> str | None:
        """The newest run on the same work_dir that was started after this one and was not refused."""
        return next((j["job_id"] for j in self._jobs_on(job["work_dir"])
                     if j["job_id"] > job["job_id"] and j["kind"] in PIPELINE_KINDS and not ran_nothing(j)), None)

    def _start(self, kind: str, command: list, wait_seconds: float, work_dir: str | None = None, **details):
        begun = time.monotonic()
        self._needs_improc()
        if work_dir:
            for job in self._jobs_on(work_dir):
                if job["state"] == RUNNING:
                    raise Refused(f"job {job['job_id']} ({job['kind']}) is still running on work_dir {work_dir}; "
                                  "wait for it, or cancel it")
            # the process that runs a command holds this lock for as long as the command runs; it also covers
            # a job this server shows as lost while its command goes on
            lock_file = os.path.join(work_dir, LOCK_NAME)
            if os.path.isfile(lock_file):
                lock = take_lock(lock_file)
                if lock is None:
                    raise Refused(f"a run is still going on in work_dir {work_dir} "
                                  f"({lock_text(lock_file) or 'no details'}); wait for it, or cancel it")
                close_lock(lock)
            details.update(work_dir=work_dir, lock_file=lock_file)
            if kind in PIPELINE_KINDS:
                log = os.path.join(work_dir, "run.log")
                details.update(run_log=log, run_log_offset=os.path.getsize(log) if os.path.isfile(log) else 0,
                               tables_before=table_stamps(work_dir),
                               manifests_before=manifest_stamps(work_dir, details["output_root"]))
        job = self.jobs.start(kind, command, details)
        # the checks above are part of the time that the client waits
        return self.job_result(job["job_id"], wait_seconds=float(wait_seconds) - (time.monotonic() - begun))

    def _describe(self, job: dict, tail_lines: int) -> dict:
        """What a client is told about a job: its state and exit code as they are, what the code means, the last
        lines of its output and, for a run, what the records and tables of ImProc say about it."""
        out = {k: v for k, v in job.items() if k not in ("tables_before", "tables_after", "manifests_before", "run_log_end",
                                                         "run_log_mark")}
        kind, state, code = job["kind"], job["state"], job.get("exit_code")
        forced = "--force" in (job.get("command") or [])
        out["ok"] = state == FINISHED and code == 0
        if state != RUNNING and not job.get("command_still_runs") and isinstance(job.get("start"), dict):
            # nothing goes on any more: only how the job was started, and why a lost one can have ended with the client
            out["start"] = {k: v for k, v in job["start"].items()
                            if k in ("method", "tried_before_and_not_used") or k == "warning" and state == LOST}
        if state == RUNNING:
            out["exit_code_meaning"] = ("no result yet: the job has not reported (see note)" if job.get("note") else
                                        "still running: no result yet")
        elif state == FINISHED:
            how = how_it_ended(code)
            out["exit_code_meaning"] = (job.get("error", "") if code is None else meaning(kind, code) if not how else
                                        how + (self._after_a_crash(job, forced) if kind in PIPELINE_KINDS else CHECK_ENDED))
        elif state == CANCELLED:
            out["exit_code_meaning"] = "cancelled on request; failed." + (
                " This is not a result: nothing is known from it" if kind != "convert" else FORCED_TEXT if forced else
                " Series that were in work count as failed and are converted again by the next run")
        else:
            out["exit_code_meaning"] = job.get("error", "") + (
                FORCED_TEXT if forced and not job.get("command_still_runs") else "")
        # a file of lines that stays closed must not take away what is known of the job
        try:
            console = self.jobs.console_tail(job["job_id"], 400)
        except OSError as err:
            console, out["console_note"] = None, NOT_READ.format(name="console.txt", err=err)
        if state == FINISHED and code == 1 and kind in RESULT_LINES:       # a run logs its errors itself and goes on
            if console is None:
                out["exit_code_meaning"] = NO_CONSOLE
            elif not any(line.startswith(RESULT_LINES[kind]) for line in console):
                out["exit_code_meaning"] = (READ_ERROR if kind == "verify_series" and not any(
                    NOT_STARTED.match(line) for line in console) else NO_RESULT)
        if kind == "verify_output" and state == FINISHED:
            busy = code in (0, 1) and self._what_was_not_checked(job, out)
            notes = [middle_out(line) for line in console or () if line.startswith(("NOTE: ", "NOT CHECKED: "))]
            if notes:                                      # ImProc 1.4.0
                out["console_notes"] = notes[:20]
            if code in (0, 1) and not busy:
                stopped = self._stopped_run(job) if code == 1 else None          # ImProc 1.3.1 does not say so
                if any(line.startswith("NOTE: a run in") for line in notes):
                    out["exit_code_meaning"] += STOPPED_THERE
                elif stopped:
                    out["exit_code_meaning"] += STOPPED_JOB.format(job=stopped)
        out["console_tail"] = (console or [])[-tail_lines:] if tail_lines else []
        if job.get("run_log"):
            begin, end = self._place_in_log(job)
            try:
                out["run_log_tail"] = read_tail(job["run_log"], tail_lines, start=begin or 0, end=end)
            except OSError as err:
                out.update(run_log_tail=[], run_log_note=NOT_READ.format(name="run.log", err=err))
            else:
                if begin is None or (state != RUNNING and tail_lines > 0 and not out["run_log_tail"]
                                     and not ran_nothing(job)):
                    out["run_log_note"] = NO_LOG_LINES + (". console_tail has the lines that the job printed"
                                                          if out["console_tail"] else "")
        if kind in PIPELINE_KINDS and state == FINISHED and code == 1:
            why = [line[line.index("exit code 1: "):] for line in self._said(job, "exit code 1: ") or ()]
            if why:
                stop = [found[2] for found in map(STOP_LINE.match, self._said(job, "STOPPED: ") or ()) if found]
                out["exit_code_meaning"] += ". ImProc says: " + "; ".join(middle_out(line) for line in stop[-1:] + why[-2:])
            elif self._no_reason(job):
                out["exit_code_meaning"] = self._no_reason(job) + self._after_a_crash(job, forced)
        if kind in PIPELINE_KINDS and job.get("work_dir"):
            # a later run can start, or write its tables, while the records and tables are read: once more then, which finds
            # that run. None writes them so often that five times are not enough
            for _ in range(5):
                found, now, later = copy.deepcopy(out), table_stamps(job["work_dir"]), self._later_run(job)
                self._describe_run(job, found, forced, now, later)
                if table_stamps(job["work_dir"]) == now and self._later_run(job) == later:
                    break
            out = found
        if kind in PIPELINE_KINDS:
            self._what_improc_warned_of(job, out)
        return records.shorten(out)

    def _no_reason(self, job: dict) -> str | None:
        """What to say of a run that ended with exit code 1 although ImProc does not say why, as it does for each end of its
        own ("exit code 1: ...", or that an exception stopped it): Java ended the process, or somebody did. The words of Java
        alone do not tell: they can be of a worker process of --jobs, and the run went on."""
        said = self._said(job, "") if job.get("exit_code") == 1 else None
        if not said or any("exit code 1: " in line or OWN_ERROR in line for line in said):
            return None
        if any(text in line for line in said for text in JAVA_CRASHED):
            return JAVA_ENDED
        # an error of Python, or Java or a part of ImProc that did not start: the last lines say so
        return None if any(line.startswith("Traceback (") or NOT_STARTED.match(line) for line in said) else NO_REASON

    def _wrote_manifests(self, job: dict) -> bool | None:
        """Whether a run wrote its manifests, by its own console lines: a process can also crash after its last file. At its
        start ImProc 1.4.0 writes those of an earlier run that was stopped, which are not meant. None: not known."""
        said = self._said(job, "provenance manifest: ")
        if said is None:
            return None
        return any(line.startswith("provenance manifest: ") and EARLIER_RUN not in line for line in said
                   ) or bool(self._said(job, OWN_ERROR) or self._said(job, OWN_STOP))

    def _after_a_crash(self, job: dict, forced: bool) -> str:
        """What is to be said of a run that the operating system ended."""
        manifest, before = "", job.get("manifests_before")
        if self._wrote_manifests(job) is False:
            manifest = NO_END
            if before and before == manifest_stamps(*before):      # the folders are as they were: the check finds what it did
                manifest += OLD_MANIFEST if any(stamp and lies_in(folder, job.get("output_root"))
                                                for folder, stamp in before.items()) else NO_MANIFEST
        return RUN_ENDED.format(manifest=manifest, force=", with force as this run" if forced else "") + (
            "." + FORCED_TEXT if forced else "")

    def _said(self, job: dict, text: str) -> list | None:
        """The lines with a text in the console output of a job; None when it cannot be read just now, or is not there."""
        try:
            return self.jobs.console_lines(job["job_id"], text)
        except OSError:
            return None

    def _what_improc_warned_of(self, job: dict, out: dict) -> None:
        """Add the WARNING lines of a run. ImProc's exit code does not count them, also not one that says that images of an
        earlier version are wrong. The lines are of this job and stay true after a later one."""
        said = self._said(job, "WARNING")
        if said is None and out.get("plain_success"):
            out["plain_success"] = None                                  # a warning can stand in the lines (console_note)
        said = [line for line in said or () if WARNS.match(line)]
        if not said:
            return
        said.sort(key=lambda line: not STEP_WARNS.match(line))          # those of a whole step first
        out["warnings"] = {"lines_total": len(said), "lines": [middle_out(line) for line in said[:20]]}
        if any(CUT_MARK in line for line in out["warnings"]["lines"]):
            out["warnings"]["note"] = CUT_LINES
        total, said = len(said), [line for line in said if HEAP_MAY_FAIL not in line]
        if not out["ok"] or not said:
            return
        if out["plain_success"] is None and "not_taken_in_unknown" in out:       # no reason as long as the value was null
            out["exit_code_meaning"] += LEFT_OUT_UNKNOWN
        out["plain_success"] = False
        if "later_run" not in out:           # what source_check says already of a file or series is not said again
            check = out.get("source_check", {})
            parts = [(check.get(part, {}), key) for part in ("to_look_at", "converted_with_a_warning")
                     for key in ("series_ok", "source_files")]
            named = [e.get("source") or e.get("path") for part, key in parts for e in part.get(key, ())]
            more = any(part.get(key + "_total", 0) > len(part.get(key, ())) for part, key in parts)       # not all are named
            told = [e["record_warning"] for e in parts[2][0].get("series_ok", ())]
            said = [line for line in said if not any(text in line for text in told)
                    and not (any(text in line for text in IN_THE_RECORDS)
                             and (more or any(f"WARNING {path}: " in line for path in named)))]
        if said:
            others = OTHER_LINES.format(total=total) if len(said) < total else ""
            out["exit_code_meaning"] += WARNED.format(n=len(said), others=others)

    def _place_in_log(self, job: dict) -> tuple:
        """Where the lines of a job in run.log begin and end (None: at the end of the file); (None, 0) when the file is
        not the one that the job wrote to."""
        begin, end = job.get("run_log_offset", 0), job.get("run_log_end")
        if end is None and job["state"] != RUNNING:        # it did not report its end: the lines up to the next run
            end = min((j["run_log_offset"] for j in self._jobs_on(job["work_dir"])
                       if j["job_id"] > job["job_id"] and "run_log_offset" in j), default=None)
            if end is not None and end < begin:
                return None, 0
        elif end and job.get("run_log_mark"):
            try:
                same = os.path.getsize(job["run_log"]) >= end and log_mark(job["run_log"], end) == job["run_log_mark"]
            except OSError:
                same = False
            if not same:
                return None, 0
        return begin, end

    def _what_was_not_checked(self, job: dict, out: dict) -> bool:
        """Add to the answer about `improc verify` what its exit code does not say: that a run was at work on the folder
        meanwhile (True), or that OME-TIFFs lie there which no manifest lists."""
        target, begun, ended = job.get("target") or "", job.get("started_utc") or "", job.get("ended_utc") or ""
        for j in self.jobs.list():
            if j["kind"] in PIPELINE_KINDS and not ran_nothing(j) and (
                    overlap(target, j.get("output_root")) or overlap(target, j.get("work_dir"))):
                # whole seconds: a run that ended in the second in which the check began was over by then, and one that
                # was started in the second in which the check ended had replaced nothing yet
                if (j.get("started_utc") or "") < ended and (
                        self._at_work(j) or (j.get("ended_utc") or "") > begun):
                    out["exit_code_meaning"] += MEANWHILE.format(job=j["job_id"])
                    return True
        if os.path.isdir(target):
            try:
                loose = records.in_no_manifest(target, self.roots)
            except (records.RecordError, OSError, AttributeError, KeyError, TypeError, ValueError) as err:
                # refused, damaged, or not as ImProc writes it
                out["ome_tiffs_not_checked"] = {"unknown": f"{type(err).__name__}: {err}"}
                out["exit_code_meaning"] += NOT_LOOKED_FOR
                return False
            if loose:
                out["ome_tiffs_not_checked"] = {"files_total": len(loose), "files": loose[:20]}
                out["exit_code_meaning"] += NOT_LISTED.format(n=len(loose))
        return False

    def _stopped_run(self, check: dict) -> str | None:
        """The last run with force before a check, if it was stopped or crashed before it wrote its manifests. It may have
        replaced files of the checked folder which the manifests still list as they were: a later run without force keeps
        those files and does not list them again. ImProc 1.4.0 lists them at the start of the next run, whatever becomes of
        that run, and says so: then None, because a file that differs is explained by nothing."""
        target = check.get("target")
        for j in self.jobs.list():                                 # the newest first
            if j["job_id"] >= check["job_id"] or j["kind"] not in PIPELINE_KINDS or not (
                    overlap(target, j.get("output_root")) or overlap(target, j.get("work_dir"))):
                continue
            if j["kind"] == "convert" and "--force" in j["command"] and not ran_nothing(j):
                stopped = j["state"] != RUNNING and (
                    j["state"] in (CANCELLED, LOST) or j.get("exit_code") not in (0, 1, 2) or self._no_reason(j))
                return j["job_id"] if stopped and not self._wrote_manifests(j) else None
            if any(EARLIER_RUN in line for line in self._said(j, "provenance manifest: ") or ()):
                return None
        return None

    def _describe_run(self, job: dict, out: dict, forced: bool, now: dict, later: str | None) -> None:
        """Add to `out` what ImProc's records and tables say about a catalogue or conversion. now, later: the stamps of the
        tables and the newest later run, before anything is read."""
        work, state, code = job["work_dir"], job["state"], job.get("exit_code")
        steps = [step.strip() for step in str(job.get("steps", "")).split(",")]
        converts = "convert" in steps

        # Which tables did this job write? ImProc leaves those of an earlier run in place until it writes its own,
        # and a later run replaces those of this job. A later job that ran nothing changed nothing.
        before, after = job.get("tables_before") or {}, job.get("tables_after")
        busy = next((records.started(j.get("started_utc")) for j in self._jobs_on(work)       # this job or a later one
                     if j["kind"] == "convert" and self._at_work(j)), None)
        replaced = bool(later) if after is None else after != now
        own = [n for n in now if now[n] != before.get(n) and (now[n] == after.get(n) if after else not later)]
        stale = bool(later or replaced)
        if stale:
            out["later_run"] = {"job_id": later, "note": (
                ("a later run used the same work_dir" if later else
                 "the tables in work_dir are not those that this job left: they were replaced, changed or moved since, for "
                 "example by a run that this server did not start")
                + ": series and source_check describe the records as they are now, not what this job left. The files that "
                  "only this job could not open are in the catalog_files.csv that the later run kept in _superseded in "
                  "work_dir (improc_read_records what=superseded lists it)")}

        try:
            entries = records.series_status(work, self.roots)
        except (records.RecordError, OSError) as err:
            out["series"] = {"unknown": str(err)}
            out["plain_success"] = None if out["ok"] else False                 # the records cannot say it (any more)
        else:
            since = records.started(job.get("started_utc"))
            mine, older, waiting, outside, none = [], [], 0, 0, 0
            for e in entries:
                if e["status"] == records.NO_RECORD:
                    none += 1
                elif e["status"] == records.OUTSIDE:
                    outside += 1
                elif not records.written_since(e, since):
                    older.append(e)
                elif (busy is not None and e["status"] == records.NOT_CONVERTED and not e.get("error")
                      and records.written_since(e, busy)):
                    waiting += 1          # written for every series of a file before the first one is converted
                    e["waits"] = True
                else:
                    mine.append(e)
            if state == RUNNING and converts:
                # records of earlier runs are not results of this job: they are counted apart until it ends
                series, counted = records.count_status(mine), mine
                series["to_convert"] = len(entries)
                series["records_of_earlier_runs"] = records.count_status(older)["by_status"]
                series["no_record_yet"] = none
                if waiting:
                    series["waiting_output_moved_aside"] = waiting
                if outside:
                    series["records_outside_roots"] = outside
                series["note"] = (
                    "the job is still running: verified_ok, not_verified and by_status count only the conversion "
                    "records written since this job started. records_of_earlier_runs counts the older ones: "
                    + ("this job replaces those of the series it selected" if forced else
                       "ImProc keeps the verified ones whose files are unchanged and converts the others again")
                    + " (times are known to the second: a record of the second in which the job started counts as "
                      "older). no_record_yet = not converted yet, in work now, or failed without a record (ERROR "
                      "lines in run.log)."
                    + (" waiting_output_moved_aside = series whose earlier output was moved aside and whose new "
                       "conversion has not ended: not failures." if waiting else "")
                    + (" records_outside_roots = records this server may not read." if outside else "")
                    + " to_convert = every series the catalogue marks to convert, not only those this run selected")
            else:
                series, counted = records.count_status(entries), entries
                series["note"] = ("counted now from the conversion records of every series the catalogue marks to "
                                  "convert (not only those this run selected, and including records of earlier runs); "
                                  "verified_ok = records with status \"ok\", without those whose OME-TIFF is gone "
                                  "(OUTPUT_MISSING)")
                if converts and state != RUNNING and not stale:
                    series["records_written_by_this_job"] = records.count_status(mine)["by_status"]
                    series["note"] += (". records_written_by_this_job is the part of them that is new since the job "
                                       "started: a series that was done before gets no new record, and one whose new "
                                       "conversion ended with an error can still have its earlier record with status "
                                       "ok (ERROR lines in run.log)")
                if none:
                    series["note"] += (". NO_RECORD = selected by no run yet, or its output folder is no longer there, or "
                                       "failed with an error that is only in run.log (improc_read_records what=run_log, "
                                       "name=ERROR): not in failed_records")
                if waiting:
                    series["waiting_output_moved_aside"] = waiting
                    series["note"] += (". waiting_output_moved_aside = series (FAILED_NOT_CONVERTED) whose earlier output "
                                       "was moved aside by the run that is at work now and whose new conversion has not "
                                       "ended: not in failed_records")
            if "catalog" in steps and "catalog_series.csv" not in own and not stale:
                series["catalogue_note"] = ("the catalogue step of this job has written no table"
                                            + (" yet" if state == RUNNING else "")
                                            + ": these are the series of an earlier catalogue")
            bad = [e for e in counted if e["status"] not in records.NOT_A_FAILURE and not e.pop("waits", None)]
            series["failed_records"] = bad[:20]
            series["failed_records_total"] = len(bad)
            out["series"] = series

            looked = "source_checks.csv" in own              # this job checked source files, and wrote the table
            try:
                check = records.source_check(work, counted, table=looked or not (state == RUNNING and converts),
                                             catalogued=entries)
            except records.RecordError as err:
                check = {"unknown": str(err)}
            if check:
                out["source_check"] = check
                if converts and state != RUNNING and not looked and not stale:
                    check["note"] = ("this job wrote no source_checks.csv (it did not come to the end of the convert step): "
                                     "what is said here of a file that none of its records names is of an earlier run, and "
                                     "out of date if the file was copied again since")
            # ImProc's exit code is not changed; these two say what it does not
            if "incomplete" in check and state == FINISHED and looked and not stale:
                # ImProc keeps the rows of files that a run did not select. A refused file whose series have a verified
                # output gets no new record, and so does a file that is converted all the same: only the log tells. The
                # console has the same lines and stays with the job
                try:
                    said = self.jobs.console_lines(job["job_id"], CUT_LINE)
                except OSError:
                    said = None                              # console_note says so
                if code == 1 and (any(e["status"] == records.SOURCE_REFUSED for e in mine)
                                  or any("series not converted" in line for line in said or ())):
                    out["exit_code_meaning"] += (". SOURCE INCOMPLETE: " + check["incomplete"]["meaning"]
                                                 + " (see source_check.incomplete)")
                here = {e["source"] for e in mine if records.INCOMPLETE == e.get("source_check")
                        or e["status"] == records.SOURCE_REFUSED}
                earlier = [f["path"] for f in check["incomplete"]["source_files"] if said is not None
                           and f["path"] not in here and not any(f["path"] in line for line in said)]
                if earlier:
                    check["note"] = (f"no line and no record of this job says that {len(earlier)} of the files shown under "
                                     f"incomplete is incomplete (the first: {earlier[0]}): an earlier run found them so, and "
                                     "ImProc keeps its rows and records")
            if state == FINISHED and code == 1 and not stale:
                # ImProc writes no record of the refusal over that of an output it had verified before: only its line names the
                # file then. A record of the second in which the job started is not in `mine`: the line counts too
                said = [line for line in self._said(job, SUSPECT_LINE) or () if "series not converted" in line]
                kept = sorted({e["source"] for e in entries if e["verified"]
                               and any(f"ERROR {e['source']}: {SUSPECT_LINE}" in line for line in said)})
                if kept:
                    part = check.setdefault("refused_suspect", {"meaning": records.MEANINGS[records.SUSPECT_REFUSED]})
                    part["refused_with_an_earlier_output"] = {
                        "meaning": records.KEPT_TEXT, "source_files_total": len(kept), "source_files": kept[:20]}
                    out["source_check"] = check
                if said or any(e["status"] == records.SUSPECT_REFUSED for e in mine):
                    out["exit_code_meaning"] += (". SOURCE REFUSED: " + records.MEANINGS[records.SUSPECT_REFUSED]
                                                 + " (see source_check.refused_suspect)")
            for key in ("to_look_at", "converted_with_a_warning", "incomplete", "refused_suspect", "unknown"):
                if key in check and out["ok"] and not stale:
                    n = check[key].get("source_files_total") if key != "unknown" else None
                    why = CHECK_REASONS[key].format(n=n) if key in CHECK_REASONS else check[key]["meaning"]
                    out["exit_code_meaning"] += f"{NOT_PLAIN}{why} (see source_check.{key})"
            absent = sum(1 for e in entries if e["status"] == records.OUTPUT_MISSING)
            if absent and state == FINISHED and code in (0, 1) and not stale:
                out["exit_code_meaning"] += (NOT_PLAIN if code == 0 else ". ") + (
                    f"OUTPUT MISSING: of {absent} series the record says ok and the OME-TIFF is not there (see "
                    "series.failed_records, status OUTPUT_MISSING)")
            # of the job, not of a later one: null = not known any more, or not known while a record cannot be read (it can
            # hold any status, also a mark of the source file)
            unread = any(e["status"] in (records.UNREADABLE, records.OUTSIDE) for e in counted)
            left = 0
            if {"render", "analyse", "analyze"} & set(steps) and not converts and out["ok"] and not stale:
                # by its lines, and by the records: analyse of ImProc 1.3.1 has no line about a series that was never converted,
                # and neither step has one when the record is of another file. A record outside the roots only the lines know
                lines = sum(len(self._said(job, text) or ()) for text in LEFT_OUT)
                part = {"--match", "--match-base", "--limit"} & set(job["command"])
                if part:
                    left = 0 if lines else sum(1 for e in selected(entries, job["command"])
                                               if e["status"] in (records.NO_RECORD, records.OTHER_SOURCE))
                else:
                    left = sum(1 for e in entries if e["status"] not in (
                        records.VERIFIED, records.OUTPUT_MISSING, records.UNREADABLE, records.OUTSIDE))
                # a record that cannot be read, or may not be, can be one more of them
                which = (f"{'at least ' if unread else ''}{left} series{' that this run selected' if part else ''} have no "
                         "verified OME-TIFF (see series)" if left else
                         "ImProc left out series of this run that have no verified OME-TIFF (see console_tail)")
                left = left or lines
                if left:
                    other = any(e["status"] == records.OTHER_SOURCE for e in selected(entries, job["command"]))
                    out["exit_code_meaning"] += NOTHING_MADE.format(which=which) + (OF_ANOTHER_FILE if other else "")
            wrong = bool(check or absent or left)
            out["plain_success"] = None if out["ok"] and (stale or unread and not wrong) else out["ok"] and not wrong

        try:
            found = records.not_taken_in(work, own, too_long=not stale and state != RUNNING)
        except records.RecordError as err:
            found = {"not_taken_in_unknown": str(err)}
        out.update(found)
        # images that are not converted although exit code 0 can stand beside them
        missed = [(n, what, key) for n, what, key in (
            (found.get("series_without_a_date", {}).get("series_total", 0),
             "series without an acquisition date", "series_without_a_date"),
            (found.get("source_files_without_pixel_data", {}).get("source_files_total", 0),
             "source file(s) without their pixel files", "source_files_without_pixel_data"),
            (found.get("source_files_taken_for_thumbnails", {}).get("source_files_total", 0),
             "source file(s) taken for thumbnails", "source_files_taken_for_thumbnails"),
            (found.get("series_with_too_long_paths", {}).get("series_total", 0) if code == 0 else 0,     # not selected
             "series with too long output paths", "series_with_too_long_paths")) if n]
        if missed and out["ok"]:      # known from the tables of this job, whatever a record holds and also after a later run
            out["plain_success"] = False
        if "not_taken_in_unknown" in found and out["ok"] and out["plain_success"] is not None:
            out["plain_success"] = False
            out["exit_code_meaning"] += LEFT_OUT_UNKNOWN
        if missed and state == FINISHED and code in (0, 1):
            nothing_else = code == 1 and out.get("series", {}).get("to_convert") == 0
            out["exit_code_meaning"] += (
                (NOT_PLAIN if code == 0 else ". ") + "LEFT OUT BY THE CATALOGUE, "
                + ("and there was nothing else to convert: " if nothing_else else "which the exit code does not say: ")
                + "; ".join(f"{n} {what} (see {key})" for n, what, key in missed))
        if state == FINISHED and code == 1:
            for key, files, text, advice in (
                    ("unreadable_source_files", "source_files",
                     "UNREADABLE SOURCE FILES: the catalogue could not open {n} vendor file(s), or refuses to ({names})",
                     ". The reason given for each says what is wrong and, where ImProc knows it, what to do; where it is only "
                     "an error of Bio-Formats, a file that is cut short can be the cause: run improc_check_sources on it"),
                    ("series_with_too_long_paths", "series",
                     "OUTPUT PATHS TOO LONG: {n} series of the catalogue are held back and not converted ({names})", ""),
                    ("folders_not_read", "folders",
                     "SOURCE FOLDERS NOT READ: {n} folder(s) could not be read or are not there ({names})", "")):
                if key in found:
                    total = found[key][files + "_total"]
                    names = (", ".join(str(f.get("name") or f["path"]) for f in found[key][files][:5])
                             + (", ..." if total > 5 else ""))
                    out["exit_code_meaning"] += ". " + text.format(n=total, names=names) + advice + f" (see {key})"

    # ------------------------------------------------------------------ environment
    def environment(self) -> dict:
        """Versions, whether ImProc's environment has Java and Bio-Formats (no Java is started), and whether its NumPy can
        calculate."""
        out = {"improc_mcp_version": __version__, "improc_versions_expected": list(IMPROC_VERSIONS),
               "improc_python": self.python, "roots": self.roots.folders, "state_dir": self.jobs.state_dir}
        try:
            run = self._ask_python("-c", PROBE, timeout=120)
        except (OSError, subprocess.TimeoutExpired) as err:
            out.update(ok=False, problems=[f"{self.python} could not be run: {err}"])
            return out
        line = next((ln for ln in run.stdout.splitlines() if ln.startswith("IMPROC_MCP_PROBE ")), None)
        if line is None:
            out.update(ok=False, problems=[f"the check ended with exit code {run.returncode}: "
                                           f"{(run.stderr or run.stdout).strip()[-2000:]}"])
            return out
        probe = json.loads(line[len("IMPROC_MCP_PROBE "):])
        out.update(probe)
        problems = []
        if not probe.get("improc_version"):
            problems.append(f"ImProc cannot be imported by {self.python}: {probe.get('improc_error')}")
        elif probe["improc_version"] not in IMPROC_VERSIONS:
            problems.append(f"ImProc {probe['improc_version']} is installed; this server was written for and "
                            f"tested with ImProc {' and '.join(IMPROC_VERSIONS)}")
        if not probe.get("bioformats_jar"):
            problems.append(f"Bio-Formats not found: {probe.get('bioformats_jar_error')}")
        if not probe.get("jvm"):
            problems.append(f"Java not found: {probe.get('jvm_error')}")
        out["java_and_bioformats_present"] = bool(probe.get("bioformats_jar") and probe.get("jvm"))
        if probe.get("improc_version"):
            wrong = self._cannot_calculate()
            out["matrix_calculation_works"] = not wrong
            if wrong:
                problems.append(wrong)
        out["ok"] = not problems
        out["problems"] = problems
        if not out["java_and_bioformats_present"]:
            out["consequence"] = ("catalogue, conversion and the check of one series need Java and Bio-Formats "
                                  "and end with exit code 2 without them; the check of an output folder against "
                                  "its manifests and the reading of records work without them")
        if not probe.get("improc_version"):
            out["consequence"] = ("nothing can be catalogued, converted or checked without ImProc; only existing "
                                  "records can be read. Set IMPROC_MCP_PYTHON to the Python of ImProc's environment")
        return out

    def _cannot_calculate(self) -> str | None:
        """What is wrong when a small calculation with matrices does not work. In a process of its own, started as a job is:
        NumPy without its libraries does not raise an error, the process crashes."""
        try:
            run = self._ask_python("-c", CALCULATION, timeout=120)
        except subprocess.TimeoutExpired as err:
            what = f"it did not end within {err.timeout:.0f} s (the computer can also have been busy: ask again)"
        except OSError as err:
            what = f"it could not be started: {err}"
        else:
            if run.returncode == 0:
                return None
            said = [line for line in run.stderr.splitlines() if line.strip()] or ["nothing was said"]
            why = next((line for line in said if "OMP: Error" in line), said[-1])       # the last line is then only a hint
            what = how_it_ended(run.returncode) or (
                "it gave a wrong result" if run.returncode == 97 else f"it ended with exit code {run.returncode} ({why[:500]})")
        return (f"a small calculation with matrices (NumPy) does not work: {what}. The step analyse needs such calculations for "
                "its fits and figures: a run would end there at the latest, or what it gives would be wrong. Most often "
                f"{self.python} has no NumPy, or one whose libraries are missing or there twice: IMPROC_MCP_PYTHON (or --python) "
                "must name the Python of ImProc's own environment; if it does, make that environment again as ImProc's "
                "instructions say")

    # ------------------------------------------------------------------ configuration
    def new_config(self, config_file: str, sources: list, output_root: str, timezone: str,
                   work_dir: str | None = None, config_dir: str | None = None) -> dict:
        """Copy ImProc's own configuration template to a new file and fill in its five required lines."""
        path = self.roots.inside(config_file, "config_file")
        if os.path.exists(path):
            raise Refused(f"{path} exists; an existing configuration is never overwritten")
        if not os.path.isdir(os.path.dirname(path)):
            raise Refused(f"the folder {os.path.dirname(path)} does not exist")
        if not sources or isinstance(sources, str):
            raise Refused("sources must be a list with at least one folder")
        if not isinstance(timezone, str) or not timezone.strip() or timezone.startswith("<"):
            raise Refused("timezone must be an IANA time zone name, for example America/New_York")
        values = {
            "sources": [self.roots.inside(s, "sources") for s in sources],
            "output_root": self.roots.inside(output_root, "output_root"),
            "timezone": timezone.strip(),
        }
        values["work_dir"] = self.roots.inside(work_dir or os.path.join(values["output_root"], "_pipeline"),
                                               "work_dir")
        values["config_dir"] = self.roots.inside(config_dir or os.path.dirname(path), "config_dir")
        self._needs_improc()
        try:
            # ImProc itself meets a wrong name only after it has read all source files
            if self._ask_python("-c", HAS_ZONE, values["timezone"], timeout=60).returncode == 3:
                raise Refused(f"timezone {values['timezone']!r} is not known to {self.python}; no configuration was "
                              "written. It must be an IANA time zone name, for example America/New_York")
            run = self._ask_python("-m", "improc", "templates", "lmproc", "--out", path, timeout=120)
        except (OSError, subprocess.TimeoutExpired) as err:
            raise Refused(f"{self.python} could not be run: {err}; no configuration was written") from err
        if run.returncode != 0 or not os.path.isfile(path):
            self._remove_unfilled(path)          # it would be in the way of the next attempt
            raise Refused(f"ImProc did not write the template (exit code {run.returncode}): "
                          f"{(run.stderr or run.stdout).strip()[-2000:]}")
        with open_to_read(path, encoding="utf8") as fh:
            text = fh.read()
        try:
            for key, pattern in PLACEHOLDERS:
                if len(pattern.findall(text)) != 1:
                    raise Refused(f"the template of the installed ImProc has no single placeholder line for "
                                  f"{key}; nothing was written. Copy the template with "
                                  "`python -m improc templates lmproc --out <file>` and fill it in by hand")
                value = values[key]
                if key == "sources":
                    text = pattern.sub(lambda m: "\n".join(m.group(1) + json.dumps(v, ensure_ascii=False)
                                                           for v in value), text)
                else:
                    text = pattern.sub(lambda m: m.group(1) + json.dumps(value, ensure_ascii=False), text)
            cfg = yaml.safe_load(text)
            for key in ("output_root", "work_dir", "config_dir", "timezone", "sources"):
                if cfg.get(key) != values[key]:
                    raise Refused(f"{key} did not read back as written; nothing was written")
            with patiently(lambda: open(path, "w", encoding="utf8", newline="")) as fh:
                fh.write(text)
        except Exception:
            os.remove(path)
            raise
        return {"ok": True, "config_file": path, **values,
                "note": "every other setting is ImProc's default from its template; read the file before a run. "
                        "ImProc itself checks the configuration when it starts and refuses with exit code 2."}

    @staticmethod
    def _remove_unfilled(path: str) -> None:
        """Remove a template that ImProc wrote just now and that has not been filled in; nothing else."""
        try:
            with open_to_read(path, encoding="utf8") as fh:
                unfilled = all(len(pattern.findall(text)) == 1 for text in [fh.read()] for _, pattern in PLACEHOLDERS)
            if unfilled:
                os.remove(path)
        except (OSError, UnicodeDecodeError):
            pass

    # ------------------------------------------------------------------ runs
    def _pipeline(self, kind, config_file, steps, wait_seconds, jobs=None, match=None, match_base=None,
                  limit=None, force=False):
        path, cfg = self._config(config_file)
        command = [self.python, "-m", "lmproc", "--config", path, "--steps", steps]
        if jobs is not None:
            if not isinstance(jobs, int) or isinstance(jobs, bool) or jobs < 1:
                raise Refused("jobs must be a whole number of 1 or more")
            command += ["--jobs", str(jobs)]
        if match:
            command += ["--match", str(match)]
        if match_base:
            command += ["--match-base", str(match_base)]
        if limit is not None:
            if not isinstance(limit, int) or isinstance(limit, bool) or limit < 1:
                raise Refused("limit must be a whole number of 1 or more")
            command += ["--limit", str(limit)]
        if force:
            command += ["--force"]
        return self._start(kind, command, wait_seconds, work_dir=os.path.abspath(cfg["work_dir"]),
                           config_file=path, steps=steps, output_root=os.path.abspath(cfg["output_root"]))

    def catalog(self, config_file: str, wait_seconds: float = 20) -> dict:
        """Run the catalogue step: list the source folders and what would be converted. Converts nothing."""
        return self._pipeline("catalog", config_file, "catalog", wait_seconds)

    def convert(self, config_file: str, steps: str = "catalog,convert", jobs: int | None = None,
                match: str | None = None, match_base: str | None = None, limit: int | None = None,
                force: bool = False, wait_seconds: float = 20) -> dict:
        """Start a run of the given steps and return its job; the conversion goes on in the background."""
        if not isinstance(steps, str) or not steps.strip() or steps.startswith("-"):
            raise Refused("steps must be a comma-separated list, for example catalog,convert")
        return self._pipeline("convert", config_file, steps.strip(), wait_seconds, jobs=jobs, match=match,
                              match_base=match_base, limit=limit, force=force)

    def verify_output(self, target: str, include_superseded: bool = False, wait_seconds: float = 20) -> dict:
        """Check a delivered folder (or one improc_manifest.json) against its manifests: every file is hashed."""
        path = self.roots.inside(target, "target")
        command = [self.python, "-m", "improc", "verify", path]
        if include_superseded:
            command.append("--include-superseded")
        return self._start("verify_output", command, wait_seconds, target=path)

    def check_sources(self, paths: list, counts: bool = False, wait_seconds: float = 20) -> dict:
        """Check vendor files for being complete (python -m lmproc.tools.check_sources). Reads only: --out, which
        would write a table, is never passed."""
        if not paths or isinstance(paths, str):
            raise Refused("paths must be a list with at least one folder or file")
        inside = [self.roots.inside(p, "paths") for p in paths]
        command = [self.python, "-m", "lmproc.tools.check_sources", *inside]
        if counts:
            command.append("--counts")
        return self._start("check_sources", command, wait_seconds, paths=inside)

    def verify_series(self, source: str, series: int, ome_tiff: str, out: str, jvm_heap: str | None = None,
                      wait_seconds: float = 20) -> dict:
        """Check one OME-TIFF against one series of a vendor file, plane by plane (needs Java and Bio-Formats)."""
        if not isinstance(series, int) or isinstance(series, bool) or series < 0:
            raise Refused("series must be a whole number of 0 or more (0-based)")
        out_dir = self.roots.inside(out, "out")
        command = [self.python, "-m", "lmproc", "verify",
                   "--source", self.roots.inside(source, "source"), "--series", str(series),
                   "--ome-tiff", self.roots.inside(ome_tiff, "ome_tiff"), "--out", out_dir]
        if jvm_heap:
            if not re.fullmatch(r"\d+[kmgKMG]", str(jvm_heap)):
                raise Refused("jvm_heap must look like 1g or 4096m")
            command += ["--jvm-heap", str(jvm_heap)]
        return self._start("verify_series", command, wait_seconds, out=out_dir)

    def qa(self, config_file: str, match: str | None = None, match_base: str | None = None,
           limit: int | None = None, wait_seconds: float = 20) -> dict:
        """Run ImProc's check of a full run (python -m lmproc.tools.qa_full_run) on a finished run."""
        path, cfg = self._config(config_file)
        command = [self.python, "-m", "lmproc.tools.qa_full_run", "--config", path]
        if match:
            command += ["--match", str(match)]
        if match_base:
            command += ["--match-base", str(match_base)]
        if limit is not None:
            if not isinstance(limit, int) or isinstance(limit, bool) or limit < 1:
                raise Refused("limit must be a whole number of 1 or more")
            command += ["--limit", str(limit)]
        # with the lock on work_dir: the check of a run that is still going on would be none. The lock makes the
        # folder, so without a run there is no lock
        work = os.path.abspath(cfg["work_dir"])
        used = os.path.isdir(work) or any(j["state"] == RUNNING for j in self._jobs_on(work))
        return self._start("qa", command, wait_seconds, work_dir=work if used else None,
                           config_file=path, reports=os.path.join(work, "reports"))

    # ------------------------------------------------------------------ jobs
    def _goes_on(self, job: dict, wait: float | None = None) -> bool:
        """Is the lock of this job on its work_dir still held? Its command then runs, whatever the heartbeat says. `wait`:
        how long a lock file that is refused is asked for again; 0 where many jobs are looked at."""
        path = job.get("lock_file")
        if not path or f"job {job['job_id']}," not in lock_text(path, wait):
            return False
        try:
            lock = take_lock(path, wait)
        except OSError:        # removed since, or in use by a program that lets nobody write to it. Windows gives such a
            return False       # program no file that the holder of the lock has open for writing: nobody holds it
        if lock is not None:
            close_lock(lock)
        return lock is None

    def _at_work(self, job: dict) -> bool:
        """Whether the command of a job runs now, also when the process that watches it is gone."""
        return job["state"] == RUNNING or job["state"] == LOST and self._goes_on(job, wait=0)

    def _job(self, job_id: str) -> dict:
        """The job. "lost" is said only after a second look: when the computer was asleep, the heartbeat is old until
        the runner's next turn, up to a second later."""
        job = self.jobs.get(job_id)
        if job["state"] == LOST and (self._goes_on(job) or not job.get("lock_file")):
            time.sleep(2.0)
            job = self.jobs.get(job_id)
            if job["state"] == LOST and self._goes_on(job):
                job.update(command_still_runs=True, error=(
                    f"The command still runs ({lock_text(job['lock_file'])}), but the process that watches it has not "
                    "reported for a while: nothing is known about the result yet. Look again later, or stop it with "
                    "improc_cancel_job"))
        return job

    def job_status(self, job_id: str, tail_lines: int = 15) -> dict:
        """State of a job now: running, finished, cancelled or lost; with the last lines of its output."""
        return self._describe(self._job(job_id), min(max(int(tail_lines), 0), 400))

    def job_result(self, job_id: str, wait_seconds: float = 20, tail_lines: int = 40) -> dict:
        """Wait up to wait_seconds for a job to end, then return what job_status returns."""
        end = time.monotonic() + min(max(float(wait_seconds), 0.0), MAX_WAIT)
        while True:
            job = self._job(job_id)
            if job["state"] != RUNNING or time.monotonic() >= end:
                break
            time.sleep(0.25)
        out = self._describe(job, min(max(int(tail_lines), 0), 400))
        if job["state"] == RUNNING:
            out["next"] = "not finished: ask again with improc_job_result or improc_job_status and this job_id"
        return out

    def list_jobs(self, limit: int = 20) -> dict:
        damaged = []
        jobs = self.jobs.list(damaged)
        keys = ("job_id", "kind", "state", "exit_code", "started_utc", "ended_utc", "config_file", "work_dir",
                "target")
        out = {"jobs_total": len(jobs),
               "jobs": [{k: j[k] for k in keys if k in j} for j in jobs[:min(max(int(limit), 1), MAX_JOBS)]]}
        for job, shown in zip(jobs, out["jobs"]):
            if job["state"] == LOST and self._goes_on(job, wait=0):
                shown["command_still_runs"] = True
        if damaged:
            out["damaged_job_records"] = damaged[:MAX_JOBS]      # improc_job_status gives the reason
        return out

    def cancel_job(self, job_id: str) -> dict:
        """Stop a running job, also one that is shown as lost while its command goes on."""
        job = self.jobs.cancel(job_id)
        end = time.monotonic() + (20 if job["state"] == RUNNING or self._goes_on(job) else 3)
        while job["state"] in (RUNNING, LOST) and time.monotonic() < end:
            time.sleep(0.25)
            job = self.jobs.get(job_id)
        if job["state"] == LOST and self._goes_on(job):
            job.update(command_still_runs=True, error=(
                f"The command still runs ({lock_text(job['lock_file'])}), but the process that watches it does not "
                "answer, so it could not be stopped from here. Stop it on the computer itself"))
            job["start"] = {k: v for k, v in (job.get("start") or {}).items() if k != "meaning"}   # "a cancel stops it"
        return self._describe(job, 15)

    # ------------------------------------------------------------------ records
    def read_records(self, config_file: str, what: str = "overview", name: str | None = None, offset: int = 0,
                     limit: int = 50, full: bool = False) -> dict:
        """Read what ImProc wrote for the run of a configuration. `what` is one of: overview, summary,
        series_status, series_record, conversion_log, catalog_files, catalog_series, source_checks,
        failed_outputs, superseded, run_log, run_config, reports, report_table."""
        work = self._work_dir(config_file)
        running = next((j for j in self._jobs_on(work) if j["kind"] in PIPELINE_KINDS and self._at_work(j)), None)
        out = self._read(config_file, work, what, name, max(int(offset), 0), min(max(int(limit), 1), MAX_ROWS), full)
        if running:
            out["running_job"] = {"job_id": running["job_id"], "note": (
                "this job is at work on these records: what is returned here includes records and tables of earlier "
                "runs, and a list can change between two calls (read it again from offset=0 when the job has ended). "
                "improc_job_status counts the results of this job alone")}
        return out

    def _read(self, config_file: str, work: str, what: str, name: str | None, offset: int, limit: int,
              full: bool) -> dict:
        reports = os.path.join(work, "reports")
        if what == "overview":
            files = {n: os.path.isfile(os.path.join(work, n)) for n in
                     ("run.log", "run_config.used.yaml", "catalog_files.csv", "catalog_series.csv",
                      "access_denied.csv", "source_checks.csv")}
            files.update({"reports/" + n: os.path.isfile(os.path.join(reports, n))
                          for n in ("summary.json", "conversion_log.csv")})
            out = {"work_dir": work, "files_present": files}
            out.update(records.not_taken_in(work))
            if files["catalog_series.csv"]:
                entries = records.series_status(work, self.roots)
                out["series"] = records.count_status(entries)
                check = records.source_check(work, entries)
                if check:
                    out["source_check"] = check
            return records.shorten(out)
        if what == "summary":
            path = os.path.join(reports, "summary.json")
            if not os.path.isfile(path):
                raise records.RecordError(f"{path} does not exist: {REPORT_STEP}")
            out = {"file": path, "summary": records.read_json(path),
                   "note": "written by the report step: it describes the state when that step last ran"}
            try:
                check = records.source_check(work, records.series_status(work, self.roots), summary=True)
            except records.RecordError:
                check = records.source_check(work, [], summary=True)
            if check:
                out["source_check"] = check
            return records.shorten(out)
        if what == "series_status":
            entries = records.series_status(work, self.roots)
            out = records.count_status(entries)               # of all series, also when only some are listed
            check = records.source_check(work, entries, shown=5)            # each entry has its own as well
            if check:
                out["source_check"] = check
            if name:
                entries = [e for e in entries if e["status"] == name]
                out.update(listed_status=name, listed_total=len(entries))
            out.update(offset=offset, series=entries[offset:offset + limit])
            return records.fit(out, "series", len(entries))
        if what in ("failed_outputs", "superseded"):
            cfg = self._config(config_file)[1]
            folders = [os.path.abspath(cfg["output_root"])]
            if what == "superseded":
                folders.append(work)
            files = records.set_aside([f for f in folders if os.path.isdir(f)],
                                      "failed" if what == "failed_outputs" else "superseded", self.roots)
            note = ("outputs that did not pass and were set aside by ImProc (tif/_failed/; <base>.FAILED.ome.tif "
                    "up to ImProc 1.3.0). None of them is a converted series"
                    if what == "failed_outputs" else
                    "files that a later run replaced or moved aside and ImProc kept (folders _superseded). They are not "
                    "the current output. Of an analysis with an output folder of its own (analysis.output_root) they are "
                    "not listed here")
            return records.fit({"folders": folders, "files_total": len(files), "offset": offset, "note": note,
                                "files": [{"path": f, "bytes": size(f)}
                                          for f in files[offset:offset + limit]]}, "files", len(files))
        if what == "series_record":
            if not name:
                raise Refused("series_record needs name: the out_base of the series (column of series_status)")
            match = [e for e in records.series_status(work, self.roots)
                     if name in (e["out_base"], f"{e['out_folder']}/{e['out_base']}")]
            if not match:
                raise Refused(f"the catalogue has no series to convert with out_base {name!r}")
            if len(match) > 1:
                raise Refused(f"{len(match)} series have out_base {name!r}; ask again with one of these as name: "
                              + "; ".join(f"{e['out_folder']}/{e['out_base']}" for e in match))
            entry = match[0]
            if entry["status"] in (records.NO_RECORD, records.OUTSIDE, records.UNREADABLE):
                return {**entry, "record_content": None}
            rec = records.read_json(entry["record"])
            if full:
                return {**entry, **records.part_of_record(rec, offset, limit)}
            return {**entry, "record_content": records.short_record(rec)}
        if what in ("conversion_log", "catalog_files", "catalog_series", "source_checks", "report_table"):
            if what == "report_table":
                if not name or os.path.basename(name) != name or not name.lower().endswith(".csv"):
                    raise Refused("report_table needs name: a .csv file name from what=reports")
                path = os.path.join(reports, name)
            elif what == "conversion_log":
                path = os.path.join(reports, "conversion_log.csv")
                if not os.path.isfile(path):
                    raise records.RecordError(f"{path} does not exist: {REPORT_STEP}")
            else:
                path = os.path.join(work, what + ".csv")
                if what == "source_checks" and not os.path.isfile(path):
                    raise records.RecordError(f"{path} does not exist: the convert step of ImProc 1.3.1 or later "
                                              "writes it")
            return records.read_table(path, offset, limit)
        if what == "run_log":
            path = os.path.join(work, "run.log")
            if not os.path.isfile(path):
                raise records.RecordError(f"{path} does not exist")
            if name:
                with open_to_read(path, encoding="utf8", errors="replace") as fh:
                    lines = [line.rstrip("\n") for line in fh if name in line]
                return records.fit({"file": path, "lines_with": name, "lines_total": len(lines), "offset": offset,
                                    "lines": lines[offset:offset + limit]}, "lines", len(lines))
            lines = read_tail(path, limit)
            kept = records.last_that_fit(lines)
            out = {"file": path, "bytes": os.path.getsize(path), "last_lines": kept}
            if len(kept) < len(lines):
                out["note_rows"] = f"the last {len(kept)} lines; more do not fit into one answer"
            return out
        if what == "run_config":
            path = os.path.join(work, "run_config.used.yaml")
            if not os.path.isfile(path):
                raise records.RecordError(f"{path} does not exist")
            with open_to_read(path, encoding="utf8") as fh:
                text = fh.read()
            out = {"file": path, "text": text[:records.MAX_ANSWER_CHARS]}
            if len(text) > records.MAX_ANSWER_CHARS:
                out["note_rows"] = f"the first {records.MAX_ANSWER_CHARS} of {len(text)} characters; more do not fit"
            return out
        if what == "reports":
            if not os.path.isdir(reports):
                raise records.RecordError(f"{reports} does not exist: the report step has not run")
            return {"folder": reports,
                    "files": [{"name": n, "bytes": os.path.getsize(os.path.join(reports, n))}
                              for n in sorted(os.listdir(reports)) if os.path.isfile(os.path.join(reports, n))]}
        raise Refused(f"what={what!r} is not known; it is one of overview, summary, series_status, series_record, "
                      "conversion_log, source_checks, failed_outputs, superseded, catalog_files, "
                      "catalog_series, run_log, run_config, reports, report_table")


__all__ = ["Api", "Refused", "OutsideRoots", "JobError"]
