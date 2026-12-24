"""
What ImProc 1.3.1 added, against the stand-in: a source file that is cut short is refused as a whole; a file
marked "ends in zeros" or "not closed" is converted with status ok and must not be shown as a plain success;
failed outputs lie in _failed and replaced files in _superseded; the check of source files as a tool.
"""
import os
import time

import pytest

from improc_mcp import records
from improc_mcp.api import OutsideRoots, Refused

WAIT = 50


def files_below(folder):
    return sorted(os.path.join(d, n) for d, _, names in os.walk(folder) for n in names)


# ---------------------------------------------------------------- D: an incomplete source file
def test_incomplete_source_is_refused_and_named_as_incomplete(site):
    site.source("a", ["s1", "s2"], check="incomplete")
    site.source("b", ["s1"])
    site.configure()
    run = site.api.convert(site.config, steps="catalog,convert,report", wait_seconds=WAIT)
    assert run["state"] == "finished" and run["exit_code"] == 1 and run["ok"] is False
    assert run["plain_success"] is False

    text = run["exit_code_meaning"]
    assert "SOURCE INCOMPLETE" in text and "Copy the files again" in text
    assert "crash" not in text.lower().replace("not a crash", "")
    series = run["series"]
    assert series["by_status"] == {"REFUSED_INCOMPLETE_SOURCE": 2, "ok": 1}
    assert series["refused_source_incomplete"] == 2 and series["verified_ok"] == 1
    assert series["not_verified"] == 2
    for entry in series["failed_records"]:
        assert entry["status"] == "REFUSED_INCOMPLETE_SOURCE" and entry["verified"] is False
        assert entry["source_check"] == "incomplete"
        assert "incomplete" in entry["meaning"] and "incomplete" in entry["reason"]

    refused = run["source_check"]["incomplete"]
    assert refused["series_refused"] == 2 and refused["source_files_total"] == 1
    assert [os.path.basename(f["path"]) for f in refused["source_files"]] == ["a.fake"]
    assert "to_look_at" not in run["source_check"]
    assert not os.path.exists(os.path.join(site.out, "a", "ome", "a_s1.ome.tif"))

    # the same from the records, with no job at hand
    over = site.api.read_records(site.config)
    assert over["source_check"]["incomplete"]["series_refused"] == 2
    assert over["files_present"]["source_checks.csv"]
    listed = site.api.read_records(site.config, "series_status", name="REFUSED_INCOMPLETE_SOURCE")
    assert [e["out_base"] for e in listed["series"]] == ["a_s1", "a_s2"]
    assert listed["source_check"]["incomplete"]["series_refused"] == 2
    rec = site.api.read_records(site.config, "series_record", name="a_s1")
    assert rec["record_content"]["status"] == "REFUSED_INCOMPLETE_SOURCE"
    assert rec["record_content"]["source_check"]["outcome"] == "incomplete"
    table = site.api.read_records(site.config, "source_checks")
    assert {os.path.basename(r["path"]): r["outcome"] for r in table["rows"]} == {"a.fake": "incomplete",
                                                                                   "b.fake": "complete"}
    log = {r["out_base"]: r for r in site.api.read_records(site.config, "conversion_log")["rows"]}
    assert log["a_s1"]["status"] == "REFUSED_INCOMPLETE_SOURCE" and log["a_s1"]["source_check"] == "incomplete"

    # run again unchanged: refused again, nothing counted as converted
    again = site.api.convert(site.config, wait_seconds=WAIT)
    assert again["exit_code"] == 1 and again["series"]["refused_source_incomplete"] == 2


def test_incomplete_source_converted_on_request_is_not_a_plain_success(site):
    """convert.on_incomplete_source: convert gives status ok and exit code 0; the answer still says incomplete."""
    site.source("a", ["s1"], check="incomplete")
    site.configure(convert={"compression": "zlib", "on_incomplete_source": "convert"})
    run = site.api.convert(site.config, wait_seconds=WAIT)
    assert run["exit_code"] == 0 and run["ok"] is True and run["plain_success"] is False
    assert run["series"]["verified_ok"] == 1 and run["series"]["verified_ok_to_look_at"] == 1
    look = run["source_check"]["to_look_at"]
    assert look["series_ok_by_source_check"] == {"incomplete": 1}
    assert "NOT A PLAIN SUCCESS" in run["exit_code_meaning"]


# ---------------------------------------------------------------- E: marked source files
@pytest.mark.parametrize("outcome", ["ends in zeros", "not closed"])
def test_marked_source_is_ok_and_never_a_plain_success(site, outcome):
    site.source("a", ["s1", "s2"], check=outcome)
    site.source("b", ["s1"])
    site.configure()
    run = site.api.convert(site.config, steps="catalog,convert,report", wait_seconds=WAIT)
    # ImProc's own result is passed on as it is
    assert run["state"] == "finished" and run["exit_code"] == 0 and run["ok"] is True
    assert run["series"]["verified_ok"] == 3 and run["series"]["not_verified"] == 0
    # and the warning with it
    assert run["plain_success"] is False
    assert "NOT A PLAIN SUCCESS" in run["exit_code_meaning"] and "SOURCE INCOMPLETE" not in run["exit_code_meaning"]
    assert run["series"]["verified_ok_to_look_at"] == 2
    look = run["source_check"]["to_look_at"]
    assert look["series_ok_total"] == 2 and look["series_ok_by_source_check"] == {outcome: 2}
    assert sorted(e["out_base"] for e in look["series_ok"]) == ["a_s1", "a_s2"]
    assert look["source_files_total"] == 1
    assert [os.path.basename(f["path"]) for f in look["source_files"]] == ["a.fake"]
    assert look["source_files"][0]["outcome"] == outcome
    assert "incomplete" not in run["source_check"]

    for ask in (site.api.job_status(run["job_id"]), site.api.job_result(run["job_id"], wait_seconds=1)):
        assert ask["ok"] is True and ask["plain_success"] is False
        assert ask["source_check"]["to_look_at"]["series_ok_total"] == 2

    status = site.api.read_records(site.config, "series_status")
    marked = {e["out_base"]: e.get("look_at", False) for e in status["series"]}
    assert marked == {"a_s1": True, "a_s2": True, "b_s1": False}
    assert all(e["verified"] and e["status"] == "ok" for e in status["series"])
    assert status["source_check"]["to_look_at"]["series_ok_total"] == 2
    assert site.api.read_records(site.config)["source_check"]["to_look_at"]["series_ok_total"] == 2

    summary = site.api.read_records(site.config, "summary")
    key = outcome.replace(" ", "_")
    assert summary["summary"]["source_check_of_series_converted_ok"][key] == 2
    look = summary["source_check"]["to_look_at"]
    assert look["series_ok_total"] == 2
    assert look["summary_json_series_converted_ok"][key] == 2

    rows = site.api.read_records(site.config, "source_checks")["rows"]
    assert {os.path.basename(r["path"]): r["outcome"] for r in rows} == {"a.fake": outcome, "b.fake": "complete"}
    log = {r["out_base"]: r for r in site.api.read_records(site.config, "conversion_log")["rows"]}
    assert log["a_s1"]["status"] == "ok" and log["a_s1"]["source_check"] == outcome


def test_complete_sources_give_a_plain_success(site):
    site.source("a", ["s1", "s2"])
    site.configure()
    run = site.api.convert(site.config, steps="catalog,convert,report", wait_seconds=WAIT)
    assert run["exit_code"] == 0 and run["ok"] is True and run["plain_success"] is True
    assert "source_check" not in run and "NOT A PLAIN SUCCESS" not in run["exit_code_meaning"]
    assert "verified_ok_to_look_at" not in run["series"]
    assert "source_check" not in site.api.read_records(site.config, "summary")
    assert "source_check" not in site.api.read_records(site.config, "series_status")
    assert not any(e.get("look_at") for e in site.api.read_records(site.config, "series_status")["series"])


def test_failed_run_is_not_a_plain_success(site):
    site.source("a", ["good", ("bad", "FAILED_VERIFICATION")])
    site.configure()
    run = site.api.convert(site.config, wait_seconds=WAIT)
    assert run["exit_code"] == 1 and run["plain_success"] is False
    assert "SOURCE INCOMPLETE" not in run["exit_code_meaning"]


def test_source_checks_table_missing_says_why(site):
    site.source("a", ["s1"])
    site.configure()
    site.api.catalog(site.config, WAIT)
    with pytest.raises(records.RecordError, match="convert step"):
        site.api.read_records(site.config, "source_checks")


# ---------------------------------------------------------------- F: _failed and _superseded
def test_failed_outputs_are_listed_and_not_counted(site):
    site.source("a", ["good", ("bad", "FAILED_VERIFICATION")])
    site.configure()
    run = site.api.convert(site.config, wait_seconds=WAIT)
    assert run["exit_code"] == 1 and run["series"]["verified_ok"] == 1
    failed = os.path.join(site.out, "a", "ome", "_failed", "a_bad.ome.tif")
    assert os.path.isfile(failed) and not os.path.exists(os.path.join(site.out, "a", "ome", "a_bad.ome.tif"))

    listed = site.api.read_records(site.config, "failed_outputs")
    assert listed["files_total"] == 1 and [f["path"] for f in listed["files"]] == [failed]
    assert listed["files"][0]["bytes"] > 0 and "converted series" in listed["note"]
    assert site.api.read_records(site.config, "superseded")["files_total"] == 0
    entry = site.api.read_records(site.config, "series_record", name="a_bad")
    assert entry["status"] == "FAILED_VERIFICATION" and entry["verified"] is False

    # the name used up to ImProc 1.3.0 is found as well
    old = os.path.join(site.out, "a", "ome", "a_old.FAILED.ome.tif")
    with open(old, "wb") as fh:
        fh.write(b"x")
    assert sorted(f["path"] for f in site.api.read_records(site.config, "failed_outputs")["files"]) == \
        sorted([failed, old])

    # the manifest lists a failed output like the others: exit code 0 does not say that it is good, and it is missed
    # when somebody has removed it
    assert site.api.verify_output(site.out, wait_seconds=WAIT)["exit_code"] == 0
    os.remove(failed)
    check = site.api.verify_output(site.out, wait_seconds=WAIT)
    assert check["exit_code"] == 1 and "_failed" in "\n".join(check["console_tail"])


def test_replaced_output_is_in_superseded_and_verify_says_where(site):
    site.source("a", ["s1", ("again", "FAIL_ON_FORCE")])
    site.configure()
    first = site.api.convert(site.config, wait_seconds=WAIT)
    assert first["exit_code"] == 0 and first["series"]["verified_ok"] == 2 and first["plain_success"] is True
    assert site.api.read_records(site.config, "superseded")["files_total"] == 0
    assert site.api.verify_output(site.out, wait_seconds=WAIT)["exit_code"] == 0

    second = site.api.convert(site.config, force=True, wait_seconds=WAIT)
    assert second["exit_code"] == 1 and second["ok"] is False
    assert second["series"]["by_status"] == {"ok": 1, "FAILED_NOT_CONVERTED": 1}
    entry = second["series"]["failed_records"][0]
    assert entry["out_base"] == "a_again" and entry["verified"] is False
    moved = entry["output_moved_to"]
    assert os.path.isfile(moved) and os.path.basename(os.path.dirname(moved)) == "_superseded"
    assert "moved" in entry["meaning"]
    assert not os.path.exists(os.path.join(site.out, "a", "ome", "a_again.ome.tif"))

    listed = site.api.read_records(site.config, "superseded")
    paths = [f["path"] for f in listed["files"]]
    assert moved in paths and listed["files_total"] == len(paths) == 2           # the output and its record
    assert all("_superseded" in p for p in paths)
    assert site.api.read_records(site.config, "failed_outputs")["files_total"] == 0
    # a file in _superseded is no series and no record of one
    assert site.api.read_records(site.config, "series_status")["verified_ok"] == 1

    check = site.api.verify_output(site.out, wait_seconds=WAIT)
    assert check["exit_code"] == 1 and check["ok"] is False
    assert "--include-superseded" not in check["command"]
    console = "\n".join(check["console_tail"])
    assert "MISSING" in console and "a later run moved it to" in console and "_superseded" in console
    assert "moved" in check["exit_code_meaning"]

    with_old = site.api.verify_output(site.out, include_superseded=True, wait_seconds=WAIT)
    assert with_old["command"][-1] == "--include-superseded" and with_old["exit_code"] == 1


def test_set_aside_stays_inside_the_roots(site):
    assert records.set_aside([site.outside], "failed", site.api.roots) == []
    os.makedirs(os.path.join(site.outside, "_failed"))
    with open(os.path.join(site.outside, "_failed", "x.ome.tif"), "wb") as fh:
        fh.write(b"x")
    assert records.set_aside([site.outside], "failed", site.api.roots) == []


# ---------------------------------------------------------------- G: the check of source files
def test_check_sources(site):
    site.source("a", ["s1"])
    site.source("b", ["s1"], check="ends in zeros")
    before = files_below(site.root)
    run = site.api.check_sources([site.data], wait_seconds=WAIT)
    assert run["kind"] == "check_sources" and run["command"][1:3] == ["-m", "lmproc.tools.check_sources"]
    assert "--out" not in run["command"] and "--counts" not in run["command"]
    assert run["state"] == "finished" and run["exit_code"] == 0 and run["ok"] is True
    console = "\n".join(run["console_tail"])
    assert "WARNING" in console and "b.fake" in console and "0 incomplete or not readable" in console
    assert "plain_success" not in run and "series" not in run
    assert files_below(site.root) == before                                      # reads only

    site.source("c", ["s1"], check="incomplete")
    run = site.api.check_sources([site.data], counts=True, wait_seconds=WAIT)
    assert run["command"][-1] == "--counts"
    assert run["exit_code"] == 1 and run["ok"] is False and "incomplete" in run["exit_code_meaning"]
    console = "\n".join(run["console_tail"])
    assert "1 incomplete or not readable" in console and "INCOMPLETE" not in console

    one = site.api.check_sources([os.path.join(site.data, "c.fake")], wait_seconds=WAIT)
    assert one["exit_code"] == 1 and "INCOMPLETE" in "\n".join(one["console_tail"])


def test_check_sources_refusals(site):
    site.source("a", ["s1"])
    with pytest.raises(OutsideRoots):
        site.api.check_sources([site.data, site.outside])
    with pytest.raises(Refused):
        site.api.check_sources([])
    with pytest.raises(Refused):
        site.api.check_sources(site.data)
    assert site.api.list_jobs()["jobs"] == []
    absent = site.api.check_sources([os.path.join(site.root, "absent")], wait_seconds=WAIT)
    assert absent["exit_code"] == 2 and absent["ok"] is False
    empty = os.path.join(site.root, "empty")
    os.makedirs(empty)
    none = site.api.check_sources([empty], wait_seconds=WAIT)
    assert none["exit_code"] == 1 and "NOT CHECKED" in "\n".join(none["console_tail"])


def test_unknown_what_names_the_new_values(site):
    site.source("a", ["s1"])
    site.configure()
    with pytest.raises(Refused, match="failed_outputs"):
        site.api.read_records(site.config, "nothing")


# ---------------------------------------------------------------- a job that is running again; unreadable files
def test_running_job_counts_only_its_own_records(site):
    site.source("a", ["s1", "s2", "s3"])
    site.configure(fake_sleep=4)
    first = site.api.convert(site.config, wait_seconds=WAIT)
    assert first["ok"] and first["series"]["verified_ok"] == 3
    assert "records_of_earlier_runs" not in first["series"]

    time.sleep(2)                     # the times in the records are in whole seconds
    again = site.api.convert(site.config, force=True, wait_seconds=0)
    try:
        assert again["state"] == "running"
        series = again["series"]
        assert series["to_convert"] == 3 and series["verified_ok"] < 3
        assert series["verified_ok"] + series["records_of_earlier_runs"].get("ok", 0) == 3
        assert "still running" in series["note"] and "earlier" in series["note"]
    finally:
        done = site.api.job_result(again["job_id"], wait_seconds=WAIT)
    assert done["state"] == "finished" and done["series"]["verified_ok"] == 3
    assert "records_of_earlier_runs" not in done["series"] and "earlier runs" in done["series"]["note"]


def test_unreadable_source_files_are_named(site):
    site.source("a", ["s1"])
    with open(os.path.join(site.data, "cut.fake"), "w", encoding="utf8") as fh:
        fh.write("[{")
    site.configure()
    run = site.api.catalog(site.config, wait_seconds=WAIT)
    assert run["state"] == "finished" and run["exit_code"] == 1 and run["ok"] is False
    listed = run["unreadable_source_files"]
    assert listed["source_files_total"] == 1 and listed["source_files"][0]["path"].endswith("cut.fake")
    assert listed["source_files"][0]["reason"] and "improc_check_sources" in listed["meaning"]
    text = run["exit_code_meaning"]
    assert "UNREADABLE SOURCE FILES" in text and "cut.fake" in text and "improc_check_sources" in text
    assert site.api.read_records(site.config)["unreadable_source_files"]["source_files_total"] == 1

    os.remove(os.path.join(site.data, "cut.fake"))
    clean = site.api.catalog(site.config, wait_seconds=WAIT)
    assert clean["ok"] and "unreadable_source_files" not in clean and "UNREADABLE" not in clean["exit_code_meaning"]


def test_record_of_the_starting_second_counts_as_older():
    from improc_mcp import records
    since = records.started("2025-01-01T10:00:00+00:00")
    assert not records.written_since({"status": "ok", "converted_utc": "2025-01-01T10:00:00Z"}, since + 0.9)
    assert not records.written_since({"status": "ok", "converted_utc": "2025-01-01T09:59:59Z"}, since)
    assert records.written_since({"status": "ok", "converted_utc": "2025-01-01T10:00:01Z"}, since)
