"""
The server against the real ImProc, through the MCP SDK client, on one small public Leica file.

These tests run only when IMPROC_MCP_REAL_SERVER holds the path of the improc-mcp program of an environment
that has ImProc with Java and Bio-Formats (see README, Tests). The client starts that program by its path,
without an activated environment and with only the environment variables the SDK passes on, as a client
application does. The tests run in the order they are written; each one starts a server of its own on the same
folders, so every later test also reads what an earlier server left.

Every statement about a conversion is taken from what ImProc wrote: its exit code and its conversion records.
"""
import datetime as dt
import hashlib
import json
import os
import sys
import time
import urllib.request

import anyio
import pytest

from mcp import ClientSession, StdioServerParameters, stdio_client

SERVER = os.environ.get("IMPROC_MCP_REAL_SERVER")
pytestmark = pytest.mark.skipif(not SERVER, reason="IMPROC_MCP_REAL_SERVER is not set: no real ImProc to test with")

IMPROC_VERSIONS = ("1.3.1", "1.4.0")         # one of them must be installed
# The commit of the ImProc clone under test (the workflow sets it from the clone at the tag); the records must
# then name it. Without it the records may name any commit, or none (ImProc installed from a wheel: "git None"),
# and run.log must name the same. With the value "none" (the workflow's wheel install) they must name none.
IMPROC_COMMIT = os.environ.get("IMPROC_MCP_REAL_COMMIT", "")

# A public Leica file (three XZ scans, 2 MB) from the test files of the readlif project (GPL-3.0), fetched at a
# fixed commit when the test runs and checked by its SHA-256. It is not part of this repository.
SOURCE_NAME = "xz-example.lif"
SOURCE_URL = ("https://raw.githubusercontent.com/Arcadia-Science/readlif/"
              "9bfd7e5edf1b7ac67806a0ec11223bb9368c4b20/tests/artifacts/xz-example/xz-example.lif")
SOURCE_SHA256 = "1b69f2a44d82992d675cb7b7666c32593ea688166bc887e1f1158583cad2cb1b"
SOURCE_BYTES = 2024563

JOB_LIMIT_S = 900            # the longest one command of ImProc may take here


def fetch(path):
    """Put the source file at `path`: a copy of IMPROC_MCP_REAL_SOURCE when that is set, else from SOURCE_URL."""
    last = None
    for attempt in range(4):
        try:
            if os.environ.get("IMPROC_MCP_REAL_SOURCE"):
                with open(os.environ["IMPROC_MCP_REAL_SOURCE"], "rb") as fh:
                    data = fh.read()
            else:
                with urllib.request.urlopen(SOURCE_URL, timeout=120) as response:
                    data = response.read()
            break
        except OSError as err:
            last = err
            time.sleep(5 * (attempt + 1))
    else:
        raise RuntimeError(f"{SOURCE_URL} could not be fetched: {last}")
    assert len(data) == SOURCE_BYTES and hashlib.sha256(data).hexdigest() == SOURCE_SHA256, \
        "the fetched file is not the file this test was written for"
    with open(path, "wb") as fh:
        fh.write(data)


class Real:
    def __init__(self, base):
        self.root = os.path.realpath(base / "root")
        self.state = os.path.realpath(base / "state")
        self.data = os.path.join(self.root, "data")
        self.out = os.path.join(self.root, "out")
        self.checks = os.path.join(self.root, "checks")
        self.config = os.path.join(self.root, "pipeline.yaml")
        for folder in (self.data, self.out, self.checks):
            os.makedirs(folder)
        self.source = os.path.join(self.data, SOURCE_NAME)
        fetch(self.source)
        self.series = []         # entries of series_status after the conversion

    def talk(self, work):
        """Run `work(call)` in a client session of its own; call(tool, **arguments) returns what the tool gave."""
        params = StdioServerParameters(command=SERVER, args=["--root", self.root, "--state-dir", self.state])

        async def run():
            async with stdio_client(params) as (read, write):
                async with ClientSession(read, write) as session:
                    await session.initialize()

                    async def call(tool, _error=False, **arguments):
                        result = await session.call_tool(tool, arguments)
                        if _error:
                            assert result.is_error, f"{tool} {arguments} gave no error: {result.content}"
                            return result.content[0].text
                        assert not result.is_error, f"{tool} {arguments}: {result.content[0].text}"
                        if getattr(result, "structured_content", None) is not None:
                            return result.structured_content
                        return json.loads(result.content[0].text)

                    return await work(call)

        return anyio.run(run)


async def ended(call, job):
    """Ask until the job has ended; what improc_job_result gives then."""
    limit = time.monotonic() + JOB_LIMIT_S
    while job["state"] == "running":
        assert time.monotonic() < limit, f"job still running after {JOB_LIMIT_S} s: {show(job)}"
        job = await call("improc_job_result", job_id=job["job_id"], wait_seconds=50)
    print(show(job))
    return job


def show(value):
    return json.dumps(value, indent=1, ensure_ascii=False, default=str)


@pytest.fixture(scope="module")
def real(tmp_path_factory):
    return Real(tmp_path_factory.mktemp("real"))


def test_environment(real):
    async def work(call):
        return await call("improc_environment")

    env = real.talk(work)
    print(show(env))
    assert env["improc_version"] in IMPROC_VERSIONS and env["java_and_bioformats_present"] is True
    assert env["ok"] is True and env["problems"] == []
    assert env["roots"] == [real.root]
    # the server was started by its path: ImProc's Python is the one of that environment
    assert os.path.normcase(os.path.realpath(env["prefix"])) in os.path.normcase(os.path.realpath(SERVER))


def test_new_config(real):
    async def work(call):
        made = await call("improc_new_config", config_file=real.config, sources=[real.data],
                          output_root=real.out, timezone="Etc/UTC")
        again = await call("improc_new_config", _error=True, config_file=real.config, sources=[real.data],
                           output_root=real.out, timezone="Etc/UTC")
        return made, again

    made, again = real.talk(work)
    assert made["ok"] is True and made["work_dir"] == os.path.join(real.out, "_pipeline")
    assert "never overwritten" in again
    assert os.path.isfile(real.config)


def test_catalog(real):
    async def work(call):
        job = await ended(call, await call("improc_catalog", config_file=real.config, wait_seconds=50))
        files = await call("improc_read_records", config_file=real.config, what="catalog_files")
        series = await call("improc_read_records", config_file=real.config, what="catalog_series")
        status = await call("improc_read_records", config_file=real.config, what="series_status")
        return job, files, series, status

    job, files, series, status = real.talk(work)
    print(show(series["rows"]))
    # how long the first start took (the creation time of console.txt is the start of the runner on Windows)
    print("seconds from the start to the first output file:",
          round(os.path.getctime(job["console_file"])
                - dt.datetime.fromisoformat(job["started_utc"]).timestamp(), 1))
    assert job["state"] == "finished" and job["exit_code"] == 0 and job["ok"] is True
    assert job["kind"] == "catalog" and job["start"]["method"] != "child"
    assert files["rows_total"] == 1
    assert [os.path.basename(r["path"]) for r in series["rows"]] == [SOURCE_NAME] * series["rows_total"]
    to_convert = [r for r in series["rows"] if r["action"] == "convert"]
    assert to_convert, "the catalogue marks no series of the file to convert"
    # the catalogue converts nothing, and the server says so
    assert status["to_convert"] == len(to_convert) and status["verified_ok"] == 0
    assert status["by_status"] == {"NO_RECORD": len(to_convert)}
    assert not any(name.endswith(".ome.tif") for _, _, names in os.walk(real.out) for name in names)


def test_convert(real):
    async def work(call):
        first = await call("improc_convert", config_file=real.config, wait_seconds=1)
        refused = None
        if first["state"] == "running":          # a second run on the same work_dir is refused meanwhile
            refused = await call("improc_convert", _error=True, config_file=real.config, wait_seconds=1)
        seen = await call("improc_job_status", job_id=first["job_id"])
        job = await ended(call, first)
        status = await call("improc_job_status", job_id=job["job_id"])
        listed = await call("improc_list_jobs")
        series = await call("improc_read_records", config_file=real.config, what="series_status")
        return first, refused, seen, job, status, listed, series

    first, refused, seen, job, status, listed, series = real.talk(work)
    print(show(series))
    assert first["state"] == "running", "the conversion ended within a second: nothing was seen running"
    assert refused and ("still running" in refused or "still going on" in refused)
    assert seen["state"] in ("running", "finished") and seen["job_id"] == first["job_id"]
    assert job["state"] == "finished" and job["exit_code"] == 0 and job["ok"] is True
    assert status["state"] == "finished" and status["exit_code"] == 0
    assert listed["jobs"][0]["job_id"] == job["job_id"] and listed["jobs_total"] == 2
    # what the server reports is what ImProc's records say
    assert series["to_convert"] >= 1 and series["verified_ok"] == series["to_convert"]
    assert job["series"]["verified_ok"] == series["to_convert"] and job["series"]["not_verified"] == 0
    for entry in series["series"]:
        assert entry["verified"] is True and entry["status"] == "ok"
        assert os.path.isfile(entry["ome_tiff"]) and os.path.isfile(entry["record"])
        with open(entry["record"], encoding="utf8") as fh:
            assert json.load(fh)["status"] == "ok"
    real.series = series["series"]


def test_read_records(real):
    assert real.series, "no conversion to read the records of"
    base = real.series[0]["out_base"]

    async def work(call):
        read = {what: await call("improc_read_records", config_file=real.config, what=what)
                for what in ("overview", "run_log", "run_config")}
        read["record"] = await call("improc_read_records", config_file=real.config, what="series_record", name=base)
        read["full"] = await call("improc_read_records", config_file=real.config, what="series_record", name=base,
                                  full=True)
        read["summary"] = await call("improc_read_records", _error=True, config_file=real.config, what="summary")
        read["log"] = await call("improc_read_records", _error=True, config_file=real.config,
                                 what="conversion_log")
        return read

    read = real.talk(work)
    print(show({k: read[k] for k in ("overview", "record", "run_log")}))
    present = read["overview"]["files_present"]
    assert present["run.log"] and present["run_config.used.yaml"] and present["catalog_series.csv"]
    assert not present["reports/summary.json"] and not present["reports/conversion_log.csv"]
    assert read["overview"]["series"]["verified_ok"] == len(real.series)
    assert "report step" in read["summary"] and "report step" in read["log"]
    assert "Etc/UTC" in read["run_config"]["text"]

    record = read["record"]
    assert record["status"] == "ok" and record["verified"] is True
    content = record["record_content"]
    assert content["status"] == "ok"
    assert os.path.normcase(os.path.realpath(content["source"])) == os.path.normcase(real.source)
    assert len(json.dumps(read["full"]["record_content"])) >= len(json.dumps(content))
    # ImProc installed from a clone names its commit in the records; installed from a wheel it names none
    commit = content["versions"]["git_commit"]
    if IMPROC_COMMIT == "none":
        assert commit is None, f"the record names commit {commit!r}, but ImProc is installed from a wheel"
    elif IMPROC_COMMIT:              # a clone with changed files names "<commit>-dirty": not the commit under test
        assert commit and len(commit) >= 7 and IMPROC_COMMIT.startswith(commit), \
            f"the record names commit {commit!r}, not {IMPROC_COMMIT}"
    elif commit is not None:
        name = commit.removesuffix("-dirty")
        assert len(name) >= 7 and set(name) <= set("0123456789abcdef"), f"the record names commit {commit!r}"
    log = "\n".join(read["run_log"]["last_lines"])
    assert f"lmproc {content['versions']['lmproc']} git {commit}" in log


def test_verify_output(real):
    async def work(call):
        good = await ended(call, await call("improc_verify_output", target=real.out, wait_seconds=50))
        empty = await ended(call, await call("improc_verify_output", target=real.checks, wait_seconds=50))
        return good, empty

    good, empty = real.talk(work)
    assert good["state"] == "finished" and good["exit_code"] == 0 and good["ok"] is True
    # a folder without a manifest: nothing was checked, and that is not reported as a success
    assert empty["state"] == "finished" and empty["exit_code"] == 2 and empty["ok"] is False


def test_verify_series(real):
    assert real.series, "no conversion to check"
    entry = real.series[0]
    other = next((e for e in real.series if e["series"] != entry["series"]), None)

    async def work(call):
        good = await ended(call, await call(
            "improc_verify_series", source=real.source, series=int(entry["series"]), ome_tiff=entry["ome_tiff"],
            out=os.path.join(real.checks, "same"), wait_seconds=50))
        bad = None
        if other:                    # the OME-TIFF of one series against another series of the file
            bad = await ended(call, await call(
                "improc_verify_series", source=real.source, series=int(other["series"]),
                ome_tiff=entry["ome_tiff"], out=os.path.join(real.checks, "other"), wait_seconds=50))
        return good, bad

    good, bad = real.talk(work)
    assert good["state"] == "finished" and good["exit_code"] == 0 and good["ok"] is True
    if bad is not None:
        assert bad["state"] == "finished" and bad["exit_code"] in (1, 2) and bad["ok"] is False


def test_changed_output_is_reported(real):
    """A byte changed in a converted file: ImProc's check fails, and the server passes that on."""
    assert real.series, "no conversion to check"
    copy = os.path.join(real.root, "copy")
    import shutil
    shutil.copytree(real.out, copy)
    victim = next(os.path.join(folder, name) for folder, _, names in os.walk(copy) for name in names
                  if name.endswith(".ome.tif"))
    with open(victim, "r+b") as fh:
        fh.seek(os.path.getsize(victim) // 2)
        byte = fh.read(1)
        fh.seek(-1, os.SEEK_CUR)
        fh.write(bytes([byte[0] ^ 0xFF]))

    async def work(call):
        return await ended(call, await call("improc_verify_output", target=copy, wait_seconds=50))

    job = real.talk(work)
    assert job["state"] == "finished" and job["exit_code"] == 1 and job["ok"] is False
    assert os.path.basename(victim) in "\n".join(job["console_tail"])


def test_cancel(real):
    async def work(call):
        job = await call("improc_convert", config_file=real.config, force=True, wait_seconds=0)
        assert job["state"] == "running", show(job)
        stopped = await call("improc_cancel_job", job_id=job["job_id"])
        status = await call("improc_job_status", job_id=job["job_id"])
        # the command has really ended: its lock on work_dir is free, so the next run is not refused
        after = await ended(call, await call("improc_catalog", config_file=real.config, wait_seconds=50))
        return stopped, status, after

    stopped, status, after = real.talk(work)
    print(show(stopped))
    assert stopped["state"] == "cancelled" and stopped["ok"] is False
    assert status["state"] == "cancelled" and status["ok"] is False
    assert after["state"] == "finished" and after["exit_code"] == 0


def test_job_goes_on_when_the_client_is_closed(real):
    async def start(call):
        job = await call("improc_convert", config_file=real.config, force=True, wait_seconds=1)
        assert job["state"] == "running", show(job)
        return job

    job = real.talk(start)                       # the client and its server are closed here
    # what lies there is of earlier runs, and is not counted as done by this one
    counts = job["series"]
    assert counts["verified_ok"] == 0 and counts["failed_records_total"] == 0
    assert sum(counts["records_of_earlier_runs"].values()) == counts["to_convert"] == len(real.series)
    with open(os.path.join(real.state, job["job_id"], "job.json"), encoding="utf8") as fh:
        method = json.load(fh)["start"]["method"]
    print("start.method:", method)
    assert method in (("breakaway", "wmi") if sys.platform == "win32" else ("session",))

    async def later(call):
        end = await ended(call, {"job_id": job["job_id"], "state": "running"})
        series = await call("improc_read_records", config_file=real.config, what="series_status")
        return end, series

    end, series = real.talk(later)               # a server started later finds the job and its result
    assert end["state"] == "finished" and end["exit_code"] == 0 and end["ok"] is True
    assert end["start"]["method"] == method
    assert end["series"]["records_written_by_this_job"] == {"ok": len(real.series)}
    assert end["plain_success"] is True and "later_run" not in end
    assert series["verified_ok"] == series["to_convert"] == len(real.series)
