"""
The answer about one job after others ran on the same work_dir, the order of jobs, damaged job records, and checks that
stopped early.
"""
import datetime as dt
import json
import os
import shutil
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
    assert old["ok"] is True and old["plain_success"] is False                      # its own lines hold the warning
    assert site.api.job_status(good["job_id"])["plain_success"] is True
    third = site.api.convert(site.config, wait_seconds=WAIT)
    assert third["plain_success"] is True
    assert site.api.job_status(good["job_id"])["plain_success"] is None             # not known any more, not true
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


def test_series_that_a_later_run_is_converting_are_no_failures(site):
    site.source("a", [("s1", "CHANGED"), ("s2", "CHANGED")])
    site.configure(fake_gate=site.gates("catalog", "series_0", "series_1"))
    first = site.api.convert(site.config, wait_seconds=WAIT)
    assert first["ok"] and first["series"]["failed_records_total"] == 0
    next_second()
    site.gates(close=["catalog", "series_0"])
    again = site.api.convert(site.config, wait_seconds=0)
    next_second()                                          # a record of the second of the start counts as older
    site.gates("catalog")
    seen(site, again, lambda d: d["series"].get("waiting_output_moved_aside") == 2)
    old = site.api.job_status(first["job_id"])
    assert old["series"]["failed_records_total"] == 0 and old["series"]["waiting_output_moved_aside"] == 2
    assert old["plain_success"] is None and not any("waits" in e for e in old["series"]["failed_records"])
    site.gates("series_0")
    assert site.api.job_result(again["job_id"], wait_seconds=WAIT)["ok"]
    assert "waiting_output_moved_aside" not in site.api.job_status(first["job_id"])["series"]


def test_what_a_stopped_run_moved_aside_is_not_waiting_for_a_run_of_other_files(site):
    site.source("a", [("s1", "CHANGED"), ("s2", "CHANGED")])
    site.source("b", ["s1"])
    site.configure(fake_gate=site.gates("catalog", "series_0", "series_1"))
    assert site.api.convert(site.config, match="a.fake", wait_seconds=WAIT)["ok"]
    next_second()
    site.gates(close=["catalog", "series_0"])
    stopped = site.api.convert(site.config, match="a.fake", wait_seconds=0)
    next_second()
    site.gates("catalog")
    seen(site, stopped, lambda d: d["series"].get("waiting_output_moved_aside") == 2)
    assert site.api.cancel_job(stopped["job_id"])["series"]["failed_records_total"] == 2
    next_second()
    other = site.api.convert(site.config, match="b.fake", wait_seconds=0)
    during = site.api.job_status(stopped["job_id"])
    assert site.api.job_status(other["job_id"])["state"] == "running"
    assert during["series"]["failed_records_total"] == 2 and "waiting_output_moved_aside" not in during["series"]
    site.gates("series_0")
    assert site.api.job_result(other["job_id"], wait_seconds=WAIT)["ok"]


def test_a_part_of_a_file_that_was_copied_again_is_a_plain_success(site):
    site.source("a", ["s1", "s2", "s3"], check="incomplete")
    site.configure()
    assert site.api.convert(site.config, wait_seconds=WAIT)["source_check"]["incomplete"]["series_refused"] == 3
    next_second()
    site.source("a", ["s1", "s2", "s3"])                                    # copied again, complete now
    part = site.api.convert(site.config, limit=1, wait_seconds=WAIT)
    assert part["exit_code"] == 0 and part["plain_success"] is True and "source_check" not in part
    assert part["series"]["by_status"] == {"ok": 1, "REFUSED_INCOMPLETE_SOURCE": 2}           # those are to be converted yet
    assert "source_check" not in site.api.read_records(site.config)


def test_a_file_that_an_earlier_run_refused_is_not_the_reason_of_this_ones_exit_code(site):
    site.source("a", ["s1"], check="incomplete")
    site.source("b", [("s1", "FAILED_VERIFICATION")])
    site.configure()
    first = site.api.convert(site.config, match="a.fake", wait_seconds=WAIT)
    assert "SOURCE INCOMPLETE" in first["exit_code_meaning"] and "note" not in first["source_check"]
    next_second()
    other = site.api.convert(site.config, match="b.fake", wait_seconds=WAIT)
    assert other["exit_code"] == 1 and "SOURCE INCOMPLETE" not in other["exit_code_meaning"]
    assert "earlier run" in other["source_check"]["note"] and other["plain_success"] is False
    # of two such files, the one that this job refused is the reason and the other one is named in the note
    site.source("b", ["s1"], check="incomplete")
    both = site.api.convert(site.config, match="b.fake", wait_seconds=WAIT)
    assert both["exit_code"] == 1 and "SOURCE INCOMPLETE" in both["exit_code_meaning"]
    assert both["source_check"]["incomplete"]["source_files_total"] == 2
    assert "1 of the files" in both["source_check"]["note"] and "a.fake" in both["source_check"]["note"]
    # its own refusal is told by the log alone when the series keep a verified output of before
    site.source("a", ["s1"])
    assert site.api.convert(site.config, match="a.fake", wait_seconds=WAIT)["ok"]
    next_second()
    site.source("a", ["s1"], check="incomplete")
    again = site.api.convert(site.config, match="a.fake", wait_seconds=WAIT)
    assert again["exit_code"] == 1 and "SOURCE INCOMPLETE" in again["exit_code_meaning"]
    assert again["source_check"]["incomplete"]["series_with_a_verified_output"] == 1
    os.remove(os.path.join(site.work, "run.log"))                           # the console of the job says it too
    late = site.api.job_status(again["job_id"])
    assert late["exit_code_meaning"] == again["exit_code_meaning"]
    assert late["source_check"]["note"] == again["source_check"]["note"] and "b.fake" in late["source_check"]["note"]


def test_an_incomplete_file_that_is_converted_all_the_same_is_of_this_job(site):
    site.source("a", ["s1"], check="incomplete")
    site.configure(convert={"on_incomplete_source": "convert"})
    run = site.api.convert(site.config, wait_seconds=WAIT)
    assert run["exit_code"] == 0 and run["plain_success"] is False and "NOT A PLAIN SUCCESS" in run["exit_code_meaning"]
    assert run["source_check"]["incomplete"]["source_files_total"] == 1 and "note" not in run["source_check"]
    # an exit code 1 for another reason is not laid to it
    site.source("b", [("s1", "FAILED_VERIFICATION")])
    again = site.api.convert(site.config, force=True, wait_seconds=WAIT)
    assert again["exit_code"] == 1 and "SOURCE INCOMPLETE" not in again["exit_code_meaning"]
    assert "note" not in again["source_check"]


def test_a_file_that_is_complete_now_and_failed_for_another_reason(site):
    """ImProc then leaves the record of the earlier refusal: the answer gives what the table says as well."""
    site.source("a", ["s1"], check="incomplete")
    site.configure()
    assert "source_checks_csv" not in site.api.convert(site.config, wait_seconds=WAIT)["source_check"]["incomplete"][
        "source_files"][0]
    next_second()
    site.source("a", [("s1", "NO_RECORD")])                                 # copied again; now the disk is full
    run = site.api.convert(site.config, wait_seconds=WAIT)
    assert run["exit_code"] == 1 and "SOURCE INCOMPLETE" not in run["exit_code_meaning"]
    found = run["source_check"]
    assert found["incomplete"]["source_files"][0]["source_checks_csv"] == "complete" and "earlier run" in found["note"]


def test_a_run_whose_tables_are_gone_is_not_called_a_plain_success(site):
    site.source("a", ["s1"], check="ends in zeros")
    site.configure()
    run = site.api.convert(site.config, wait_seconds=WAIT)
    assert run["ok"] and run["plain_success"] is False
    os.remove(os.path.join(site.work, "catalog_series.csv"))
    late = site.api.job_status(run["job_id"])
    assert late["ok"] is True and late["plain_success"] is False and "unknown" in late["series"]
    site.source("a", ["s1"])
    good = site.api.convert(site.config, wait_seconds=WAIT)
    os.remove(os.path.join(site.work, "catalog_series.csv"))
    late = site.api.job_status(good["job_id"])
    assert good["ok"] and late["plain_success"] is None and "unknown" in late["series"]


def test_a_refused_file_is_named_after_a_run_that_was_stopped(site):
    site.source("a", ["s1"], check="incomplete")
    site.source("b", ["t1", "t2"])
    site.configure(fake_gate=site.gates("series_0"))
    run = site.api.convert(site.config, wait_seconds=0)                      # waits before b_t2: no table is written
    next_second()
    site.gates("catalog")
    seen(site, run, lambda d: d["series"].get("by_status") == {"REFUSED_INCOMPLETE_SOURCE": 1, "ok": 1})
    end = site.api.cancel_job(run["job_id"])
    assert end["state"] == "cancelled" and not os.path.exists(os.path.join(site.work, "source_checks.csv"))
    found = end["source_check"]["incomplete"]
    assert found["series_refused"] == found["source_files_total"] == 1
    assert found["source_files"][0]["path"].endswith("a.fake") and "incomplete" in found["source_files"][0]["reason"]


def test_an_incomplete_file_stays_named_beside_an_older_output(site):
    """The verified output of an earlier state of a file does not say that the file is complete now."""
    site.source("a", ["s1"])
    site.configure()
    assert site.api.convert(site.config, wait_seconds=WAIT)["ok"]
    site.source("a", ["s1", "s2"], check="incomplete")                      # in the same second or later
    run = site.api.convert(site.config, wait_seconds=WAIT)
    assert run["exit_code"] == 1 and run["source_check"]["incomplete"]["source_files_total"] == 1
    os.remove(os.path.join(site.work, "source_checks.csv"))                 # from the records alone
    found = site.api.read_records(site.config)["source_check"]["incomplete"]
    assert found["source_files_total"] == found["series_refused"] == 1


def test_the_log_of_a_job_that_did_not_report_its_end_stops_at_the_next_run(site, monkeypatch):
    site.source("a", [("s1", "FAILED_VERIFICATION")])
    site.configure()
    first = site.api.convert(site.config, wait_seconds=WAIT)
    assert site.api.catalog(site.config, wait_seconds=WAIT)["ok"]
    os.remove(os.path.join(site.state, first["job_id"], "exit.json"))
    monkeypatch.setattr(jobs_module, "HEARTBEAT_MAX_AGE", -10.0)
    lost = site.api.job_status(first["job_id"], tail_lines=40)
    assert lost["state"] == "lost" and lost["run_log_tail"] == first["run_log_tail"] and "run_log_note" not in lost
    os.remove(os.path.join(site.work, "run.log"))
    lost = site.api.job_status(first["job_id"], tail_lines=40)
    assert lost["run_log_tail"] == [] and "removed or replaced since" in lost["run_log_note"]


def test_a_log_that_was_replaced_gives_no_lines_of_another_run(site):
    site.source("a", [("s1", "FAILED_VERIFICATION")])
    site.configure()
    first = site.api.convert(site.config, wait_seconds=WAIT)
    assert first["run_log_tail"] and "run_log_mark" not in first and "run_log_note" not in first
    shutil.rmtree(site.work)                                                # and a new start in the same place
    site.source("a", ["s1", "s2", "s3", "s4"])
    assert site.api.convert(site.config, wait_seconds=WAIT)["run_log_tail"]
    old = site.api.job_status(first["job_id"])
    assert old["run_log_tail"] == [] and "replaced since" in old["run_log_note"] and old["console_tail"]
    end = os.path.join(site.state, first["job_id"], "exit.json")            # it was removed while the job was running
    with open(end, encoding="utf8") as fh:
        record = json.load(fh)
    del record["run_log_mark"]
    with open(end, "w", encoding="utf8") as fh:
        json.dump({**record, "run_log_end": 0}, fh)
    old = site.api.job_status(first["job_id"])
    assert old["run_log_tail"] == [] and "replaced since" in old["run_log_note"]


def test_the_end_of_the_log_is_not_known_while_the_drive_is_away(tmp_path):
    work = tmp_path / "work"
    log = work / "run.log"
    assert _runjob.log_end(str(log), str(work)) == {}                       # no folder: nothing can be said
    work.mkdir()
    assert _runjob.log_end(str(log), str(work)) == {"run_log_end": 0}        # the run wrote no log
    log.write_bytes(b"line\r\n" * 100)
    end = _runjob.log_end(str(log), str(work))
    with open(log, "ab") as fh:
        fh.write(b"of a later run\n")
    assert end["run_log_end"] == 600 and _runjob.log_mark(str(log), 600) == end["run_log_mark"]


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


def test_exit_code_1_without_the_line_of_the_result_is_no_result(site):
    """As when the process is stopped from outside on Windows, or Java has no memory left: no traceback."""
    for kind in ("verify_output", "check_sources", "qa"):
        run = check(site, kind, "print('manifest x: 3 files'); raise SystemExit(1)")
        assert run["exit_code"] == 1 and "not a result" in run["exit_code_meaning"], kind
    run = check(site, "verify_series", "raise SystemExit(1)")
    assert run["exit_code_meaning"].startswith("not verified: the check stopped before its end")
    for kind, line in (("verify_output", "verify: 1 manifest(s), 3 files"), ("qa", "qa_full_run: NOT VERIFIED: x"),
                       ("check_sources", "check_sources: 2 files, 1 incomplete"), ("verify_series", "NOT VERIFIED: x")):
        run = check(site, kind, f"print({line!r}); raise SystemExit(1)")
        assert run["exit_code_meaning"].startswith(api_module.CODES[kind][1]), kind


def test_an_ome_tiff_that_no_manifest_lists_is_named(site):
    site.source("a", ["s1", ("s2", "ORPHAN"), ("s3", "FAILED_VERIFICATION")])
    site.configure()
    site.api.convert(site.config, wait_seconds=WAIT)
    done = site.api.verify_output(site.out, wait_seconds=WAIT)
    assert done["exit_code"] == 0 and "NOT CHECKED: 1 OME-TIFF" in done["exit_code_meaning"]
    assert [os.path.basename(f) for f in done["ome_tiffs_not_checked"]["files"]] == ["a_s2.ome.tif"]


def test_a_file_that_is_no_ome_tiff_and_that_no_manifest_lists_is_named(site):
    """ImProc says so since 1.4.0, in the words tested here, and counts it nowhere."""
    lines = ("NOT CHECKED: 1 file(s) that no manifest below this folder lists: a/png/x.png (made by ...)",
             "verify: 2 manifest(s), 110 files; 0 data file(s) changed, 0 missing: OK for the files checked; 1 file(s) NOT CHECKED")
    run = check(site, "verify_output", f"print({chr(10).join(lines)!r})")
    assert run["exit_code"] == 0 and run["console_notes"] == [lines[0]]
    assert "NOT CHECKED: 1 file(s) of any kind that no manifest in this folder lists (see console_notes)" in run["exit_code_meaning"]
    assert "NOT CHECKED" not in check(site, "verify_output", f"print({lines[1]!r})")["exit_code_meaning"]


def test_a_file_that_only_a_replaced_manifest_lists_is_not_called_unlisted(tmp_path, site):
    """As ImProc writes them: a list of entries, relative to the output folder, also in _superseded."""
    top = os.path.join(site.root, "delivery")
    os.makedirs(os.path.join(top, "tif"))
    os.makedirs(os.path.join(top, "_superseded", "20250101T000000Z"))
    for name in ("old.ome.tif", "older.ome.tif", "new.ome.tif", "none.ome.tif"):
        open(os.path.join(top, "tif", name), "w").close()
    for place, name in (("improc_manifest.json", "new"), ("_superseded/x__improc_manifest.json", "old"),
                        ("_superseded/20250101T000000Z/improc_manifest.json", "older")):
        with open(os.path.join(top, *place.split("/")), "w", encoding="utf8") as fh:
            json.dump({"files": [{"path": f"tif/{name}.ome.tif", "sha256": "0"}]}, fh)
    assert [os.path.basename(f) for f in records.in_no_manifest(top, site.api.roots)] == ["none.ome.tif"]
    # an output folder that was put into _superseded as a whole: its manifest is of its own files, not of those with their names
    os.makedirs(os.path.join(top, "_superseded", "out_old", "tif"))
    open(os.path.join(top, "_superseded", "out_old", "tif", "none.ome.tif"), "w").close()
    with open(os.path.join(top, "_superseded", "out_old", "improc_manifest.json"), "w", encoding="utf8") as fh:
        json.dump({"files": [{"path": "tif/none.ome.tif", "sha256": "0"}]}, fh)
    assert [os.path.basename(f) for f in records.in_no_manifest(top, site.api.roots)] == ["none.ome.tif"]


def test_the_check_of_a_folder_while_a_run_writes_to_it_says_so(site):
    site.source("a", ["s1", "s2"])
    site.configure(fake_gate=site.gates("catalog", "series_0", "series_1"))
    assert site.api.convert(site.config, wait_seconds=WAIT)["ok"]
    next_second()
    before = site.api.verify_output(site.out, wait_seconds=WAIT)
    assert before["ok"] and "was at work" not in before["exit_code_meaning"]
    next_second()
    site.gates(close=["series_1"])
    run = site.api.convert(site.config, force=True, wait_seconds=0)
    next_second()
    for target in (site.out, os.path.join(site.out, "a")):                 # the whole, and one session
        during = site.api.verify_output(target, wait_seconds=WAIT)
        assert f"Job {run['job_id']} was at work" in during["exit_code_meaning"]
    site.gates("series_1")
    assert site.api.job_result(run["job_id"], wait_seconds=WAIT)["ok"]
    next_second()
    after = site.api.verify_output(site.out, wait_seconds=WAIT)
    assert after["ok"] and "was at work" not in after["exit_code_meaning"] and "ome_tiffs_not_checked" not in after
    assert "was at work" not in site.api.job_status(before["job_id"])["exit_code_meaning"]
    # a run that began in the second in which the check ended came after it
    said = {"exit_code_meaning": ""}
    site.api._what_was_not_checked({**before, "ended_utc": run["started_utc"]}, said)
    assert "was at work" not in said["exit_code_meaning"]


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


# ---------------------------------------------------------------- the reasons for "no plain success"
def reasons(run):
    """The keys that exit_code_meaning gives as reasons (conftest.py checks in every test that they are marked)."""
    return [part[part.rindex("(see ") + 5:].split(")")[0].split(" and ")[0]
            for part in run["exit_code_meaning"].split("NOT A PLAIN SUCCESS: ")[1:]]


def test_every_reason_is_given_as_one(site):
    """Seen on a workstation: beside a file that ends in zeros, the undated images were read as no reason."""
    site.source("a", ["s1"], check="ends in zeros")
    site.source("b", ["s1", ("s2", "NODATE")])
    site.source("c", [("s1", "NODATE")])
    open(os.path.join(site.data, "c.fake.nopixels"), "w").close()
    site.configure()
    run = site.api.convert(site.config, wait_seconds=WAIT)
    assert run["exit_code"] == 0 and run["ok"] is True and run["plain_success"] is False
    assert reasons(run)[0] == "source_check.to_look_at" and len(reasons(run)) == 2
    last = run["exit_code_meaning"].split("NOT A PLAIN SUCCESS: ")[2]
    assert last.startswith("LEFT OUT BY THE CATALOGUE, which the exit code does not say: 1 series without an acquisition date")
    assert "1 source file(s) without their pixel files (see source_files_without_pixel_data)" in last
    # with exit code 1 the run is no success at all: what was left out is said, without the mark
    site.source("d", [("s1", "FAILED_VERIFICATION")])
    bad = site.api.convert(site.config, wait_seconds=WAIT)
    assert bad["exit_code"] == 1 and bad["plain_success"] is False and not reasons(bad)
    assert ". LEFT OUT BY THE CATALOGUE, which the exit code does not say: 1 series" in bad["exit_code_meaning"]


def test_what_this_job_left_out_stays_known_after_a_later_run(site):
    """Its own catalogue is still there: the later run made only the images again."""
    site.source("a", ["s1", ("s2", "NODATE")])
    site.configure()
    run = site.api.convert(site.config, wait_seconds=WAIT)
    assert reasons(run) == ["series_without_a_date"]
    site.api.convert(site.config, steps="render", wait_seconds=WAIT)
    old = site.api.job_status(run["job_id"])
    assert "later_run" in old and old["plain_success"] is False and reasons(old) == ["series_without_a_date"]
    # a new catalogue: which images the first one left out is not known any more. That there were some stands in the lines of the job
    site.api.convert(site.config, wait_seconds=WAIT)
    old = site.api.job_status(run["job_id"])
    assert old["plain_success"] is False and "series_without_a_date" not in old
    assert "NOT A PLAIN SUCCESS: ImProc held back 1 series and did not convert them" in old["exit_code_meaning"]


def test_what_an_earlier_improc_left_out_is_not_known_after_a_later_run(site, monkeypatch):
    """ImProc 1.4.0 says it in the catalogue only."""
    monkeypatch.setenv("FAKE_IMPROC_VERSION", "1.4.0")
    site.source("a", ["s1", ("s2", "NODATE")])
    site.configure()
    run = site.api.convert(site.config, wait_seconds=WAIT)
    assert "1 series without an acquisition date (see series_without_a_date)" in run["exit_code_meaning"]
    site.api.convert(site.config, wait_seconds=WAIT)
    old = site.api.job_status(run["job_id"])
    assert "acquisition date" not in old["exit_code_meaning"] and "series_without_a_date" not in old


@pytest.mark.parametrize("check, setting, key", [("incomplete", {}, "incomplete"),
                                                 ("ends in zeros", {"on_suspect_source": "refuse"}, "refused_suspect")])
def test_a_file_that_an_earlier_run_refused_is_given_as_a_reason(site, check, setting, key):
    site.source("a", ["s1"], check=check)
    site.source("b", ["s1"])
    site.configure(convert=setting)
    assert site.api.convert(site.config, wait_seconds=WAIT)["exit_code"] == 1
    next_second()
    good = site.api.convert(site.config, match="b.fake", wait_seconds=WAIT)
    assert good["exit_code"] == 0 and good["plain_success"] is False and reasons(good) == ["source_check." + key]
    assert "1 source file(s)" in good["exit_code_meaning"]


@pytest.mark.parametrize("table, readable, key", [("source_checks.csv", 1, "source_check.unknown"),
                                                  ("access_denied.csv", 0, "not_taken_in_unknown")])
def test_a_table_that_cannot_be_read_is_given_as_a_reason(site, monkeypatch, table, readable, key):
    """`readable`: how often it can be read before. The count of the series reads source_checks.csv too, and without it no
    record says anything: plain_success is then null."""
    site.source("a", ["s1"])
    site.configure()
    run = site.api.convert(site.config, wait_seconds=WAIT)
    assert run["plain_success"] is True and not reasons(run)
    real, tries = records.settled_text, []

    def locked(path, *args):
        if path.endswith(table):
            tries.append(path)
            if len(tries) > readable:
                raise PermissionError(13, "Permission denied")
        return real(path, *args)
    monkeypatch.setattr(records, "settled_text", locked)
    late = site.api.job_status(run["job_id"])
    assert late["ok"] is True and late["plain_success"] is False and reasons(late) == [key]


@pytest.mark.parametrize("table, before", [("catalog_files.csv", "a later run"), ("catalog_files.csv", "a damaged record"),
                                           ("catalog_series.csv", "nothing")])
def test_a_table_that_cannot_be_read_is_a_reason_beside_a_warning_too(site, monkeypatch, table, before):
    """The value is null for another cause, and the warning makes it false: then this is a reason as well."""
    site.source("a", ["s1", "s2"])
    site.configure(fake_warnings=["2 .lif file(s) were converted by an earlier version"])
    run = site.api.convert(site.config, wait_seconds=WAIT)
    assert run["plain_success"] is False and reasons(run) == ["warnings"]
    if before == "a later run":
        site.api.convert(site.config, steps="render", wait_seconds=WAIT)
    elif before == "a damaged record":
        with open(os.path.join(site.out, "a", "meta", "a_s1.conversion.json"), "w") as fh:
            fh.write("{")
    real = records.settled_text

    def locked(path, *args):
        if path.endswith(table):
            raise PermissionError(13, "Permission denied")
        return real(path, *args)
    monkeypatch.setattr(records, "settled_text", locked)
    late = site.api.job_status(run["job_id"])
    assert late["plain_success"] is False and reasons(late) == ["not_taken_in_unknown", "warnings"]


def test_two_reasons_that_have_no_key_of_their_own(site):
    """An OME-TIFF that is gone, and a series that render left out, each beside a file that ends in zeros."""
    site.source("a", ["s1"], check="ends in zeros")
    site.source("b", ["s1"])
    site.configure()
    site.api.catalog(site.config, wait_seconds=WAIT)
    site.api.convert(site.config, steps="convert", match="a.fake", wait_seconds=WAIT)
    run = site.api.convert(site.config, steps="render", wait_seconds=WAIT)
    assert run["exit_code"] == 0 and reasons(run) == ["source_check.to_look_at", "series"]
    next_second()
    run = site.api.convert(site.config, wait_seconds=WAIT)
    assert reasons(run) == ["source_check.to_look_at"]
    gone = next(e for e in records.series_status(site.work, site.api.roots) if e["source"].endswith("b.fake"))
    os.remove(gone["ome_tiff"])
    late = site.api.job_status(run["job_id"])
    assert late["plain_success"] is False and "NOT A PLAIN SUCCESS: OUTPUT MISSING: of 1 series" in late["exit_code_meaning"]
    assert len(reasons(late)) == 2


@pytest.mark.parametrize("have, run, late, reason", [
    # what the job left out: nothing, or something that its own catalogue named; and what the later catalogue finds
    ([], {}, ("NODATE", None), None), ([], {}, ("LONG", None), None), ([("u", "NODATE")], {}, ("NODATE", None), "series_without_a_date"),
    # a later run that writes no catalogue, only the table of the source files that it checked
    ([("u", "LONG")], {"steps": "convert", "match": "a.fake"}, None, "series_with_too_long_paths"),
    # runs of which the series count: a new source file is none of theirs
    ([], {"steps": "render"}, ("ok", None), None), ([], {"steps": "analyse", "limit": 1}, ("ok", "0"), None)])
def test_a_later_run_that_writes_its_tables_while_the_answer_is_made(site, monkeypatch, have, run, late, reason):
    """It comes between the look at the times of the tables and the reading of them. The answer is then that of a job with a
    later run: neither a success, which is not known any more, nor what the later run left out. The undated series that the job
    itself held stay known, for its own lines name them."""
    held = "ImProc held back 1 series" if reason == "series_without_a_date" else None
    site.source("a", ["s1"])
    if have:
        site.source("b", have)
    site.configure()
    job = site.api.convert(site.config, wait_seconds=WAIT)
    if run:
        next_second()
        job = site.api.convert(site.config, wait_seconds=WAIT, **run)
    assert job["exit_code"] == 0 and reasons(job) == ([reason] if reason else [])
    real, once = records.series_status, []

    def meanwhile(*args, **kwargs):
        if not once:
            once.append(1)
            if late:
                site.source((late[1] or "z") + "new", [("n1", late[0])])
                site.api.catalog(site.config, wait_seconds=WAIT)
            else:
                site.api.convert(site.config, wait_seconds=WAIT, **run)
        return real(*args, **kwargs)
    monkeypatch.setattr(records, "series_status", meanwhile)
    for _ in range(2):                                        # while the later run writes, and at the next question
        old = site.api.job_status(job["job_id"])
        assert once and "later_run" in old and old["plain_success"] is (False if held else None), old["exit_code_meaning"]
        assert old["exit_code_meaning"].count("NOT A PLAIN SUCCESS") == (1 if held else 0) and (held or "") in old["exit_code_meaning"]
        assert "series_without_a_date" not in old and "series_with_too_long_paths" not in old


def test_a_later_run_that_starts_while_the_answer_is_made(site, monkeypatch):
    """A conversion replaces records long before it writes a table."""
    site.source("a", ["s1", "s2"])
    site.configure(fake_gate=site.gates("catalog", "series_0", "series_1"))
    first = site.api.convert(site.config, wait_seconds=WAIT)
    assert first["plain_success"] is True
    real, later = records.series_status, []

    def meanwhile(*args, **kwargs):
        if not later:
            site.gates(close=["series_1"])
            later.append(site.api.convert(site.config, steps="convert", force=True, wait_seconds=0)["job_id"])
        return real(*args, **kwargs)
    monkeypatch.setattr(records, "series_status", meanwhile)
    old = site.api.job_status(first["job_id"])
    assert old["plain_success"] is None and old["later_run"]["job_id"] == later[0]
    site.gates("series_1")
    assert site.api.job_result(later[0], wait_seconds=WAIT)["ok"]


def test_a_number_of_series_is_the_least_when_a_record_cannot_be_read(site):
    site.source("a", ["s1", "s2"])
    site.source("b", ["s1"])
    site.configure()
    site.api.convert(site.config, match="a.fake", wait_seconds=WAIT)
    with open(os.path.join(site.out, "a", "meta", "a_s1.conversion.json"), "w") as fh:
        fh.write("{")
    run = site.api.convert(site.config, steps="analyse", wait_seconds=WAIT)
    assert run["series"]["by_status"] == {"RECORD_UNREADABLE": 1, "ok": 1, "NO_RECORD": 1} and run["plain_success"] is False
    assert "NOT A PLAIN SUCCESS: at least 1 series have no verified OME-TIFF (see series)" in run["exit_code_meaning"]


def test_a_file_that_was_copied_again_is_not_called_incomplete(site):
    """No run with convert has looked at it since: what is known is the result of the last check."""
    site.source("a", ["s1"], check="incomplete")
    site.source("b", ["s1"])
    site.configure()
    assert site.api.convert(site.config, wait_seconds=WAIT)["exit_code"] == 1
    site.source("a", ["s1"])
    next_second()
    told = ("1 source file(s) were incomplete, or not convertible as they are, when a run with convert checked them "
            "(see source_check.incomplete)")
    for run in (site.api.catalog(site.config, wait_seconds=WAIT),
                site.api.convert(site.config, match="b.fake", wait_seconds=WAIT)):
        assert run["exit_code"] == 0 and run["plain_success"] is False and told in run["exit_code_meaning"]
        assert "unless that has been done since" in run["source_check"]["incomplete"]["meaning"]
    assert site.api.convert(site.config, wait_seconds=WAIT)["plain_success"] is True
