"""
The server against the real ImProc, through the MCP SDK client, on two public Leica files: a small one, and one with
fluorescence lifetimes, which is analysed. A made-up Zeiss file shows the pixel size that ImProc before 1.4.1 gets wrong.

These tests run only when IMPROC_MCP_REAL_SERVER holds the path of the improc-mcp program of an environment
that has ImProc with Java and Bio-Formats (see README, Tests). The client starts that program by its path,
without an activated environment and with only the environment variables the SDK passes on, as a client
application does. The tests run in the order they are written; each one starts a server of its own on the same
folders, so every later test also reads what an earlier server left. The last tests have folders of their own.

Every statement about a conversion is taken from what ImProc wrote: its exit code and its conversion records.
"""
import ast
import csv
import datetime as dt
import json
import os
import re
import shutil
import subprocess
import sys
import time

import anyio
import pytest
import yaml

import made_up_czi
from improc_mcp import api, records
from mcp import ClientSession, StdioServerParameters, stdio_client
from public_files import LIFETIME, SMALL, fetch

SERVER = os.environ.get("IMPROC_MCP_REAL_SERVER")
pytestmark = pytest.mark.skipif(not SERVER, reason="IMPROC_MCP_REAL_SERVER is not set: no real ImProc to test with")

IMPROC_VERSIONS = ("1.4.2", "1.4.1", "1.4.0", "1.3.1")         # one of them must be installed; the server is for the first one
# A version of ImProc that is being prepared, for example "1.5.0", when the environment has one: the server is not for it, and says so
PREPARED = os.environ.get("IMPROC_MCP_REAL_PREPARED")
RIGHT = ("1.4.2", "1.4.1") + ((PREPARED,) if PREPARED else ())            # these give every image its pixel size
# The commit of the ImProc clone under test (the workflow sets it from the clone at the tag); the records must
# then name it. Without it the records may name any commit, or none (ImProc installed from a wheel: "git None"),
# and run.log must name the same. With the value "none" (the workflow's wheel install) they must name none.
IMPROC_COMMIT = os.environ.get("IMPROC_MCP_REAL_COMMIT", "")

# A folder with an earlier ImProc, whose outputs the installed one goes on with:
# python -m pip install --no-deps --target <folder> improc-microscopy==1.4.0
EARLIER = os.environ.get("IMPROC_MCP_REAL_EARLIER")
# The Bio-Formats file of that version, when the environment holds another release (ImProc 1.5 brings its own); None: that of the environment
EARLIER_JAR = os.environ.get("IMPROC_MCP_REAL_EARLIER_JAR")

JOB_LIMIT_S = 900            # the longest one command of ImProc may take here


class Real:
    def __init__(self, base, name=SMALL, path=None):
        """`name`: the public file (public_files.py), or that of a made-up .czi file; `path`: the PATH that the client gives to the server, None: that of the
        tests."""
        self.env = {"PATH": path} if path else None
        self.root = os.path.realpath(base / "root")
        self.state = os.path.realpath(base / "state")
        self.data = os.path.join(self.root, "data")
        self.out = os.path.join(self.root, "out")
        self.checks = os.path.join(self.root, "checks")
        self.config = os.path.join(self.root, "pipeline.yaml")
        for folder in (self.data, self.out, self.checks):
            os.makedirs(folder)
        self.source = os.path.join(self.data, name)
        if name.endswith(".czi"):
            made_up_czi.write(self.source)
        else:
            fetch(name, self.source)
        self.series = []         # entries of series_status after the conversion

    def talk(self, work, env=None):
        """Run `work(call)` in a client session of its own; call(tool, **arguments) returns what the tool gave. env: variables that
        the client gives to the server."""
        params = StdioServerParameters(command=SERVER, args=["--root", self.root, "--state-dir", self.state],
                                       env=env or self.env)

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


def only_the_version_is_a_problem(env):
    """An earlier ImProc works too; the answer names it as the one problem, with what it gets wrong."""
    assert env["matrix_calculation_works"] is True
    if env["improc_version"] == IMPROC_VERSIONS[0]:
        assert env["ok"] is True and env["problems"] == []
    elif env["improc_version"] == PREPARED:
        assert env["ok"] is False
        assert env["problems"] == [f"ImProc {PREPARED} is installed; this server is for ImProc {IMPROC_VERSIONS[0]}"]
    else:
        assert env["ok"] is False and len(env["problems"]) == 1
        assert env["problems"][0].startswith(f"ImProc {env['improc_version']} is installed; this server is for ImProc 1.4.2 (it was tested with ")
        assert ("converts some images wrongly with the status ok" in env["problems"][0]) is (env["improc_version"] not in RIGHT)
        assert ("lost some bytes among its pixels" in env["problems"][0]) is (env["improc_version"] == "1.4.1")


def plain(job):
    """Whether a run is a plain success, or would be one but for an earlier ImProc, which the answer then names."""
    reasons = job["exit_code_meaning"].split("NOT A PLAIN SUCCESS: ")[1:]
    if job["improc_version"] in RIGHT:
        assert "improc_version_problem" not in job
        return job["plain_success"] is True and not reasons
    assert job["plain_success"] is False and "converts some images wrongly with the status ok" in job["improc_version_problem"]
    assert sum("(see improc_version_problem)" in reason for reason in reasons) == 1
    return len(reasons) == 1


def test_environment(real):
    async def work(call):
        return await call("improc_environment")

    env = real.talk(work)
    print(show(env))
    assert env["improc_version"] in (*IMPROC_VERSIONS, PREPARED) and env["java_and_bioformats_present"] is True
    only_the_version_is_a_problem(env)
    assert env["roots"] == [real.root]
    # the server was started by its path: ImProc's Python is the one of that environment
    assert os.path.normcase(os.path.realpath(env["prefix"])) in os.path.normcase(os.path.realpath(SERVER))


def texts_of(folder):
    """Every text in the Python files below `folder`, as Python puts it together; "{}" stands for each value in an f-string."""
    texts = set()
    for at, _, names in os.walk(folder):
        for name in names:
            if name.endswith(".py"):
                with open(os.path.join(at, name), encoding="utf8") as fh:
                    nodes = list(ast.walk(ast.parse(fh.read())))
                texts |= {n.value for n in nodes if isinstance(n, ast.Constant) and isinstance(n.value, str)}
                texts |= {"".join(v.value if isinstance(v, ast.Constant) else "{}" for v in n.values)
                          for n in nodes if isinstance(n, ast.JoinedStr)}
    return texts


def test_the_words_that_the_server_looks_for(real):
    """The answers rest on words in the lines and tables of ImProc. When ImProc says one of them otherwise, the server misses the
    line without an error: so each of them has to stand in the code of the version that the server is for."""
    async def work(call):
        return await call("improc_environment")

    env = real.talk(work)
    if env["improc_version"] not in RIGHT:
        pytest.skip("the words are those of ImProc 1.4.1 and later")
    code = "import improc, lmproc, os; print(*(os.path.dirname(os.path.abspath(m.__file__)) for m in (improc, lmproc)), sep='\\n')"
    folders = subprocess.run([env["executable"], "-I", "-c", code], capture_output=True, text=True, check=True).stdout.splitlines()
    texts = set().union(*map(texts_of, folders))
    begins, parts = "the source file ", ("is incomplete", "cannot be converted as it is")      # put together in lmproc/complete.py
    assert (api.CUT_LINE, api.WHOLE_LINE) == tuple(begins + part for part in parts)
    words = [begins + "{}: {}", *parts, api.SUSPECT_LINE, "series not converted", api.HEAP_MAY_FAIL, api.TABLE_NOT_USED[0], *api.IN_THE_RECORDS, api.OWN_ERROR,
             api.OWN_STOP, api.EARLIER_RUN, "provenance manifest: ", "NOT rendered because their conversion is not verified",
             "render: no PNG of ", ": not-verified (", "conversion status ", api.REPLACED_LINE, "status {}", "WARNING convert: ",
             "qa_full_run: WARNING: ", "  WARNING the source: ", "  pixels of the source: NOT CONFIRMED", "; the checked file has none",
             "; channels {} not compared: ", "not compared: the {} states none", "  time between time points: NOT CHECKED",
             "earlier_images.csv", "ERROR {} in {} is that of an earlier run and could not be replaced",
             records.NO_SERIES, records.THUMBNAIL, *records.WITHOUT_PIXELS, *records.PHOTOS, records.OWN_OUTPUT, records.OTHER_SOURCE, *records.OUTPUT_FAULTS,
             "output_bytes", "pixel_size_compared_later", records.SOURCE_REFUSED, records.SUSPECT_REFUSED, records.NOT_CONVERTED, records.WRONG_PIXEL_SIZE, records.CUT_PHOTO,
             *records.LOOK_AT, records.NO_DATE, records.TOO_LONG, records.OTHER_PART]
    if env["improc_version"] == PREPARED:              # words that no released version has yet
        words += [api.TABLE_NOT_USED[1], records.OTHER_SIZE, records.OTHER_SIZE_FILE, "duplicate_check", records.OTHER_FILES]
    words += ["second_decoder", "identical", "not compared"]
    if "bioformats_tested" in env:                     # an ImProc after 1.4.1, which brings its own Bio-Formats
        words += ["lmproc verify: WARNING: ", "reads the files with Bio-Formats "]
        assert env["bioformats_jar_is_the_tested_file"] is True
    assert [w for w in words if not any(w in text for text in texts)] == []
    for pattern in (api.UNDATED, api.STOP_LINE):
        assert any(pattern.match(text.replace("{}", "3")) for text in texts), pattern.pattern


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
    assert [os.path.basename(r["path"]) for r in series["rows"]] == [SMALL] * series["rows_total"]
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


def test_an_output_with_another_size(real):
    """The status is that of ImProc 1.4.1 itself; its earlier versions compare the size in the step convert only."""
    assert real.series, "no conversion to check"
    victim = real.series[0]["ome_tiff"]
    size = os.path.getsize(victim)
    with open(victim, "ab") as fh:
        fh.write(b"more")

    async def work(call):
        job = await ended(call, await call("improc_convert", config_file=real.config, steps="report", wait_seconds=50))
        log = await call("improc_read_records", config_file=real.config, what="conversion_log")
        status = await call("improc_read_records", config_file=real.config, what="series_status")
        return job, log, status

    try:
        job, log, status = real.talk(work)
    finally:
        os.truncate(victim, size)
    of_141 = job["improc_version"] in RIGHT
    assert job["state"] == "finished" and job["exit_code"] == (1 if of_141 else 0), show(job)
    assert job["plain_success"] is False and "OUTPUT CHANGED: of 1 series" in job["exit_code_meaning"]
    assert [r["status"] for r in log["rows"]].count("OUTPUT_CHANGED") == (1 if of_141 else 0)
    assert status["by_status"]["OUTPUT_CHANGED"] == 1 and status["verified_ok"] == len(real.series) - 1
    assert [e["ome_tiff"] for e in status["series"] if e["status"] == "OUTPUT_CHANGED"] == [victim]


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
    assert plain(end) and "later_run" not in end
    assert series["verified_ok"] == series["to_convert"] == len(real.series)


# ------------------------------------------------- calculations: the fits and figures of the step analyse
def path_of_a_workstation(folder):
    """The PATH of a Windows computer that has no OpenMP library of LLVM, and another program with a library of the same name
    instead. The MKL of ImProc's conda environment needs libomp.dll, which it finds only on the PATH. The computers of GitHub
    have LLVM on it, so a server that forgets the folders of the environment would pass there and crash elsewhere."""
    other = os.path.join(str(folder), "another program")
    os.makedirs(other)
    shutil.copy(os.path.join(os.environ["SystemRoot"], "System32", "version.dll"), os.path.join(other, "libomp.dll"))
    return os.pathsep.join([other] + [p for p in os.environ["PATH"].split(os.pathsep) if p and not any(
        os.path.isfile(os.path.join(p, name)) for name in ("libomp.dll", "libiomp5md.dll"))])


@pytest.fixture(scope="module")
def lifetime(tmp_path_factory):
    path = path_of_a_workstation(tmp_path_factory.mktemp("path")) if sys.platform == "win32" else None
    return Real(tmp_path_factory.mktemp("lifetime"), LIFETIME, path=path)


def test_the_environment_can_calculate(lifetime):
    async def work(call):
        return await call("improc_environment")

    env = lifetime.talk(work)
    print(show(env))
    only_the_version_is_a_problem(env)


def test_render_and_analyse(lifetime):
    """The step analyse fits lifetimes and draws figures, both with matrices. Few settings of the fits, to save time."""
    async def make(call):
        return await call("improc_new_config", config_file=lifetime.config, sources=[lifetime.data],
                          output_root=lifetime.out, timezone="Etc/UTC")

    lifetime.talk(make)
    with open(lifetime.config, encoding="utf8") as fh:
        config = yaml.safe_load(fh)
    config["analysis"] = {"output_root": None, "flim": {"fit": {
        "models": [1], "tail_models": [1], "irf_models": ["gaussian"], "n_starts": 1, "max_starts": 1, "n_workers": 1}}}
    with open(lifetime.config, "w", encoding="utf8") as fh:
        yaml.safe_dump(config, fh, sort_keys=False)

    async def work(call):
        job = await ended(call, await call("improc_convert", config_file=lifetime.config,
                                           steps="catalog,convert,render,analyse", wait_seconds=50))
        check = await ended(call, await call("improc_verify_output", target=lifetime.out, wait_seconds=50))
        qa = await ended(call, await call("improc_qa", config_file=lifetime.config, wait_seconds=50))
        return job, check, qa

    job, check, qa = lifetime.talk(work)
    assert job["state"] == "finished" and job["exit_code"] == 0, job["exit_code_meaning"]
    assert job["ok"] is True and plain(job) and job["series"]["verified_ok"] == 1
    made = [name for folder, _, names in os.walk(lifetime.out) if os.path.basename(folder) == "analysis" for name in names]
    print(show(sorted(made)))
    for end in ("__flim_fits.csv", "__flim_fit_ch1.png", "__flim_fastflim_ch1.png"):
        assert sum(name.endswith(end) for name in made) == 1, f"no file {end} of the analysis"
    assert check["exit_code"] == 0 and check["ok"] is True, check["exit_code_meaning"]
    assert qa["exit_code"] == 0 and qa["ok"] is True, qa["exit_code_meaning"]


def test_what_the_check_of_a_full_run_does_not_notice(tmp_path):
    """The answer about exit code 0 names these: a table beside a figure and a source file that are gone."""
    small = Real(tmp_path)

    async def work(call):
        await call("improc_new_config", config_file=small.config, sources=[small.data], output_root=small.out, timezone="Etc/UTC")
        run = await ended(call, await call("improc_convert", config_file=small.config, steps="catalog,convert,render,analyse",
                                           wait_seconds=50))
        assert run["exit_code"] == 0, run["exit_code_meaning"]
        made = [os.path.join(folder, name) for folder, _, names in os.walk(small.out) for name in names
                if os.path.basename(folder) in ("analysis", "png")]
        gone = [next(p for p in made if p.endswith("_intensity.csv")),                     # not noticed
                next(p for p in made if p.endswith("_intensity.png")), next(p for p in made if "/png/" in p.replace(os.sep, "/")),
                *(os.path.join(folder, name) for folder, _, names in os.walk(small.data) for name in names)]     # the source
        seen = []
        for path in gone:
            os.rename(path, path + "_kept")
            seen.append((await ended(call, await call("improc_qa", config_file=small.config, wait_seconds=50)),
                         await ended(call, await call("improc_verify_output", target=small.out, wait_seconds=50))))
            os.rename(path + "_kept", path)
        return seen, run

    (table, figure, png, *source), run = small.talk(work)
    if run["improc_version"] not in RIGHT:
        pytest.skip("1.4.0 does not miss a PNG of render, 1.3.1 no figure either")
    knows = any('"source_files_not_there"' in line for line in table[0]["console_tail"])        # a version after 1.4.2 that finds the table
    assert [qa["exit_code"] for qa, _ in (table, figure, png)] == [int(knows), 1, 1], [qa["exit_code_meaning"] for qa, _ in (table, figure, png)]
    assert [check["exit_code"] for _, check in (table, figure, png)] == [1, 1, 1]
    assert source and all(qa["exit_code"] == 0 for qa, _ in source)
    assert knows or "improc_verify_output names such a file of the output" in table[0]["exit_code_meaning"]


def test_analyse_of_a_series_that_was_never_converted(tmp_path):
    """Every version ends with exit code 0. ImProc 1.4.0 and later give a warning, 1.3.1 says nothing of the series: the server finds it
    by the same selection as ImProc."""
    small = Real(tmp_path)

    async def work(call):
        await call("improc_new_config", config_file=small.config, sources=[small.data], output_root=small.out,
                   timezone="Etc/UTC")
        first = await ended(call, await call("improc_convert", config_file=small.config, steps="catalog,convert", limit=1,
                                             wait_seconds=50))
        series = (await call("improc_read_records", config_file=small.config, what="series_status"))["series"]
        runs = [await ended(call, await call("improc_convert", config_file=small.config, steps="analyse",
                                             match_base="^" + entry["out_base"].upper() + "$", wait_seconds=50))
                for entry in series]
        return first, series, runs

    first, series, runs = small.talk(work)
    assert first["exit_code"] == 0 and plain(first), first["exit_code_meaning"]
    assert [entry["verified"] for entry in series].count(True) == 1 and len(series) > 1
    for entry, run in zip(series, runs):
        assert run["exit_code"] == 0 and plain(run) is entry["verified"], run["exit_code_meaning"]
        assert ("1 series that this run selected have no verified OME-TIFF" in run["exit_code_meaning"]) is not entry["verified"]


def pixel_size(entry):
    """PhysicalSizeX in the OME-TIFF of an entry of series_status."""
    with open(entry["ome_tiff"], "rb") as fh:
        return float(re.search(rb'PhysicalSizeX="([^"]+)"', fh.read())[1])


def test_the_pixel_size_of_a_made_up_palm_image(tmp_path):
    """The size in the OME-TIFF is the one that the file states. ImProc before 1.4.1 writes that of the camera pixel, ten times too
    large, and calls the image ok; its own check does not see it. Then the answer about the run must say so."""
    palm = Real(tmp_path, "made_up_palm.czi")

    async def work(call):
        await call("improc_new_config", config_file=palm.config, sources=[palm.data], output_root=palm.out, timezone="Etc/UTC")
        job = await ended(call, await call("improc_convert", config_file=palm.config, wait_seconds=50))
        entry, = (await call("improc_read_records", config_file=palm.config, what="series_status"))["series"]
        check = await ended(call, await call("improc_verify_series", source=palm.source, series=0, ome_tiff=entry["ome_tiff"],
                                             out=palm.checks, wait_seconds=50))
        return job, entry, check, await call("improc_read_records", config_file=palm.config)

    job, entry, check, overview = palm.talk(work)
    assert job["exit_code"] == 0 and plain(job) and job["series"]["verified_ok"] == 1, job["exit_code_meaning"]
    assert check["exit_code"] == 0, check["exit_code_meaning"]
    right = entry["improc_version"] in RIGHT
    assert pixel_size(entry) == pytest.approx(made_up_czi.RIGHT_UM if right else made_up_czi.CAMERA_PIXEL_UM)
    assert ("converted_by_earlier_version" in overview) is not right


def test_a_file_that_lost_bytes_among_its_pixels(tmp_path):
    """ImProc 1.4.2 refuses it. 1.4.1 makes an image with the status ok: the answer about its run then holds improc_version_note."""
    palm = Real(tmp_path, "made_up_palm.czi")
    made_up_czi.write_with_lost_bytes(palm.source)

    async def work(call):
        await call("improc_new_config", config_file=palm.config, sources=[palm.data], output_root=palm.out, timezone="Etc/UTC")
        return await ended(call, await call("improc_convert", config_file=palm.config, wait_seconds=50))

    job = palm.talk(work)
    before = tuple(map(int, re.findall(r"\d+", job["improc_version"])[:3])) < (1, 4, 2)
    assert job["exit_code"] == int(not before), job["exit_code_meaning"]
    assert ("SOURCE INCOMPLETE" in job["exit_code_meaning"]) is not before
    assert job["series"]["verified_ok"] == int(before)
    assert ("lost some bytes among its pixels" in job.get("improc_version_note", "")) is (job["improc_version"] == "1.4.1")


def test_a_copy_that_states_another_pixel_size(tmp_path):
    """ImProc up to 1.4.2 converts one of two files with the same pixels, 1.5 both; 1.4.1 says nothing of the other size."""
    archive = Real(tmp_path, "made_up_palm.czi")
    made_up_czi.write(os.path.join(archive.data, "other_size.czi"), camera_pixel_um=0.2)

    async def work(call):
        await call("improc_new_config", config_file=archive.config, sources=[archive.data], output_root=archive.out, timezone="Etc/UTC")
        return [await ended(call, await call("improc_convert", config_file=archive.config, steps=steps, wait_seconds=50))
                for steps in ("catalog,convert", "convert")]

    jobs = archive.talk(work)
    if jobs[0]["improc_version"] not in RIGHT:
        pytest.skip("an earlier version gives such an image a wrong size, and its runs are no plain success anyway")
    for job in jobs:
        assert job["exit_code"] == 0 and job["ok"] is True and job["plain_success"] is False
        assert job["other_pixel_sizes"]["series_total"] == 1 and "ANOTHER PIXEL SIZE IN A COPY" in job["exit_code_meaning"]
        said = job["other_pixel_sizes"]["series"][0]
        assert "0.02 um" in said["duplicate_check"] and said["both_converted"] is (job["improc_version"] == PREPARED)
        assert job["series"]["verified_ok"] == (2 if said["both_converted"] else 1)


def test_an_image_that_is_converted_again_after_the_report(tmp_path):
    """All steps, then a new copy with another pixel size and the default steps: the pictures are moved aside, and the table of the
    report still has the earlier size. Both answers say it. An image whose source is gone stays, and the overview names it."""
    archive = Real(tmp_path, "one.czi")
    second = os.path.join(archive.data, "two.czi")
    made_up_czi.write(second, slope=5)

    async def work(call):
        async def run(**options):
            return await ended(call, await call("improc_convert", config_file=archive.config, wait_seconds=50, **options))

        async def read(what="overview"):
            return await call("improc_read_records", config_file=archive.config, what=what)
        await call("improc_new_config", config_file=archive.config, sources=[archive.data], output_root=archive.out, timezone="Etc/UTC")
        first = await run(steps="catalog,convert,render,report")
        fresh = await read("conversion_log")
        time.sleep(1.1)                                                       # the records have whole seconds
        made_up_czi.write(second, slope=5, camera_pixel_um=0.4)
        again = await run()
        old = await read("conversion_log")
        os.remove(second)
        await run()
        return first, fresh, again, old, await read()

    first, fresh, again, old, overview = archive.talk(work)
    assert first["exit_code"] == 0 and "PICTURES MOVED ASIDE" not in first["exit_code_meaning"], first["exit_code_meaning"]
    assert "OUT OF DATE" not in fresh["note"] and "OUT OF DATE: 1 conversion record(s)" in old["note"]
    assert again["exit_code"] == 0
    # an ImProc before 1.4.1 leaves the pictures in their place, without a word: it has no such line
    assert ("PICTURES MOVED ASIDE" in again["exit_code_meaning"]) is (again["improc_version"] in RIGHT), again["exit_code_meaning"]
    kept = overview["ome_tiffs_not_in_the_catalogue"]
    assert kept["files_total"] == 1 and os.path.basename(kept["files"][0]).startswith("two"), kept


def test_two_configurations_with_one_output_root(tmp_path):
    """Two files of the same name in two source folders, one output_root: ImProc puts the image of the second one in the place of the first.
    The run of the first configuration is then no plain success any more, and its series has no verified image."""
    archive = Real(tmp_path, "one.czi")
    other = os.path.join(archive.root, "other")
    os.makedirs(other)
    made_up_czi.write(os.path.join(other, "one.czi"), slope=90)
    configs = [(archive.config, archive.data), (os.path.join(archive.root, "second.yaml"), other)]

    async def work(call):
        jobs = []
        for n, (config, data) in enumerate(configs):
            await call("improc_new_config", config_file=config, sources=[data], output_root=archive.out, timezone="Etc/UTC",
                       work_dir=os.path.join(archive.root, f"work{n}"))
            jobs.append(await ended(call, await call("improc_convert", config_file=config, wait_seconds=50)))
        return (*jobs, await call("improc_job_status", job_id=jobs[0]["job_id"]),
                await call("improc_read_records", config_file=archive.config, what="series_status"))

    first, second, now, status = archive.talk(work)
    if first["improc_version"] not in RIGHT:
        pytest.skip("a run of an earlier version on such an image is no plain success anyway")
    assert plain(first), first["exit_code_meaning"]
    # an ImProc after 1.4.2 has a warning of its own for it as well
    assert second["ok"] is True and second["plain_success"] is False and "SOURCE FILES REPLACED: 1 " in second["exit_code_meaning"]
    assert second["replaced_images_of_other_sources"]["series"][0]["replaced_image_of"] == os.path.join(archive.data, "one.czi")
    assert now["plain_success"] is False and "OUTPUT NOT THERE NOW: 1 series" in now["exit_code_meaning"]
    assert [e["status"] for e in status["series"]] == ["RECORD_OF_ANOTHER_SOURCE"]




def read_from_disk(work_dir):
    """The status of each series that the catalogue marks to convert, from its record and its OME-TIFF, without the server's code."""
    found = {}
    with open(os.path.join(work_dir, "catalog_series.csv"), encoding="utf-8-sig", newline="") as fh:
        for row in csv.DictReader(fh):
            if row["action"] == "convert":
                record = row["out_tif"].replace("/tif/", "/meta/").replace(".ome.tif", ".conversion.json")
                status = "NO_RECORD"
                if os.path.exists(record):
                    with open(record, encoding="utf8") as text:
                        status = json.load(text)["status"]
                    if status == "ok" and not os.path.exists(row["out_tif"]):
                        status = "OUTPUT_MISSING"
                found[row["out_base"]] = status
    return found


@pytest.mark.skipif(os.name == "nt", reason="the reading of the disk splits the paths at /")
def test_a_history_of_damaged_removed_and_repeated_files(tmp_path):
    """A small fixed part of a trial with random jobs. After each run the counts of the answer are those of the disk, and a plain
    success is one: every source file that is there has its image."""
    archive = Real(tmp_path, "one.czi")
    path = {name: os.path.join(archive.data, name) for name in ("one.czi", "two.czi", "copy.czi", "broken.czi")}
    made_up_czi.write(path["two.czi"], slope=3)
    shutil.copy(path["one.czi"], path["copy.czi"])
    with open(path["broken.czi"], "wb") as fh:
        fh.write(b"this is no image\n" * 9)

    async def work(call):
        await call("improc_new_config", config_file=archive.config, sources=[archive.data], output_root=archive.out, timezone="Etc/UTC")

        async def run(steps, plain_success, code=0, **options):
            job = await ended(call, await call("improc_convert", config_file=archive.config, steps=steps, wait_seconds=50, **options))
            assert (job["exit_code"], job["plain_success"]) == (code, plain_success), job["exit_code_meaning"]
            await same()
            return job

        async def same():
            disk = read_from_disk(os.path.join(archive.out, "_pipeline"))
            answer = await call("improc_read_records", config_file=archive.config, what="series_status")
            assert {entry["out_base"]: entry["status"] for entry in answer["series"]} == disk
            counts = (await call("improc_read_records", config_file=archive.config))["series"]
            assert counts["verified_ok"] == list(disk.values()).count("ok")
            assert sum(counts["by_status"].values()) == counts["to_convert"] == len(disk)
            return disk

        first = await run("catalog,convert", False, code=1)
        if first["improc_version"] not in RIGHT:
            return False
        assert first["series"]["verified_ok"] == 2 and first["unreadable_source_files"]["source_files_total"] == 1
        # exit code 0, for this step had nothing to do with the broken file: it has no image all the same
        again = await run("convert", False)
        assert "LACKS PART OF THE SOURCES: 1 source file(s) that could not be opened" in again["exit_code_meaning"]
        os.remove(path["broken.czi"])
        await run("catalog,convert", True)
        entry = (await call("improc_read_records", config_file=archive.config, what="series_status"))["series"][0]
        os.remove(entry["ome_tiff"])
        assert sorted((await same()).values()) == ["OUTPUT_MISSING", "ok"]
        await run("catalog,convert", True)
        made_up_czi.write(path["broken.czi"], slope=5)                      # the file, copied again
        last = await run("catalog,convert,report", True, jobs=2)
        assert last["series"]["verified_ok"] == last["series"]["to_convert"] == 3
        return True

    if not archive.talk(work):
        pytest.skip("the runs of an earlier version are no plain success anyway")


@pytest.mark.skipif(not EARLIER, reason="IMPROC_MCP_REAL_EARLIER is not set: no earlier ImProc to upgrade from")
def test_an_upgrade_from_an_earlier_version(tmp_path):
    """The steps of the README, After an upgrade of ImProc, with the outputs of a real earlier version: two images with a wrong pixel
    size, of which one loses its source file, and a Leica file that was converted rightly."""
    archive = Real(tmp_path, "made_up_palm.czi")
    gone = os.path.join(archive.data, "gone.czi")
    made_up_czi.write(gone, slope=11)
    fetch(SMALL, os.path.join(archive.data, SMALL))
    wrong, right = made_up_czi.CAMERA_PIXEL_UM, made_up_czi.RIGHT_UM

    def run(steps, env=None):
        """The answer about a run, and the records after it: all of them, and the two .czi images by the name of their file."""
        async def work(call):
            job = await ended(call, await call("improc_convert", config_file=archive.config, steps=steps, wait_seconds=50))
            return job, await call("improc_read_records", config_file=archive.config, what="series_status")
        job, status = archive.talk(work, env)
        return job, status, {os.path.basename(e["source"]): e for e in status["series"] if e["source"].endswith(".czi")}

    async def begin(call):
        await call("improc_new_config", config_file=archive.config, sources=[archive.data], output_root=archive.out, timezone="Etc/UTC")
        return await call("improc_environment")

    old = {"PYTHONPATH": EARLIER, **({"LMPROC_BF_JAR": EARLIER_JAR} if EARLIER_JAR else {})}
    earlier = archive.talk(begin, old)["improc_version"]
    assert earlier in IMPROC_VERSIONS[1:]
    job, status, czi = run("catalog,convert,render", old)
    n = status["verified_ok"]
    assert job["exit_code"] == 0 and job["improc_version"] == earlier and n == status["to_convert"] > 2
    assert [pixel_size(e) for e in czi.values()] == [pytest.approx(wrong)] * 2
    assert status["converted_by_earlier_version"]["series_total"] == n

    # straight after the upgrade no picture is made with a scale bar of the earlier version
    job, status, czi = run("render")
    assert job["exit_code"] == 1 and "ImProc says: STOPPED: ImProc 1.4.0 or an earlier version wrote the catalogue" in job["exit_code_meaning"]
    # step 2: the catalogue of the earlier version does not hold the size that a .czi states; the pixel sizes are not confirmed
    job, status, czi = run("convert")
    assert job["exit_code"] == 0 and job["improc_version"] in RIGHT and job["plain_success"] is False
    assert any("could not be confirmed" in line for line in job["warnings"]["lines"])
    assert status["converted_by_earlier_version"]["series_total"] == n
    # step 3, first the catalogue alone: both images are named, and their records still say ok
    job, status, czi = run("catalog")
    assert job["exit_code"] == 0 and job["plain_success"] is False and "WRONG PIXEL SIZES" in job["exit_code_meaning"]
    assert status["verified_ok"] == n and [pixel_size(e) for e in czi.values()] == [pytest.approx(wrong)] * 2
    # then the image whose source file is there is converted again, and the other one is marked
    os.remove(gone)
    job, status, czi = run("convert")
    assert job["exit_code"] == 1 and "WRONG PIXEL SIZES" in job["exit_code_meaning"]
    assert job["series"]["records_written_by_this_job"] == {"ok": 1, "WRONG_PIXEL_SIZE": 1}
    assert czi["gone.czi"]["status"] == "WRONG_PIXEL_SIZE" and czi["gone.czi"]["verified"] is False
    entry = czi["made_up_palm.czi"]
    assert entry["verified"] is True and entry["improc_version"] in RIGHT and pixel_size(entry) == pytest.approx(right)
    # the images that were right stay as they are
    assert status["verified_ok"] == n - 1 and status["converted_by_earlier_version"]["series_total"] == n - 2
    # a new catalogue does not hold the image without a source file: only the lines of the run name it
    job, status, czi = run("catalog,convert,render")
    assert job["exit_code"] == 1 and list(czi) == ["made_up_palm.czi"] and status["verified_ok"] == status["to_convert"] == n - 1
    assert any(re.search(r"[\\/]gone\b", line) and "WRONG_PIXEL_SIZE" in line for line in job["warnings"]["lines"])
