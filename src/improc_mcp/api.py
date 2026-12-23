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

import json
import os
import re
import subprocess
import sys
import time

import yaml

from . import IMPROC_VERSION, __version__, records
from ._runjob import LOCK_NAME, lock_text, take_lock
from .jobs import FINISHED, RUNNING, JobError, JobStore, read_tail
from .roots import OutsideRoots, Roots

MAX_WAIT = 50.0            # seconds one tool call waits for a job at most; clients time a call out near one minute
MAX_ROWS = 500
REPORT_STEP = ("summary.json and conversion_log.csv are written by the report step, which has not run for this "
               "configuration (the default steps are catalog,convert). Run improc_convert with "
               "steps that include report, or read what=series_status, which needs only the conversion records")

PIPELINE_CODES = {
    0: "every requested step ran and no item failed",
    1: "at least one item failed, or nothing was selected, or the run was stopped by an error; see console and "
       "run.log. A source file that is incomplete is refused as a whole and its series count as failed here; a "
       "catalogue that finds no image series ends with this code too",
    2: "wrong command line or configuration, or the run could not start (for example no Java or Bio-Formats in "
       "ImProc's environment, or work_dir not writable); nothing was run",
}
VERIFY_OUTPUT_CODES = {
    0: "every file listed in the manifests is present and has the recorded SHA-256",
    1: "at least one listed file differs or is missing. For a missing file that a later run replaced, the "
       "console line says where it was moved to (a folder _superseded)",
    2: "wrong command line, no manifest found, or the target does not exist; nothing was checked",
}
VERIFY_SERIES_CODES = {
    0: "the OME-TIFF holds the pixel planes of the source series: verified",
    1: "not verified (a plane differs, or the check stopped with an error)",
    2: "wrong input, or a layout that ImProc refuses; nothing was checked",
}
QA_CODES = {
    0: "every series in scope was converted and analysed",
    1: "at least one series in scope was not, or the scope is empty",
    2: "wrong command line, or work_dir inside the code folder; nothing was checked",
}
CHECK_SOURCES_CODES = {
    0: "no vendor file is incomplete and every one could be read. Files marked 'ends in zeros' or 'not closed' "
       "do not change this code: read the counts in the console lines",
    1: "at least one vendor file is incomplete or could not be read, or no vendor file was found",
    2: "wrong command line, or a path that was not found; nothing was checked",
}
CODES = {"check_sources": CHECK_SOURCES_CODES, "catalog": PIPELINE_CODES, "convert": PIPELINE_CODES, "verify_output": VERIFY_OUTPUT_CODES,
         "verify_series": VERIFY_SERIES_CODES, "qa": QA_CODES}
PIPELINE_KINDS = ("catalog", "convert")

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

# ends with 3 when this Python has no ImProc; imports nothing of it
HAS_IMPROC = ("import importlib.util as u, sys; "
              "sys.exit(3 if None in (u.find_spec('improc'), u.find_spec('lmproc')) else 0)")


class Refused(Exception):
    """The server does not do what was asked (the reason is the message)."""


def meaning(kind: str, code) -> str:
    if code is None:
        return "no exit code was recorded"
    table = CODES.get(kind, {})
    return table.get(code, f"{code} is not an exit code that ImProc documents for this command: the process "
                           "ended in another way (stopped from outside, or an error outside ImProc); failed")


class Api:
    def __init__(self, roots: Roots, state_dir: str, python: str | None = None):
        self.roots = roots
        self.jobs = JobStore(state_dir)
        self.python = python or sys.executable
        self.improc_found = False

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

    def _needs_improc(self) -> None:
        """Refuse a run when the chosen Python has no ImProc. Python itself then ends `-m improc verify` with exit
        code 1, which is also ImProc's code for a file that differs: it must not be read as a result."""
        if self.improc_found:
            return
        try:
            code = subprocess.run([self.python, "-c", HAS_IMPROC], capture_output=True, timeout=120,
                                  stdin=subprocess.DEVNULL).returncode
        except (OSError, subprocess.TimeoutExpired):
            return                   # not started, or slow: the job then says what happened
        if code == 3:
            raise Refused(f"ImProc is not installed for {self.python}; nothing was run or checked. Install ImProc "
                          f"{IMPROC_VERSION} with its conda environment, and name the Python of that environment in "
                          "IMPROC_MCP_PYTHON (or --python) if the server runs in another one")
        self.improc_found = True

    def _start(self, kind: str, command: list, wait_seconds: float, work_dir: str | None = None, **details):
        self._needs_improc()
        if work_dir:
            key = os.path.normcase(os.path.realpath(work_dir))
            for job in self.jobs.list():
                if (job["state"] == RUNNING and job.get("work_dir")
                        and os.path.normcase(os.path.realpath(job["work_dir"])) == key):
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
                os.close(lock)
            log = os.path.join(work_dir, "run.log")
            details.update(work_dir=work_dir, lock_file=lock_file, run_log=log,
                           run_log_offset=os.path.getsize(log) if os.path.isfile(log) else 0)
        job = self.jobs.start(kind, command, details)
        return self.job_result(job["job_id"], wait_seconds=wait_seconds)

    def _describe(self, job: dict, tail_lines: int) -> dict:
        out = dict(job)
        kind, state, code = job["kind"], job["state"], job.get("exit_code")
        out["ok"] = state == FINISHED and code == 0
        if state == RUNNING:
            out["exit_code_meaning"] = "still running: no result yet"
        elif state == FINISHED:
            out["exit_code_meaning"] = meaning(kind, code) if code is not None else job.get("error", "")
        elif state == "cancelled":
            out["exit_code_meaning"] = ("cancelled on request; failed. Series that were in work count as failed "
                                        "and are converted again by the next run")
        else:
            out["exit_code_meaning"] = job.get("error", "")
        out["console_tail"] = self.jobs.console_tail(job["job_id"], tail_lines)
        if job.get("run_log"):
            out["run_log_tail"] = read_tail(job["run_log"], tail_lines, start=job.get("run_log_offset", 0))
        if kind in PIPELINE_KINDS and job.get("work_dir"):
            try:
                entries = records.series_status(job["work_dir"], self.roots)
            except (records.RecordError, OSError) as err:
                out["series"] = {"unknown": str(err)}
            else:
                if state == RUNNING:
                    # records of earlier runs are not results of this job: they are counted apart until it ends
                    since = records.started(job.get("started_utc"))
                    mine = [e for e in entries if records.written_since(e, since)]
                    series = records.count_status(mine)
                    series["to_convert"] = len(entries)
                    series["records_of_earlier_runs"] = records.count_status(
                        [e for e in entries if e not in mine and e["status"] != records.NO_RECORD])["by_status"]
                    series["note"] = ("the job is still running: verified_ok, not_verified and by_status count "
                                      "only the conversion records written after the second in which this job "
                                      "started; records_of_earlier_runs counts the older ones, which this job "
                                      "may still replace (times are known to the second: a record of the "
                                      "starting second counts as older, so a record of this job may be counted "
                                      "there, never the other way round); to_convert = every series the "
                                      "catalogue marks to convert")
                else:
                    mine = entries
                    series = records.count_status(entries)
                    series["note"] = ("counted now from the conversion records of every series the catalogue "
                                      "marks to convert (not only those this run selected, and including "
                                      "records of earlier runs); verified_ok = records with status \"ok\"")
                bad = [e for e in mine if not e["verified"] and e["status"] != records.NO_RECORD]
                series["failed_records"] = bad[:20]
                series["failed_records_total"] = len(bad)
                out["series"] = series
                check = records.source_check(job["work_dir"], entries)
                if check:
                    out["source_check"] = check
                # ImProc's exit code is not changed; these two say what it does not
                if "incomplete" in check and state == FINISHED and code == 1:
                    out["exit_code_meaning"] += (". SOURCE INCOMPLETE: " + check["incomplete"]["meaning"]
                                                 + " (see source_check.incomplete)")
                if "to_look_at" in check and out["ok"]:
                    out["exit_code_meaning"] += (". NOT A PLAIN SUCCESS: " + check["to_look_at"]["meaning"]
                                                 + " (see source_check.to_look_at)")
                out["plain_success"] = out["ok"] and not check
            unreadable = records.unreadable_sources(job["work_dir"])
            if unreadable:
                out["unreadable_source_files"] = unreadable
                if state == FINISHED and code == 1:
                    names = ", ".join(str(f["path"]) for f in unreadable["source_files"][:5])
                    out["exit_code_meaning"] += (
                        f". UNREADABLE SOURCE FILES: the catalogue could not open "
                        f"{unreadable['source_files_total']} vendor file(s) ({names}"
                        + (", ..." if unreadable["source_files_total"] > 5 else "")
                        + "). A file that is cut short can be the cause: run improc_check_sources on them "
                          "(see unreadable_source_files)")
        return out

    # ------------------------------------------------------------------ environment
    def environment(self) -> dict:
        """Versions, and whether ImProc's environment has Java and Bio-Formats (no Java is started)."""
        out = {"improc_mcp_version": __version__, "improc_version_expected": IMPROC_VERSION,
               "improc_python": self.python, "roots": self.roots.folders, "state_dir": self.jobs.state_dir}
        try:
            run = subprocess.run([self.python, "-c", PROBE], capture_output=True, text=True, timeout=120,
                                 stdin=subprocess.DEVNULL, encoding="utf8", errors="replace")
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
        elif probe["improc_version"] != IMPROC_VERSION:
            problems.append(f"ImProc {probe['improc_version']} is installed; this server was written for and "
                            f"tested with ImProc {IMPROC_VERSION}")
        if not probe.get("bioformats_jar"):
            problems.append(f"Bio-Formats not found: {probe.get('bioformats_jar_error')}")
        if not probe.get("jvm"):
            problems.append(f"Java not found: {probe.get('jvm_error')}")
        out["java_and_bioformats_present"] = bool(probe.get("bioformats_jar") and probe.get("jvm"))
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
        run = subprocess.run([self.python, "-m", "improc", "templates", "lmproc", "--out", path],
                             capture_output=True, text=True, timeout=120, stdin=subprocess.DEVNULL,
                             encoding="utf8", errors="replace")
        if run.returncode != 0 or not os.path.isfile(path):
            raise Refused(f"ImProc did not write the template (exit code {run.returncode}): "
                          f"{(run.stderr or run.stdout).strip()[-2000:]}")
        with open(path, encoding="utf8") as fh:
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
        except Exception:
            os.remove(path)
            raise
        with open(path, "w", encoding="utf8", newline="") as fh:
            fh.write(text)
        return {"ok": True, "config_file": path, **values,
                "note": "every other setting is ImProc's default from its template; read the file before a run. "
                        "ImProc itself checks the configuration when it starts and refuses with exit code 2."}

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
                           config_file=path, steps=steps)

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
        return self._start("qa", command, wait_seconds, config_file=path,
                           reports=os.path.join(os.path.abspath(cfg["work_dir"]), "reports"))

    # ------------------------------------------------------------------ jobs
    def job_status(self, job_id: str, tail_lines: int = 15) -> dict:
        """State of a job now: running, finished, cancelled or lost; with the last lines of its output."""
        return self._describe(self.jobs.get(job_id), min(max(int(tail_lines), 0), 400))

    def job_result(self, job_id: str, wait_seconds: float = 20, tail_lines: int = 40) -> dict:
        """Wait up to wait_seconds for a job to end, then return what job_status returns."""
        end = time.monotonic() + min(max(float(wait_seconds), 0.0), MAX_WAIT)
        while True:
            job = self.jobs.get(job_id)
            if job["state"] != RUNNING or time.monotonic() >= end:
                break
            time.sleep(0.25)
        out = self._describe(job, min(max(int(tail_lines), 0), 400))
        if job["state"] == RUNNING:
            out["next"] = "not finished: ask again with improc_job_result or improc_job_status and this job_id"
        return out

    def list_jobs(self, limit: int = 20) -> dict:
        jobs = self.jobs.list()
        keys = ("job_id", "kind", "state", "exit_code", "started_utc", "ended_utc", "config_file", "work_dir",
                "target")
        return {"jobs_total": len(jobs),
                "jobs": [{k: j[k] for k in keys if k in j} for j in jobs[:min(max(int(limit), 1), MAX_ROWS)]]}

    def cancel_job(self, job_id: str) -> dict:
        """Stop a running job. Series in work count as failed; the next run converts them again."""
        self.jobs.cancel(job_id)
        end = time.monotonic() + 20
        while self.jobs.get(job_id)["state"] == RUNNING and time.monotonic() < end:
            time.sleep(0.25)
        return self._describe(self.jobs.get(job_id), 15)

    # ------------------------------------------------------------------ records
    def read_records(self, config_file: str, what: str = "overview", name: str | None = None, offset: int = 0,
                     limit: int = 50, full: bool = False) -> dict:
        """Read what ImProc wrote for the run of a configuration. `what` is one of: overview, summary,
        series_status, series_record, conversion_log, catalog_files, catalog_series, source_checks,
        failed_outputs, superseded, run_log, run_config, reports, report_table."""
        work = self._work_dir(config_file)
        reports = os.path.join(work, "reports")
        offset, limit = max(int(offset), 0), min(max(int(limit), 1), MAX_ROWS)
        if what == "overview":
            files = {n: os.path.isfile(os.path.join(work, n)) for n in
                     ("run.log", "run_config.used.yaml", "catalog_files.csv", "catalog_series.csv",
                      "source_checks.csv")}
            files.update({"reports/" + n: os.path.isfile(os.path.join(reports, n))
                          for n in ("summary.json", "conversion_log.csv")})
            out = {"work_dir": work, "files_present": files}
            unreadable = records.unreadable_sources(work)
            if unreadable:
                out["unreadable_source_files"] = unreadable
            if files["catalog_series.csv"]:
                entries = records.series_status(work, self.roots)
                out["series"] = records.count_status(entries)
                check = records.source_check(work, entries)
                if check:
                    out["source_check"] = check
            return out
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
            return out
        if what == "series_status":
            entries = records.series_status(work, self.roots)
            check = records.source_check(work, entries)
            if name:
                entries = [e for e in entries if e["status"] == name]
            out = records.fit({**records.count_status(entries), "offset": offset,
                               "series": entries[offset:offset + limit]}, "series", len(entries))
            if check:
                out["source_check"] = check
            return out
        if what in ("failed_outputs", "superseded"):
            cfg = self._config(config_file)[1]
            folders = [os.path.abspath(cfg["output_root"])]
            if what == "superseded":
                folders.append(work)
            files = [f for f in records.set_aside([f for f in folders if os.path.isdir(f)],
                                                  "failed" if what == "failed_outputs" else "superseded", self.roots)
                     if os.path.isfile(f)]
            note = ("outputs that did not pass and were set aside by ImProc (tif/_failed/; <base>.FAILED.ome.tif "
                    "up to ImProc 1.3.0). None of them is a converted series"
                    if what == "failed_outputs" else
                    "files that a later run replaced and ImProc kept (folders _superseded). They are not the "
                    "current output; improc_verify_output leaves their manifests out unless include_superseded")
            return records.fit({"folders": folders, "files_total": len(files), "offset": offset, "note": note,
                                "files": [{"path": f, "bytes": os.path.getsize(f)}
                                          for f in files[offset:offset + limit]]}, "files", len(files))
        if what == "series_record":
            if not name:
                raise Refused("series_record needs name: the out_base of the series (column of series_status)")
            match = [e for e in records.series_status(work, self.roots) if e["out_base"] == name]
            if not match:
                raise Refused(f"the catalogue has no series to convert with out_base {name!r}")
            if len(match) > 1:
                raise Refused(f"{len(match)} series have out_base {name!r}; read their records by folder: "
                              + "; ".join(str(e["record"]) for e in match))
            entry = match[0]
            if entry["status"] in (records.NO_RECORD, records.OUTSIDE, records.UNREADABLE):
                return {**entry, "record_content": None}
            rec = records.read_json(entry["record"])
            return {**entry, "record_content": rec if full else records.short_record(rec)}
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
            return {"file": path, "bytes": os.path.getsize(path), "last_lines": read_tail(path, limit)}
        if what == "run_config":
            path = os.path.join(work, "run_config.used.yaml")
            if not os.path.isfile(path):
                raise records.RecordError(f"{path} does not exist")
            with open(path, encoding="utf8") as fh:
                return {"file": path, "text": fh.read(200_000)}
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
