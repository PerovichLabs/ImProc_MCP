"""
What ImProc 1.4.0 does otherwise than 1.3.1, against the stand-in: warnings about the images of an earlier version that
its exit code does not count, new statuses, output paths that are too long, and the new lines of its checks. Most of these
answers are the same with 1.3.1, where the case can occur there; the stand-in is asked for the version only where it matters.
"""
import json
import os
import shutil
import sys
import time

import pytest

from improc_mcp import IMPROC_VERSIONS, api, records
from improc_mcp.api import Api
from improc_mcp.roots import Roots
from improc_mcp.server import INSTRUCTIONS

WAIT = 50


def out_file(site, name, series="s1"):
    return os.path.join(site.out, name, "ome", f"{name}_{series}.ome.tif")


def record_file(site, name, series="s1"):
    return os.path.join(site.out, name, "meta", f"{name}_{series}.conversion.json")


# ---------------------------------------------------------------- versions
@pytest.mark.parametrize("version, ok", [("1.3.1", True), ("1.4.0", True), ("1.3.0", False), ("1.5.0", False)])
def test_the_versions_this_server_is_for(site, monkeypatch, version, ok):
    monkeypatch.setenv("FAKE_IMPROC_VERSION", version)
    env = site.api.environment()
    assert env["improc_version"] == version and env["ok"] is ok
    assert env["improc_versions_expected"] == list(IMPROC_VERSIONS)
    assert ok or f"ImProc {version} is installed" in env["problems"][0] and "1.3.1 and 1.4.0" in env["problems"][0]
    assert all(known in INSTRUCTIONS for known in IMPROC_VERSIONS)


# ---------------------------------------------------------------- warnings that the exit code does not count
def test_a_run_with_a_warning_is_no_plain_success(site):
    site.source("a", ["s1"])
    names = ", ".join(f"2026/scan_{i:04d}" for i in range(400))
    wrong = f"400 .czi image(s) hold one tile only of a mosaic: {names}. Do not use them. What to do: UPGRADING.md, entry 74"
    site.configure(fake_warnings=["2 .lif file(s) were converted by an earlier version", wrong])
    run = site.api.convert(site.config, wait_seconds=WAIT)
    assert run["exit_code"] == 0 and run["ok"] is True and run["series"]["verified_ok"] == 1
    assert run["plain_success"] is False and "ImProc gave 2 warning(s), which the exit code does not count (see warnings)" in run["exit_code_meaning"]
    assert run["warnings"]["lines_total"] == 2
    assert "names are missing in it: improc_read_records what=run_log, name=WARNING" in run["warnings"]["note"]
    assert wrong in site.api.read_records(site.config, "run_log", name="WARNING")["lines"][-1]
    old, tiles = run["warnings"]["lines"]
    assert old == "WARNING convert: 2 .lif file(s) were converted by an earlier version"
    # a long line loses the names in its middle, never what it says to do
    assert tiles.startswith("WARNING convert: 400 .czi") and tiles.endswith("Do not use them. What to do: UPGRADING.md, entry 74")
    assert len(tiles) < 1600 < len(wrong)

    # the lines are of this job: they are still known when another one has replaced its records
    with open(site.config, "a", encoding="utf8") as fh:
        fh.write("fake_warnings: []\n")
    later = site.api.convert(site.config, wait_seconds=WAIT)
    assert later["plain_success"] is True and "warnings" not in later
    asked = site.api.job_status(run["job_id"])
    assert asked["later_run"]["job_id"] == later["job_id"]
    assert asked["plain_success"] is False and asked["warnings"] == run["warnings"]


def test_a_warning_about_the_java_heap_that_did_not_come_true(site):
    site.source("a", ["s1"])
    site.configure(fake_warnings=["the OME-XML of this file has 9 characters. " + api.HEAP_MAY_FAIL + ". The conversion goes on."])
    run = site.api.convert(site.config, wait_seconds=WAIT)
    assert run["warnings"]["lines_total"] == 1 and run["plain_success"] is True
    assert "NOT A PLAIN SUCCESS" not in run["exit_code_meaning"]


def test_marked_files_are_explained_once(site):
    site.source("a", ["s1"], check="ends in zeros")
    site.configure()
    run = site.api.convert(site.config, wait_seconds=WAIT)
    assert run["warnings"]["lines_total"] == 1 and run["exit_code_meaning"].count("NOT A PLAIN SUCCESS") == 1
    assert "source_check.to_look_at" in run["exit_code_meaning"]


def test_a_warning_about_a_file_that_source_check_does_not_name(site):
    """A file of which a part is missing, and whose record of an earlier version does not say so."""
    site.source("a", ["s1"])
    site.source("b", ["s1"], check="ends in zeros")
    site.configure()
    site.api.convert(site.config, wait_seconds=WAIT)
    site.source("a", ["s1"], check="not checked")
    run = site.api.convert(site.config, wait_seconds=WAIT)
    assert run["exit_code"] == 0 and run["plain_success"] is False and run["warnings"]["lines_total"] == 2
    assert [os.path.basename(f["path"]) for f in run["source_check"]["to_look_at"]["source_files"]] == ["b.fake"]
    assert "ImProc gave 1 warning(s)" in run["exit_code_meaning"] and "; of its 2 lines the others" in run["exit_code_meaning"]
    assert "(see source_check.to_look_at)" in run["exit_code_meaning"]


def test_many_marked_files_are_explained_once(site):
    """source_check names the first 20 of them; the lines about the others are not a second reason."""
    for i in range(22):
        site.source(f"a{i:02d}", ["s1"], check="ends in zeros")
    site.configure()
    run = site.api.convert(site.config, wait_seconds=WAIT)
    assert run["source_check"]["to_look_at"]["source_files_total"] == run["warnings"]["lines_total"] == 22
    assert run["exit_code_meaning"].count("NOT A PLAIN SUCCESS") == 1


def test_what_counts_as_a_warning_line():
    for line in ("WARNING convert: 2 .lif file(s) were", "[2026-12-26 00:30:01] WARNING convert: 2 .lif",
                 "[2026-12-26 00:30:01] [file 1/3] WARNING /data/a.ims: not compared", "improc: WARNING: x.png was changed by",
                 "[2026-12-26 00:30:01] combine: 3 figures. WARNING: the combined PDF of an earlier run could not be moved"):
        assert api.WARNS.match(line), line
    for line in ("[2026-12-26 00:30:01] OK   2026/WARNING_sign_01  1->1 MB", "convert: 3 of /data/WARNING/x.lif",
                 "[2026-12-26 00:30:01] note a/b: no WARNING was given"):
        assert not api.WARNS.match(line), line


def test_a_warning_in_the_record_is_seen_after_later_runs(site):
    site.source("a", [("s1", "WARNED"), "s2"])
    site.configure()
    first = site.api.convert(site.config, wait_seconds=WAIT)
    again = site.api.convert(site.config, wait_seconds=WAIT)                 # skips the series: no WARNING line of its own
    assert first["warnings"]["lines_total"] == 1 and "warnings" not in again
    for run in (first, again):
        assert run["ok"] and run["plain_success"] is False and run["series"]["verified_ok"] == 2
        warned = run["source_check"]["converted_with_a_warning"]
        assert [e["out_base"] for e in warned["series_ok"]] == ["a_s1"] and warned["series_ok_total"] == 1
        assert "8 of the 24 blocks" in warned["series_ok"][0]["record_warning"]
        assert run["exit_code_meaning"].count("NOT A PLAIN SUCCESS") == 1
    entry = site.api.read_records(site.config, "series_status")["series"][0]
    assert entry["verified"] is True and "8 of the 24 blocks" in entry["record_warning"]


def test_the_warnings_of_a_record():
    record = {"source_check": {"outcome": "complete", "warning": "1 of the 3 stack folders hold no .ets file"},
              "verification": {"second_decoder": {"exception": "OSError()", "reason": "nd2 cannot open the file"}}}
    assert records.warnings_of(record) == ["1 of the 3 stack folders hold no .ets file",
                                           "not compared by the second decoder: nd2 cannot open the file"]
    record["source_check"]["outcome"] = "ends in zeros"                       # said by look_at
    assert len(records.warnings_of(record)) == 1
    assert records.warnings_of({"verification": {"second_decoder": {"reason": "no decoder for this format"}}}) == []


@pytest.mark.parametrize("version", ["1.3.1", "1.4.0"])
def test_figures_of_series_that_are_not_converted(site, monkeypatch, version):
    """render and analyse leave these series out, and end with exit code 0."""
    monkeypatch.setenv("FAKE_IMPROC_VERSION", version)
    site.source("a", ["s1", ("s2", "FAILED_VERIFICATION")])
    site.source("b", ["s1"])
    site.configure()
    site.api.convert(site.config, match="a.fake", wait_seconds=WAIT)
    whole = site.api.convert(site.config, steps="render", wait_seconds=WAIT)
    assert whole["exit_code"] == 0 and whole["ok"] is True and whole["plain_success"] is False
    assert "2 series have no verified OME-TIFF (see series): there is no current PNG" in whole["exit_code_meaning"]
    # of a part of the catalogue only the lines of the run say which series it left out
    for part in ({"match": "b.fake"}, {"match_base": "a_s2"}):
        run = site.api.convert(site.config, steps="render", wait_seconds=WAIT, **part)
        assert run["plain_success"] is False and "ImProc left out series of this run" in run["exit_code_meaning"], part
    good = site.api.convert(site.config, steps="render", limit=1, wait_seconds=WAIT)
    assert good["plain_success"] is True and "NOT A PLAIN SUCCESS" not in good["exit_code_meaning"]
    # analyse of ImProc 1.3.1 has no line about a series that was never converted (the stand-in has none for both versions):
    # the selection is then repeated as ImProc makes it, without regard to case and with the limit last
    for part, n in (({"match": "B[.]FAKE$"}, 1), ({"match_base": "b_S1"}, 1), ({"match": "fake", "limit": 3}, 1), ({"match": "b.fake", "limit": 1}, 1),
                    ({"match": "fake", "limit": 1}, 0), ({"match": "a.fake", "match_base": "_s1$"}, 0)):
        run = site.api.convert(site.config, steps="analyse", wait_seconds=WAIT, **part)
        assert run["exit_code"] == 0 and run["plain_success"] is not bool(n), part
        assert (f"{n} series that this run selected have no verified OME-TIFF (see series)" in run["exit_code_meaning"]) is bool(n)


def test_a_console_that_cannot_be_read_leaves_the_success_open(site, monkeypatch):
    site.source("a", ["s1"])
    site.configure()
    run = site.api.convert(site.config, wait_seconds=WAIT)
    assert run["plain_success"] is True

    def refused(*_):
        raise PermissionError(13, "Permission denied")
    monkeypatch.setattr(site.api.jobs, "console_lines", refused)
    asked = site.api.job_status(run["job_id"])
    assert asked["ok"] is True and asked["plain_success"] is None


# ---------------------------------------------------------------- statuses
def test_an_ome_tiff_that_is_gone_is_not_called_verified(site):
    site.source("a", ["s1", "s2"])
    site.configure()
    site.api.convert(site.config, wait_seconds=WAIT)
    os.remove(out_file(site, "a"))
    listed = site.api.read_records(site.config, "series_status")
    assert listed["by_status"] == {"OUTPUT_MISSING": 1, "ok": 1} and listed["verified_ok"] == 1
    lost = listed["series"][0]
    assert lost["verified"] is False and "Put the file back" in lost["meaning"] and lost["ome_tiff"] == out_file(site, "a")

    # ImProc 1.3.1 ends such a run with exit code 0
    run = site.api.convert(site.config, steps="report", wait_seconds=WAIT)
    assert run["exit_code"] == 0 and run["plain_success"] is False and "OUTPUT MISSING: of 1 series" in run["exit_code_meaning"]
    assert run["series"]["failed_records_total"] == 1 and run["series"]["failed_records"][0]["status"] == "OUTPUT_MISSING"


def test_a_file_that_is_replaced_at_this_moment_is_not_missing(site, monkeypatch):
    site.source("a", ["s1"])
    site.configure()
    site.api.convert(site.config, wait_seconds=WAIT)
    path, wait = out_file(site, "a"), records.time.sleep
    shutil.move(path, path + ".new")

    def meanwhile(seconds):
        if os.path.exists(path + ".new"):
            shutil.move(path + ".new", path)
        wait(min(seconds, 0.01))
    monkeypatch.setattr(records.time, "sleep", meanwhile)
    assert site.api.read_records(site.config, "series_status")["by_status"] == {"ok": 1}

    # the record is moved aside too: not converted at this moment
    shutil.move(path, path + ".old")
    record = record_file(site, "a")
    monkeypatch.setattr(records.time, "sleep", lambda _: os.path.exists(record) and os.remove(record))
    assert site.api.read_records(site.config, "series_status")["by_status"] == {"NO_RECORD": 1}


def test_only_what_is_known_to_be_gone_is_called_missing(site, monkeypatch):
    path = os.path.join(site.root, "a.ome.tif")
    assert records.gone(path, site.api.roots) is True
    assert records.gone(os.path.join(site.outside, "a.ome.tif"), site.api.roots) is False
    assert records.gone("a.ome.tif", site.api.roots) is records.gone(None, site.api.roots) is False
    monkeypatch.setattr(records.os, "stat", lambda _: (_ for _ in ()).throw(PermissionError(13, "Permission denied")))
    assert records.gone(path, site.api.roots) is False


def test_an_error_with_a_record_is_not_told_as_an_earlier_output(site):
    site.source("a", [("s1", "ERROR_RECORD"), "s2"])
    site.configure()
    run = site.api.convert(site.config, wait_seconds=WAIT)
    assert run["exit_code"] == 1 and run["series"]["by_status"] == {"FAILED_NOT_CONVERTED": 1, "ok": 1}
    assert "ImProc says: exit code 1: failed or not verified: convert 1; see run.log" in run["exit_code_meaning"]
    failed = run["series"]["failed_records"][0]
    assert failed["error"] == "stand-in error" and "output_moved_to" not in failed
    assert "its conversion ended with an error (see error), or ImProc no longer accepts" in failed["meaning"]


def test_the_record_of_another_file_says_nothing_of_this_one(site):
    """Another source file has the name of the output now: what went wrong with the first one is not its failure."""
    site.source("a", ["s1"], check="incomplete")
    site.configure()
    assert site.api.convert(site.config, wait_seconds=WAIT)["series"]["by_status"] == {"REFUSED_INCOMPLETE_SOURCE": 1}
    with open(record_file(site, "a"), encoding="utf8") as fh:
        record = json.load(fh)
    record["source"] = os.path.join(site.data, "another.fake")
    with open(record_file(site, "a"), "w", encoding="utf8") as fh:
        json.dump(record, fh)
    os.remove(os.path.join(site.work, "source_checks.csv"))
    listed = site.api.read_records(site.config, "series_status")
    entry = listed["series"][0]
    assert entry["status"] == "RECORD_OF_ANOTHER_SOURCE" and entry["record_source"] == record["source"]
    assert "reason" not in entry and "source_check" not in entry and "source_check" not in listed


@pytest.mark.parametrize("source", ["D:\\Microscope\\2026\\a.lif", "D:/Microscope/2026/a.lif", "/mnt/copy/2026/a.lif"])
def test_a_record_that_was_written_on_windows(source):
    row = {"rel": "2026/a.lif", "path": "/data/2026/a.lif", "series": "0"}
    assert records.of_this_series({"source": source, "source_series": 0}, row)
    assert records.of_this_series({"source": source, "source_series": 0}, {**row, "rel": "2026\\a.lif"})
    assert not records.of_this_series({"source": source, "source_series": 0}, {**row, "rel": "2026/b.lif"})
    assert not records.of_this_series({"source": source.replace("a.lif", "xa.lif"), "source_series": 0}, {**row, "rel": "a.lif"})


# ---------------------------------------------------------------- settings and limits
def test_a_suspect_file_that_the_configuration_refuses(site):
    site.source("a", ["s1", "s2"], check="ends in zeros")
    site.source("b", ["s1"])
    site.configure(convert={"on_suspect_source": "refuse"})
    run = site.api.convert(site.config, wait_seconds=WAIT)
    assert run["exit_code"] == 1 and run["series"]["by_status"] == {"REFUSED_SUSPECT_SOURCE": 2, "ok": 1}
    assert run["series"]["refused_source_suspect"] == 2
    check = run["source_check"]
    assert list(check) == ["refused_suspect"] and check["refused_suspect"]["series_refused"] == 2       # no "status ok"
    assert [os.path.basename(p) for p in check["refused_suspect"]["source_files"]] == ["a.fake"]
    assert "SOURCE REFUSED" in run["exit_code_meaning"] and "NOT A PLAIN SUCCESS" not in run["exit_code_meaning"]
    good = site.api.convert(site.config, match="b.fake", wait_seconds=WAIT)
    assert good["exit_code"] == 0 and good["plain_success"] is False and "status ok, but" not in good["exit_code_meaning"]
    # copied again: the last look counts, although the second series has no new record yet
    site.source("a", ["s1", "s2"])
    time.sleep(1.1)                                                                      # the records have whole seconds
    table = os.path.join(site.work, "source_checks.csv")
    shutil.copy(table, table + ".old")
    whole = site.api.convert(site.config, match_base="a_s1", wait_seconds=WAIT)
    assert whole["series"]["by_status"] == {"REFUSED_SUSPECT_SOURCE": 1, "ok": 2}
    assert whole["plain_success"] is True and "source_check" not in whole
    shutil.move(table + ".old", table)                      # a run that was stopped leaves the table of the run before it
    assert "source_check" not in site.api.read_records(site.config, "series_status")


def test_a_suspect_file_with_outputs_of_an_earlier_state(site):
    """ImProc refuses the file and keeps the verified outputs with their records: only its lines tell of the refusal."""
    site.source("a", ["s1", "s2"])
    site.configure(convert={"on_suspect_source": "refuse"})
    assert site.api.convert(site.config, wait_seconds=WAIT)["plain_success"] is True
    site.source("a", ["s1", "s2"], check="ends in zeros")
    run = site.api.convert(site.config, wait_seconds=WAIT)
    assert run["exit_code"] == 1 and run["series"]["by_status"] == {"ok": 2}
    assert "SOURCE REFUSED" in run["exit_code_meaning"]
    kept = run["source_check"]["refused_suspect"]["refused_with_an_earlier_output"]
    assert [os.path.basename(p) for p in kept["source_files"]] == ["a.fake"] and "an earlier run" in kept["meaning"]
    look = run["source_check"]["to_look_at"]
    assert look["series_ok_total"] == 0 and look["source_files_total"] == 1
    assert "or one that was made from the file in another state" in look["meaning"]

    # beside a file of which a refusal is recorded: each is named where it belongs
    site.source("b", ["s1"], check="not closed")
    both = site.api.convert(site.config, wait_seconds=WAIT)["source_check"]["refused_suspect"]
    assert [os.path.basename(p) for p in both["source_files"]] == ["b.fake"] and both["series_refused"] == 1
    assert both["refused_with_an_earlier_output"]["source_files"] == kept["source_files"]
    last = site.api.convert(site.config, match="a.fake", wait_seconds=WAIT)
    assert "SOURCE REFUSED" in last["exit_code_meaning"]
    assert last["source_check"]["refused_suspect"]["refused_with_an_earlier_output"]["source_files"] == kept["source_files"]


def test_an_output_that_could_not_be_moved(site):
    """Windows moves no file that another program has open: ImProc says so in the record, the meaning points to it."""
    site.source("a", ["s1"], check="incomplete")
    site.configure()
    site.api.convert(site.config, wait_seconds=WAIT)
    assert "must not be used" not in site.api.read_records(site.config, "series_status")["series"][0]["meaning"]
    with open(record_file(site, "a"), encoding="utf8") as fh:
        record = json.load(fh)
    for status in ("REFUSED_INCOMPLETE_SOURCE", "FAILED_NOT_CONVERTED", "FAILED_JAVA_HEAP"):
        record.update(status=status, output=out_file(site, "a"), output_not_moved="PermissionError(13, 'Permission denied')")
        with open(record_file(site, "a"), "w", encoding="utf8") as fh:
            json.dump(record, fh)
        entry = site.api.read_records(site.config, "series_status")["series"][0]
        assert entry["output_not_moved"].startswith("PermissionError") and "output_not_moved" in entry["meaning"]
        assert "must not be used" in entry["meaning"] and entry["ome_tiff"] == out_file(site, "a")


def test_series_with_too_long_paths(site):
    site.source("a", [("s1", "LONG"), "s2"])
    site.source("b", ["s1"])
    site.configure()
    for steps in ("catalog,convert", "convert"):                                         # the second reads the table only
        run = site.api.convert(site.config, steps=steps, wait_seconds=WAIT)
        assert run["exit_code"] == 1 and run["series"]["to_convert"] == run["series"]["verified_ok"] == 2
        held = run["series_with_too_long_paths"]
        assert held["series_total"] == 1 and held["series"][0]["name"].endswith("a_s1") and "NOT converted" in held["meaning"]
        text = run["exit_code_meaning"]
        assert "OUTPUT PATHS TOO LONG: 1 series" in text and "path_too_long 1" in text and "does not say" not in text
        assert "hold:PATH_TOO_LONG" not in json.dumps(run.get("series_left_out", {}))
    other = site.api.convert(site.config, steps="convert", match="b.fake", wait_seconds=WAIT)
    assert other["exit_code"] == 0 and other["plain_success"] is False
    assert "which the exit code does not say: 1 series with too long output paths" in other["exit_code_meaning"]
    assert site.api.read_records(site.config)["series_with_too_long_paths"]["series_total"] == 1


def test_a_copied_archive_without_a_catalogue_of_its_own(site, monkeypatch):
    """ImProc 1.4.0 stops before it does anything. Why, and what to do, stands in a line of its own, not in its last one."""
    monkeypatch.setenv("FAKE_IMPROC_VERSION", "1.4.0")
    site.source("a", ["s1"])
    site.configure()
    assert site.api.convert(site.config, wait_seconds=WAIT)["ok"]
    copy, config = os.path.join(site.root, "copy"), os.path.join(site.root, "copy.yaml")
    shutil.copytree(site.out, copy)
    site.api.new_config(config, [site.data], copy, "Etc/UTC")
    run = site.api.convert(config, steps="render", wait_seconds=WAIT)
    assert run["exit_code"] == 1 and run["plain_success"] is False and run["series"]["verified_ok"] == 1
    said = run["exit_code_meaning"].split(". ImProc says: STOPPED: the catalogue in ")[1]
    assert "Nothing was done. Run all steps, or catalog before these steps, with the source files in the folders" in said
    assert "(without them catalog finds no image); exit code 1: failed or not verified: " in said
    assert "catalogue_of_another_place 1" in said
    assert site.api.convert(config, steps="catalog,render", wait_seconds=WAIT)["plain_success"] is True


def test_a_copy_of_an_archive_that_is_outside_the_roots(site):
    """ImProc 1.3.1 goes on with the images of the original there. This server may not read their records: what the lines say is
    known, and nothing else."""
    site.source("a", ["s1"])
    site.source("b", ["s1"])
    first, config = os.path.join(site.outside, "first.yaml"), os.path.join(site.root, "copy.yaml")
    whole = Api(Roots([site.root, site.outside]), os.path.join(site.root, "state2"), sys.executable)
    whole.new_config(first, [site.data], os.path.join(site.outside, "out"), "Etc/UTC")
    assert whole.convert(first, match="a.fake", wait_seconds=WAIT)["ok"]
    copy = os.path.join(site.root, "copy")
    shutil.copytree(os.path.join(site.outside, "out"), copy)
    site.api.new_config(config, [site.data], copy, "Etc/UTC", config_dir=os.path.join(site.root, "copy_config"))
    for steps, part, plain in (("render", {}, False), ("render", {"match": "b.fake"}, False), ("render", {"match": "a.fake"}, None),
                               ("analyse", {}, None), ("analyse", {"match": "b.fake"}, None)):
        run = site.api.convert(config, steps=steps, wait_seconds=WAIT, **part)
        assert run["exit_code"] == 0 and run["series"]["by_status"] == {"RECORD_OUTSIDE_ROOTS": 2}, (steps, part)
        assert run["plain_success"] is plain, (steps, part, run["exit_code_meaning"])
        assert ("ImProc left out series of this run" in run["exit_code_meaning"]) is (plain is False)


def test_the_reason_of_a_refused_file_keeps_its_end(site):
    site.source("a", ["s1"])
    site.configure()
    site.api.catalog(site.config, wait_seconds=WAIT)
    table = os.path.join(site.work, "catalog_files.csv")
    with open(table, "a", encoding="utf8") as fh:
        fh.write(f"x.czi,,unreadable,{'the names of the files ' * 25}. Give the files names without brackets,\n")
    found = site.api.read_records(site.config)["unreadable_source_files"]
    assert found["source_files"][0]["reason"].endswith("Give the files names without brackets")
    assert found["meaning"].index("It says what to do") < found["meaning"].index("improc_check_sources")


# ---------------------------------------------------------------- the checks
def test_a_check_that_could_not_write_its_manifest_is_a_result(site):
    site.source("a", ["s1"])
    site.configure()
    site.api.convert(site.config, wait_seconds=WAIT)
    assert site.api.qa(site.config, wait_seconds=WAIT)["exit_code"] == 0
    open(os.path.join(site.work, "_superseded"), "w").close()
    run = site.api.qa(site.config, wait_seconds=WAIT)
    assert run["exit_code"] == 1 and "only the manifest of this check could not be written" in run["exit_code_meaning"]
    assert "not a result" not in run["exit_code_meaning"]


def test_a_folder_in_which_a_run_was_stopped(site):
    site.source("a", ["s1"])
    site.configure()
    site.api.convert(site.config, wait_seconds=WAIT)
    whole = site.api.verify_output(site.out, wait_seconds=WAIT)
    assert whole["exit_code"] == 0 and "console_notes" not in whole
    open(os.path.join(site.out, "a", "stopped.fake"), "w").close()
    with open(out_file(site, "a"), "ab") as fh:
        fh.write(b"made again")
    run = site.api.verify_output(site.out, wait_seconds=WAIT)
    assert run["exit_code"] == 1 and "was stopped, or goes on" in run["console_notes"][0]
    assert "(see console_notes)" in run["exit_code_meaning"]
    assert "that is no damage. Run the same steps to their end" in run["exit_code_meaning"]


def test_a_folder_in_which_a_run_with_force_was_stopped(site):
    """ImProc 1.3.1 does not say it; the server knows its own jobs."""
    site.source("a", ["s1", "s2"])
    gate = site.gates("catalog", "series_0", "series_1")
    site.configure(fake_gate=gate)
    site.api.convert(site.config, wait_seconds=WAIT)
    site.gates(close=["series_1"])
    forced = site.api.convert(site.config, force=True, wait_seconds=0)
    site.api.cancel_job(forced["job_id"])
    with open(out_file(site, "a"), "ab") as fh:                       # as a new conversion with another time in the file
        fh.write(b"made again")
    site.gates("series_1")
    for more in ({}, {"force": False}):                               # a run without force lists the file not again
        if more:
            site.api.convert(site.config, wait_seconds=WAIT, **more)
        run = site.api.verify_output(site.out, wait_seconds=WAIT)
        assert run["exit_code"] == 1 and "console_notes" not in run
        assert f"Job {forced['job_id']}, a run with force on this folder, did not come to its end" in run["exit_code_meaning"]
    assert site.api.convert(site.config, force=True, wait_seconds=WAIT)["exit_code"] == 0
    with open(out_file(site, "a"), "ab") as fh:
        fh.write(b"damaged")
    site.api.cancel_job(site.api.convert(site.config, wait_seconds=0)["job_id"])      # without force: replaces no such file
    run = site.api.verify_output(site.out, wait_seconds=WAIT)
    assert run["exit_code"] == 1 and "no damage" not in run["exit_code_meaning"]


def test_a_run_that_was_stopped_from_outside():
    text = api.meaning("convert", 130)
    assert "stopped from outside" in text and "start the same steps again" in text and "not an exit code" not in text
    assert "not an exit code that ImProc documents" in api.meaning("convert", 77)
