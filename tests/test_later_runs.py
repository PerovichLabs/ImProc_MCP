"""
The answer about one job after others ran on the same work_dir, the order of jobs, damaged job records, and checks that
stopped early.
"""
import datetime as dt
import json
import os
import subprocess
import sys
import time

import anyio
import pytest

from improc_mcp import _runjob, records
from improc_mcp import api as api_module
from improc_mcp import jobs as jobs_module
from improc_mcp.api import Refused
from improc_mcp.jobs import JobError, JobStore
from improc_mcp.server import INSTRUCTIONS, ToolError, build

from test_job_answers import WAIT, next_second, seen


# ---------------------------------------------------------------- the lines and findings of one job
def test_the_log_lines_of_a_job_stay_its_own(site):
    site.source("a", [("s1", "FAILED_VERIFICATION")])
    site.configure()
    first = site.api.convert(site.config, wait_seconds=WAIT)
    again = site.api.catalog(site.config, wait_seconds=WAIT)
    assert not any("FAILED_VERIFICATION" in line for line in again["run_log_tail"])              # not of the run before
    old = site.api.job_status(first["job_id"], tail_lines=40)
    assert old["run_log_tail"] == first["run_log_tail"] and "run_log_end" not in old              # nor of the one after


def test_a_job_that_wrote_no_log_is_given_none(site, monkeypatch):
    site.source("a", ["s1"])
    site.configure()
    with monkeypatch.context() as patch:
        patch.setenv("FAKE_IMPROC_NO_JAVA", "1")
        first = site.api.convert(site.config, wait_seconds=WAIT)
    assert first["exit_code"] == 2
    assert site.api.convert(site.config, wait_seconds=WAIT)["ok"]
    assert site.api.job_status(first["job_id"])["run_log_tail"] == []


def test_what_is_said_of_a_job_does_not_change_with_later_runs(site):
    site.source("a", ["s1"], check="ends in zeros")
    site.configure()
    marked = site.api.convert(site.config, wait_seconds=WAIT)
    assert marked["plain_success"] is False and "NOT A PLAIN SUCCESS" in marked["exit_code_meaning"]
    site.source("a", [("s1", "CHANGED")])                                           # copied again, now complete
    good = site.api.convert(site.config, wait_seconds=WAIT)
    assert good["plain_success"] is True
    old = site.api.job_status(marked["job_id"])
    assert old["ok"] is True and old["plain_success"] is None                       # not known any more, not true
    assert old["later_run"]["job_id"] == good["job_id"] and "_superseded" in old["later_run"]["note"]

    site.source("b", ["s1"], check="incomplete")
    assert "SOURCE INCOMPLETE" in site.api.convert(site.config, wait_seconds=WAIT)["exit_code_meaning"]
    assert "SOURCE INCOMPLETE" not in site.api.job_status(good["job_id"])["exit_code_meaning"]


def test_a_later_job_that_ran_nothing_changes_nothing(site, monkeypatch):
    site.source("a", ["s1"])
    site.source("b", ["s1"], check="incomplete")
    site.configure()
    run = site.api.convert(site.config, wait_seconds=WAIT)
    with monkeypatch.context() as patch:
        patch.setenv("FAKE_IMPROC_NO_JAVA", "1")
        assert site.api.convert(site.config, wait_seconds=WAIT)["exit_code"] == 2
    late = site.api.job_status(run["job_id"])
    assert "later_run" not in late and "SOURCE INCOMPLETE" in late["exit_code_meaning"]

    # and a run that selected nothing did not look at a source file: that is not its reason for exit code 1
    none = site.api.convert(site.config, match="nothing-of-this-name", wait_seconds=WAIT)
    assert none["exit_code"] == 1 and "SOURCE INCOMPLETE" not in none["exit_code_meaning"]
    assert "earlier run" in none["source_check"]["note"]


def test_a_later_run_by_hand_is_said(site):
    site.source("a", ["s1"])
    site.configure()
    run = site.api.convert(site.config, wait_seconds=WAIT)
    site.source("b", ["s1"])
    subprocess.run([sys.executable, "-m", "lmproc", "--config", site.config, "--steps", "catalog,convert"], check=True,
                   cwd=site.root, stdout=subprocess.DEVNULL)
    late = site.api.job_status(run["job_id"])
    assert late["later_run"]["job_id"] is None and "this server did not start" in late["later_run"]["note"]
    assert "records_written_by_this_job" not in late["series"] and late["plain_success"] is None


def test_a_failed_new_conversion_is_not_waiting(site):
    site.source("a", [("s1", "FAIL_ON_FORCE"), "s2"])
    site.configure(fake_gate=site.gates("catalog", "series_0", "series_1"))
    assert site.api.convert(site.config, wait_seconds=WAIT)["ok"]
    site.gates(close=["series_0", "series_1"])
    again = site.api.convert(site.config, force=True, wait_seconds=0)
    next_second()
    site.gates("series_0")
    part = seen(site, again, lambda d: d["series"]["not_verified"] == 1)
    assert part["series"]["failed_records"][0]["out_base"] == "a_s1"
    assert "waiting_output_moved_aside" not in part["series"]
    site.gates("series_1")
    assert site.api.job_result(again["job_id"], wait_seconds=WAIT)["exit_code"] == 1


# ---------------------------------------------------------------- the jobs themselves
def test_ids_sort_in_the_order_of_the_starts(tmp_path, monkeypatch):
    monkeypatch.setitem(jobs_module._START, jobs_module.START_METHODS[0], lambda runner, folder: None)

    class Clock(dt.datetime):
        @classmethod
        def now(cls, tz=None):                   # a clock that stands still, as one with coarse steps does
            return cls(2025, 1, 1, 10, 0, 0, 999_998, tzinfo=tz)
    monkeypatch.setattr(jobs_module.dt, "datetime", Clock)
    store = JobStore(str(tmp_path / "state"))
    ids = [store.start("qa", ["x"], {})["job_id"] for _ in range(4)]
    assert ids == sorted(set(ids)) and [j["job_id"] for j in store.list()] == ids[::-1]
    assert ids[0].startswith("20250101-100000-") and ids[-1].startswith("20250101-100001-")


def test_one_damaged_job_record_does_not_stop_the_others(site):
    site.source("a", ["s1"])
    site.configure()
    bad = site.api.catalog(site.config, wait_seconds=WAIT)["job_id"]
    open(os.path.join(site.state, bad, "job.json"), "w").close()                    # empty, as after a power cut
    run = site.api.convert(site.config, wait_seconds=WAIT)
    assert run["ok"]
    listed = site.api.list_jobs()
    assert [j["job_id"] for j in listed["jobs"]] == [run["job_id"]] and listed["damaged_job_records"] == [bad]
    with pytest.raises(JobError, match="is damaged"):
        site.api.job_status(bad)


def test_the_lock_of_another_job_is_not_this_jobs(site, monkeypatch):
    site.source("a", ["s1"])
    site.configure(fake_gate=site.gates("catalog"))
    first = site.api.catalog(site.config, wait_seconds=WAIT)
    run = site.api.convert(site.config, wait_seconds=0)
    lock = os.path.join(site.work, _runjob.LOCK_NAME)
    end = time.monotonic() + 40
    while "ImProc runs as process" not in _runjob.lock_text(lock) and time.monotonic() < end:
        time.sleep(0.05)
    assert f"job {run['job_id']}," in _runjob.lock_text(lock)                   # the job, and the number of ImProc itself
    os.remove(os.path.join(site.state, first["job_id"], "exit.json"))              # it never reported its end
    with monkeypatch.context() as patch:
        patch.setattr(jobs_module, "HEARTBEAT_MAX_AGE", -10.0)
        lost = site.api.job_status(first["job_id"])
    assert lost["state"] == "lost" and "command_still_runs" not in lost
    assert site.api.cancel_job(run["job_id"])["state"] == "cancelled"


def test_the_time_in_the_heartbeat_counts_not_that_of_the_file(tmp_path):
    store = JobStore(str(tmp_path))
    folder = tmp_path / "20250101-000000-000000"
    folder.mkdir()
    (folder / "job.json").write_text(json.dumps({"job_id": folder.name, "kind": "qa"}))
    (folder / "heartbeat").write_text(dt.datetime.now(dt.timezone.utc).isoformat())
    os.utime(folder / "heartbeat", (1_000_000_000, 1_000_000_000))                 # the clock of a file server is behind
    assert store.get(folder.name)["state"] == "running"


def test_a_call_never_waits_longer_than_the_limit(site, monkeypatch):
    assert api_module.MAX_WAIT <= 50
    monkeypatch.setattr(api_module, "MAX_WAIT", 1.0)
    site.source("a", ["s1"])
    site.configure(fake_gate=site.gates())
    begun = time.monotonic()
    run = site.api.convert(site.config, wait_seconds=600)
    assert run["state"] == "running" and time.monotonic() - begun < 30
    site.api.cancel_job(run["job_id"])


# ---------------------------------------------------------------- checks
def check(site, kind, code):
    """The answer about a check whose command is this Python code."""
    return site.api._start(kind, [sys.executable, "-c", code], WAIT)


def test_a_damaged_ome_tiff_is_not_verified(site):
    """ImProc ends the check of one series with a traceback when the OME-TIFF cannot be decoded."""
    run = check(site, "verify_series", "raise ValueError('corrupt tile')")
    assert run["exit_code"] == 1 and run["exit_code_meaning"].startswith("not verified")
    assert "not a result" not in run["exit_code_meaning"] and "damaged" in run["exit_code_meaning"]
    # but when Python or Java did not start, or a part is missing, no file was read
    for code in ("import sys; sys.exit('Error occurred during initialization of VM')", "import no_such_module_of_improc"):
        assert "not a result" in check(site, "verify_series", code)["exit_code_meaning"]


def test_a_stopped_check_says_nothing_about_series(site):
    run = site.api._start("verify_output", [sys.executable, "-c", "import time; time.sleep(60)"], 0)
    end = site.api.cancel_job(run["job_id"])
    assert end["state"] == "cancelled" and "not a result" in end["exit_code_meaning"]
    assert "converted again" not in end["exit_code_meaning"]


def test_a_long_check_gives_as_many_last_lines_as_fit(site):
    run = check(site, "check_sources", "for i in range(400): print(f'INCOMPLETE line {i} ' + 'x' * 200)")
    more = site.api.job_status(run["job_id"], tail_lines=400)
    assert records.length(more) <= records.MAX_ANSWER_CHARS and len(more["console_tail"]) > 100
    assert more["console_tail"][-1].startswith("INCOMPLETE line 399 ")
    assert "console_file" in more["note_shortened"] and "improc_read_records" not in more["note_shortened"]


# ---------------------------------------------------------------- limits of answers and texts
def test_the_limits_are_the_documented_ones(site):
    assert records.MAX_ANSWER_CHARS <= 40_000
    # Claude Code cuts the instructions of a server and the description of a tool after 2,048 characters
    assert len(INSTRUCTIONS) <= 2048
    for tool in anyio.run(build(site.api).list_tools):
        assert len(tool.description) <= 2048, tool.name


def test_a_long_log_and_a_long_configuration_are_cut_and_say_so(site):
    site.source("a", ["s1"])
    site.configure(note="x" * 50_000)
    site.api.catalog(site.config, wait_seconds=WAIT)
    with open(os.path.join(site.work, "run.log"), "a", encoding="utf8") as fh:
        fh.writelines(f"line {i} " + "x" * 200 + "\n" for i in range(500))
    log = site.api.read_records(site.config, "run_log", limit=500)
    assert records.length(log) <= records.MAX_ANSWER_CHARS + 1000 and log["last_lines"][-1].startswith("line 499 ")
    used = site.api.read_records(site.config, "run_config")
    assert len(used["text"]) == records.MAX_ANSWER_CHARS and "the first" in used["note_rows"]


# ---------------------------------------------------------------- a new configuration
def test_a_template_that_was_not_filled_in_does_not_stay(site, monkeypatch):
    ask = site.api._ask_python

    def fails_after_writing(*args, **kwargs):              # Windows: the path cannot be printed in the code page
        run = ask(*args, **kwargs)
        return subprocess.CompletedProcess(run.args, 1, "", "UnicodeEncodeError") if "templates" in args else run
    with monkeypatch.context() as patch:
        patch.setattr(site.api, "_ask_python", fails_after_writing)
        with pytest.raises(Refused, match="UnicodeEncodeError"):
            site.configure()
    assert not os.path.exists(site.config)
    site.configure()                                       # the second attempt is not refused
    assert os.path.isfile(site.config)


def test_an_unknown_time_zone_is_refused_at_once(site):
    import zoneinfo
    if not zoneinfo.available_timezones():
        pytest.skip("this Python has no time zone data")
    with pytest.raises(Refused, match="America/Vancuver"):
        site.api.new_config(site.config, [site.data], site.out, "America/Vancuver")
    assert not os.path.exists(site.config)


def test_any_error_reaches_the_client_with_its_reason(site, monkeypatch):
    site.configure()
    with open(site.config, "a", encoding="utf8") as fh:
        fh.write("no_such_day: 2025-02-30\n")

    async def ask(tool, **arguments):
        await build(site.api).call_tool(tool, arguments)
    with pytest.raises(ToolError, match="pipeline.yaml cannot be read: day"):
        anyio.run(lambda: ask("improc_catalog", config_file=site.config))

    def fails():
        raise LookupError("the reason")
    monkeypatch.setattr(site.api, "environment", fails)
    with pytest.raises(ToolError, match="LookupError: the reason"):
        anyio.run(lambda: ask("improc_environment"))
