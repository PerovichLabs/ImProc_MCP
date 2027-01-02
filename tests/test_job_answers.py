"""
What is said about one job and nothing else: the tables and records of an earlier or a later run on the same work_dir
are not this job's results, files that the catalogue left out are named, and a check that could not run is no result.
"""
import json
import os
import shutil
import subprocess
import sys
import time

import anyio
import pytest

from improc_mcp import api as api_module
from improc_mcp import jobs as jobs_module
from improc_mcp import records
from improc_mcp.api import Refused
from improc_mcp.server import ToolError, build

from conftest import FAKE

WAIT = 50


def cut(site, name="cut.fake"):
    """A vendor file that ImProc cannot open."""
    with open(os.path.join(site.data, name), "w", encoding="utf8") as fh:
        fh.write("[{")


def seen(site, job, want, seconds=40):
    """Ask for the state of a running job until want(answer) holds; that answer."""
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        answer = site.api.job_status(job["job_id"])
        if want(answer):
            return answer
        assert answer["state"] == "running", f"the job ended and was never seen as wanted: {answer}"
        time.sleep(0.05)
    raise AssertionError(f"not seen within {seconds} s: {answer}")


def next_second():
    time.sleep(1.1)                    # the times in the records are in whole seconds


# ---------------------------------------------------------------- tables of an earlier and of a later run
def test_table_of_an_earlier_catalogue_is_not_this_jobs(site):
    site.source("a", ["s1"])
    cut(site)
    site.configure(fake_gate=site.gates("catalog", "series_0"))
    first = site.api.catalog(site.config, wait_seconds=WAIT)
    assert first["unreadable_source_files"]["source_files_total"] == 1

    os.remove(os.path.join(site.data, "cut.fake"))
    site.gates(close=["catalog"])
    again = site.api.catalog(site.config, wait_seconds=0)
    assert again["state"] == "running" and "unreadable_source_files" not in again
    assert "earlier catalogue" in again["series"]["catalogue_note"]
    assert "unreadable_source_files" in site.api.read_records(site.config)         # the tables as they are now ...
    assert site.api.read_records(site.config)["running_job"]["job_id"] == again["job_id"]          # ... and why
    with pytest.raises(records.RecordError, match=f"let a run .* come to its end.* The job {again['job_id']} is at work"):
        site.api.read_records(site.config, "earlier_images")                       # so it is with a table that is not there
    site.gates("catalog")
    done = site.api.job_result(again["job_id"], wait_seconds=WAIT)
    assert done["ok"] and "UNREADABLE" not in done["exit_code_meaning"] and "catalogue_note" not in done["series"]
    assert "running_job" not in site.api.read_records(site.config)

    # the first job, asked again: its exit code stays, the table of the later run is not laid to its account
    old = site.api.job_status(first["job_id"])
    assert old["exit_code"] == 1 and old["later_run"]["job_id"] == again["job_id"]
    assert "unreadable_source_files" not in old and "UNREADABLE" not in old["exit_code_meaning"]
    assert not any(key.startswith("tables_") for key in old)

    # a run without the catalogue step has no part in what the catalogue could not open: it says so, and is no plain success
    cut(site)
    assert "unreadable_source_files" in site.api.catalog(site.config, wait_seconds=WAIT)
    only = site.api.convert(site.config, steps="convert", wait_seconds=WAIT)
    assert only["ok"] and "unreadable_source_files" not in only and "catalogue_note" not in only["series"]
    assert only["plain_success"] is False and "LACKS PART OF THE SOURCES: 1 source file(s) that could not be opened." in \
        only["exit_code_meaning"]
    only = site.api.convert(site.config, steps="render", wait_seconds=WAIT)               # nor has one without convert
    assert only["ok"] and only["plain_success"] is False and "LACKS PART OF THE SOURCES: 1 source" in only["exit_code_meaning"]
    os.remove(os.path.join(site.data, "cut.fake"))
    assert site.api.catalog(site.config, wait_seconds=WAIT)["ok"]
    assert site.api.convert(site.config, steps="convert", wait_seconds=WAIT)["plain_success"] is True


def test_a_run_that_did_not_start_names_no_file(site, monkeypatch):
    site.source("a", ["s1"])
    cut(site)
    site.configure()
    assert "unreadable_source_files" in site.api.catalog(site.config, wait_seconds=WAIT)
    monkeypatch.setenv("FAKE_IMPROC_NO_JAVA", "1")
    run = site.api.catalog(site.config, wait_seconds=WAIT)
    assert run["exit_code"] == 2 and "unreadable_source_files" not in run
    assert "earlier catalogue" in run["series"]["catalogue_note"]


def test_a_table_that_is_being_written_is_read_to_its_end(tmp_path, monkeypatch):
    table = str(tmp_path / "catalog_files.csv")
    with open(table, "w", encoding="utf8") as fh:
        fh.write("path,file_class,reason\na.fake,raw,\nb.fa")

    def finish(seconds):               # the writer goes on while the reader waits
        if not table_is_whole:
            table_is_whole.append(1)
            with open(table, "a", encoding="utf8") as fh:
                fh.write("ke,unreadable,broken\n")
            os.utime(table, (1e9, 1e9))
    table_is_whole = []
    monkeypatch.setattr(records.time, "sleep", finish)
    assert [r["path"] for r in records.table_rows(table)] == ["a.fake", "b.fake"]


# ---------------------------------------------------------------- records of an earlier run, while a job runs
def test_new_records_are_counted_apart_from_earlier_ones(site):
    site.source("a", ["s1", "s2", "s3"])
    site.configure(fake_gate=site.gates("catalog", "series_0", "series_1", "series_2"))
    assert site.api.convert(site.config, wait_seconds=WAIT)["ok"]
    next_second()
    site.gates(close=["series_0", "series_1", "series_2"])
    again = site.api.convert(site.config, force=True, wait_seconds=0)
    next_second()                      # so that no drive with whole seconds makes a record count as older
    site.gates("series_0")
    part = seen(site, again, lambda d: d["series"]["verified_ok"] == 1)
    assert part["series"]["records_of_earlier_runs"] == {"ok": 2} and part["series"]["no_record_yet"] == 0
    assert "replaces" in part["series"]["note"] and part["series"]["failed_records_total"] == 0
    site.gates("series_1", "series_2")
    done = site.api.job_result(again["job_id"], wait_seconds=WAIT)
    assert done["series"]["verified_ok"] == 3 and done["series"]["records_written_by_this_job"] == {"ok": 3}

    # a run that finds everything done writes no new record
    next_second()
    idle = site.api.convert(site.config, wait_seconds=WAIT)
    assert idle["ok"] and idle["series"]["verified_ok"] == 3 and idle["series"]["records_written_by_this_job"] == {}


def test_a_series_that_waits_for_its_new_conversion_is_no_failure(site):
    site.source("a", ["s1", "s2", "s3"])
    site.configure(fake_sleep=2, fake_catalog_sleep=1.5)         # ImProc's own start takes seconds as well
    assert site.api.convert(site.config, wait_seconds=WAIT)["ok"]
    site.source("a", [("s1", "CHANGED"), ("s2", "CHANGED"), ("s3", "CHANGED")])
    next_second()
    again = site.api.convert(site.config, wait_seconds=0)
    part = seen(site, again, lambda d: d["series"].get("waiting_output_moved_aside", 0) in (1, 2)
                and d["series"]["verified_ok"] >= 1)
    assert part["series"]["verified_ok"] + part["series"]["waiting_output_moved_aside"] == 3
    assert part["series"]["not_verified"] == 0 and part["series"]["failed_records"] == []
    assert "not failures" in part["series"]["note"]
    done = site.api.job_result(again["job_id"], wait_seconds=WAIT)
    assert done["ok"] and done["series"]["verified_ok"] == 3


def test_a_source_that_was_copied_again_is_not_called_incomplete(site):
    site.source("a", ["s1", "s2"], check="incomplete")
    site.configure(fake_gate=site.gates("catalog", "series_0", "series_1"))
    assert site.api.convert(site.config, wait_seconds=WAIT)["series"]["refused_source_incomplete"] == 2
    site.gates(close=["series_0", "series_1"])
    site.source("a", ["s1", "s2"])
    next_second()
    again = site.api.convert(site.config, wait_seconds=0)
    assert again["state"] == "running" and "source_check" not in again
    assert again["series"]["records_of_earlier_runs"] == {"REFUSED_INCOMPLETE_SOURCE": 2}
    site.gates("series_0", "series_1")
    done = site.api.job_result(again["job_id"], wait_seconds=WAIT)
    assert done["ok"] and done["plain_success"] is True and "source_check" not in done


def test_written_since_reads_every_kind_of_time(tmp_path):
    since = records.started("2025-01-01T10:00:00+00:00")
    refused = {"status": records.SOURCE_REFUSED}
    assert records.written_since({**refused, "failed_utc": "2025-01-01T10:00:01+00:00"}, since)
    assert not records.written_since({**refused, "failed_utc": "2025-01-01T10:00:00+00:00"}, since)
    assert not records.written_since({"status": records.NO_RECORD}, since)
    # begun in the second in which the job started: the time of the file decides
    path = str(tmp_path / "same.conversion.json")
    open(path, "w").close()
    same = {"status": "ok", "converted_utc": "2025-01-01T10:00:00+00:00", "record": path}
    os.utime(path, (since + 0.9, since + 0.9))
    assert not records.written_since(same, since + 0.5)
    os.utime(path, (since + 2, since + 2))
    assert records.written_since(same, since + 0.5)
    # when the start is known with its fraction, a record written later in the same second is of this job
    os.utime(path, (since + 0.9, since + 0.9))
    assert records.written_since(same, since, since + 0.4) and not records.written_since(same, since, since + 0.95)
    wrong = {"status": records.WRONG_PIXEL_SIZE, "converted_utc": "2024-01-01T10:00:00+00:00", "record": path}
    assert records.written_since(wrong, since, since + 0.4) and not records.written_since(wrong, since)
    job = {"started_utc": "2025-01-01T10:00:00+00:00", "started_at": since + 0.4}
    assert records.start_of(job) == (since, since + 0.4) and records.start_of({**job, "started_at": None}) == (since, since + 1)
    # no time in the record: that of the file; and ImProc adds the error of a failed conversion to a record that
    # keeps its earlier time
    path = str(tmp_path / "a.conversion.json")
    open(path, "w").close()
    os.utime(path, (since + 5, since + 5))
    assert records.written_since({"status": "FAILED_VERIFICATION", "record": path}, since)
    waits = {"status": records.NOT_CONVERTED, "failed_utc": "2025-01-01T09:00:00+00:00", "record": path}
    assert not records.written_since(waits, since) and records.written_since({**waits, "error": "x"}, since)


# ---------------------------------------------------------------- the record of another file under the same name
def test_record_of_another_source_is_not_this_series(site):
    first, second = os.path.join(site.data, "first"), os.path.join(site.data, "second")
    os.makedirs(first)
    site.source(os.path.join("first", "a"), ["s1"])
    site.configure()
    assert site.api.convert(site.config, wait_seconds=WAIT)["series"]["verified_ok"] == 1
    os.rename(first, second)               # the same names, below another folder: ImProc takes it as another file
    run = site.api.catalog(site.config, wait_seconds=WAIT)
    assert run["ok"] and run["series"]["verified_ok"] == 0
    assert run["series"]["by_status"] == {records.OTHER_SOURCE: 1} and run["series"]["failed_records"] == []
    entry = site.api.read_records(site.config, "series_status")["series"][0]
    assert entry["verified"] is False and "first" in entry["record_source"] and "another" in entry["meaning"]
    # a run that selects it has no line about it with ImProc 1.3.1, which takes the OME-TIFF of the other file
    for steps, part in (("render", {"match_base": "a_s1"}), ("analyse", {"limit": 1}), ("render", {})):
        run = site.api.convert(site.config, steps=steps, wait_seconds=WAIT, **part)
        assert run["exit_code"] == 0 and run["plain_success"] is False, (steps, part)
        assert " have no verified OME-TIFF (see series)" in run["exit_code_meaning"]
        assert "RECORD_OF_ANOTHER_SOURCE can show the other source file" in run["exit_code_meaning"]

    # an archive that was moved as a whole is the same archive
    os.rename(second, first)
    moved = os.path.join(site.root, "moved")
    os.rename(site.data, moved)
    with open(site.config, encoding="utf8") as fh:
        text = fh.read().replace(json.dumps(site.data), json.dumps(moved))
    with open(site.config, "w", encoding="utf8") as fh:
        fh.write(text)
    assert site.api.catalog(site.config, wait_seconds=WAIT)["series"]["verified_ok"] == 1


# ---------------------------------------------------------------- files that the catalogue leaves out
def test_a_file_without_images_is_not_called_unreadable(site):
    site.source("a", ["s1"])
    site.source("empty", [])
    site.configure()
    run = site.api.convert(site.config, wait_seconds=WAIT)
    assert run["exit_code"] == 0 and run["plain_success"] is True and "unreadable_source_files" not in run
    assert run["source_files_without_image_series"]["source_files_total"] == 1


def test_missing_pixel_files_are_named_although_the_exit_code_is_0(site):
    site.source("a", ["s1"])
    site.source("b", ["s1"])
    open(os.path.join(site.data, "b.fake.nopixels"), "w").close()
    site.configure()
    run = site.api.convert(site.config, wait_seconds=WAIT)
    assert run["exit_code"] == 0 and run["series"]["to_convert"] == 1
    named = run["source_files_without_pixel_data"]
    assert named["source_files"][0]["path"].endswith("b.fake") and "does NOT count them" in named["meaning"]
    assert run["plain_success"] is False and "(see source_files_without_pixel_data)" in run["exit_code_meaning"]
    assert "source_files_without_pixel_data" in site.api.read_records(site.config)


def test_a_source_folder_that_is_not_there_is_named(site):
    site.source("a", ["s1"])
    gone = os.path.join(site.root, "drive")
    os.makedirs(gone)
    site.api.new_config(site.config, [site.data, gone], site.out, "Etc/UTC")
    shutil.rmtree(gone)
    run = site.api.convert(site.config, wait_seconds=WAIT)
    assert run["exit_code"] == 1 and "SOURCE FOLDERS NOT READ" in run["exit_code_meaning"]
    assert gone in run["exit_code_meaning"] and run["folders_not_read"]["folders"][0]["path"] == gone


def test_the_check_of_a_file_that_is_gone_does_not_stay(site):
    site.source("a", ["s1"])
    site.source("z", ["s1"], check="ends in zeros")
    site.configure()
    assert site.api.convert(site.config, wait_seconds=WAIT)["plain_success"] is False
    os.remove(os.path.join(site.data, "z.fake"))
    run = site.api.convert(site.config, wait_seconds=WAIT)
    assert run["plain_success"] is True and "source_check" not in run
    assert site.api.read_records(site.config, "source_checks")["rows_total"] == 2          # ImProc keeps the row


# ---------------------------------------------------------------- a check that did not run is no result
def test_an_error_of_python_is_not_a_result_of_the_check(site):
    for command in (["-c", "raise RuntimeError('x')"], ["-m", "json.absent_module"]):
        run = site.api._start("check_sources", [sys.executable, *command], WAIT)
        assert run["exit_code"] == 1 and run["ok"] is False                    # the code as it is
        assert "not a result" in run["exit_code_meaning"] and "incomplete" not in run["exit_code_meaning"]


def test_improc_is_not_looked_for_where_the_server_was_started(site, monkeypatch):
    monkeypatch.delenv("PYTHONPATH")
    if subprocess.run([sys.executable, "-c", "import lmproc"], capture_output=True).returncode == 0:
        pytest.skip("ImProc is installed in this environment")
    monkeypatch.chdir(FAKE)                                   # as a clone of ImProc: holds improc and lmproc
    with pytest.raises(Refused, match="ImProc is not installed"):
        site.api.verify_output(site.out)
    assert site.api.environment()["ok"] is False


def test_a_python_that_does_not_work_is_refused(site, monkeypatch):
    monkeypatch.setattr(api_module, "HAS_IMPROC", "import sys; sys.exit('broken')")
    with pytest.raises(Refused, match="does not work.*nothing was run or checked: broken"):
        site.api.verify_output(site.out)
    with pytest.raises(Refused, match="does not work"):
        site.configure()
    assert site.api.list_jobs()["jobs_total"] == 0 and not os.path.exists(site.config)


# ---------------------------------------------------------------- jobs that are stopped, or do not report
def test_after_a_stopped_run_with_force_the_next_one_needs_force(site):
    site.source("a", ["s1", "s2"])
    site.configure(fake_sleep=3)
    plain = site.api.convert(site.config, wait_seconds=0)
    end = site.api.cancel_job(plain["job_id"])
    assert end["state"] == "cancelled" and "converted again by the next run" in end["exit_code_meaning"]
    assert site.api.convert(site.config, wait_seconds=WAIT)["ok"]
    forced = site.api.convert(site.config, force=True, wait_seconds=0)
    end = site.api.cancel_job(forced["job_id"])
    assert end["state"] == "cancelled" and "again with force" in end["exit_code_meaning"]
    assert "converted again by the next run" not in end["exit_code_meaning"]


def test_a_job_that_does_not_report_and_still_runs(site, monkeypatch):
    site.source("a", ["s1", "s2", "s3", "s4"])
    site.configure(fake_sleep=5)
    run = site.api.convert(site.config, wait_seconds=0)
    seen(site, run, lambda d: os.path.isfile(os.path.join(site.state, run["job_id"], "heartbeat"))
         and "note" not in d)
    monkeypatch.setattr(jobs_module, "HEARTBEAT_MAX_AGE", -10.0)              # every report is now too old
    lost = site.api.job_status(run["job_id"])
    assert lost["state"] == "lost" and lost["ok"] is False and lost["command_still_runs"] is True
    assert "still runs" in lost["exit_code_meaning"] and "run it again" not in lost["exit_code_meaning"]
    assert site.api.list_jobs()["jobs"][0]["command_still_runs"] is True
    assert site.api.read_records(site.config, "catalog_files")["running_job"]["job_id"] == run["job_id"]
    with pytest.raises(Refused, match="still going on"):
        site.api.convert(site.config, wait_seconds=0)
    assert site.api.cancel_job(run["job_id"])["state"] == "cancelled"
    monkeypatch.undo()


def test_the_check_of_a_run_waits_for_the_run(site):
    site.source("a", ["s1", "s2"])
    site.configure(fake_sleep=2)
    run = site.api.convert(site.config, wait_seconds=0)
    with pytest.raises(Refused, match="still running"):
        site.api.qa(site.config, wait_seconds=0)
    assert site.api.job_result(run["job_id"], wait_seconds=WAIT)["ok"]
    assert site.api.qa(site.config, wait_seconds=WAIT)["exit_code"] == 0


# ---------------------------------------------------------------- length and content of answers
def test_the_answer_about_a_large_run_is_short_enough(site):
    for i in range(40):
        site.source(f"2021_03_04_sample_63x_oil_replicate_{i:03d}", ["overview", "zoom"], check="incomplete")
        cut(site, f"2021_03_04_sample_63x_oil_cut_{i:03d}.fake")
    site.configure()
    run = site.api.convert(site.config, wait_seconds=WAIT)
    assert records.length(run) <= records.MAX_ANSWER_CHARS and "note_shortened" in run
    assert run["unreadable_source_files"]["source_files_total"] == 40
    assert run["series"]["failed_records_total"] == 80 and run["source_check"]["incomplete"]["source_files_total"] == 40


def test_a_listed_status_leaves_the_counts_of_all_series(site):
    site.source("a", ["good", ("bad", "FAILED_VERIFICATION")])
    site.configure()
    site.api.convert(site.config, wait_seconds=WAIT)
    listed = site.api.read_records(site.config, "series_status", name="FAILED_VERIFICATION")
    assert [e["out_base"] for e in listed["series"]] == ["a_bad"] and listed["listed_total"] == 1
    assert listed["to_convert"] == 2 and listed["verified_ok"] == 1


def test_a_long_record_comes_in_parts(monkeypatch):
    record = {"status": "ok", "plane_zct": [[z, 0, 0] for z in range(50)], "plane_sha256": ["ab" * 32] * 50}
    assert records.part_of_record(record, 0, 5) == {"record_content": record}              # short: all of it
    monkeypatch.setattr(records, "MAX_ANSWER_CHARS", 1500)
    planes, offset = [], 0
    while offset is not None:
        part = records.part_of_record(record, offset, 500)
        assert records.length(part["record_content"]) <= 1500 and part["record_content"]["status"] == "ok"
        assert len(part["record_content"]["plane_sha256"]) == part["planes_returned"]
        planes, offset = planes + part["record_content"]["plane_zct"], part.get("next_offset")
    assert planes == record["plane_zct"]


def test_a_config_that_leaves_the_analysis_folder_to_another_file_is_refused(site):
    site.source("a", ["s1"])
    site.configure(analysis_config="analysis.yaml")
    with pytest.raises(records.RecordError, match="output_root: null"):
        site.api.convert(site.config)
    with open(site.config, "a", encoding="utf8") as fh:
        fh.write("analysis:\n  output_root: null\n")
    assert site.api.catalog(site.config, wait_seconds=WAIT)["exit_code"] == 0


def test_a_file_that_cannot_be_read_is_an_error_with_a_reason(site):
    site.source("a", ["s1"])
    site.configure()
    assert site.api.catalog(site.config, wait_seconds=WAIT)["ok"]
    with open(os.path.join(site.work, "run_config.used.yaml"), "wb") as fh:
        fh.write(b"\xff\xfe\x00")

    async def ask():
        await build(site.api).call_tool("improc_read_records", {"config_file": site.config, "what": "run_config"})
    with pytest.raises(ToolError, match="UnicodeDecodeError"):
        anyio.run(ask)
