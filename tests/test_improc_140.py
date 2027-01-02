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

from improc_mcp import EARLIER_VERSIONS, IMPROC_VERSIONS, api, records
from improc_mcp.api import Api
from improc_mcp.roots import Roots
from improc_mcp.server import INSTRUCTIONS

WAIT = 50


def out_file(site, name, series="s1"):
    return os.path.join(site.out, name, "ome", f"{name}_{series}.ome.tif")


def record_file(site, name, series="s1"):
    return os.path.join(site.out, name, "meta", f"{name}_{series}.conversion.json")


# ---------------------------------------------------------------- versions
@pytest.mark.parametrize("version, tested, older", [("1.4.2", True, False), ("1.4.1", True, False), ("1.4.0", True, True), ("1.3.1", True, True),
                                                    ("1.3.0", False, True), ("1.4", False, True), ("1.4.1rc1", False, False),
                                                    ("1.5.0", False, False), ("1.10.0", False, False), ("2.0", False, False),
                                                    ("unknown", False, False)])
def test_the_version_this_server_is_for(site, monkeypatch, version, tested, older):
    """Any other version is a problem that is named and refuses nothing; of an earlier one the answer says what it gets wrong."""
    monkeypatch.setenv("FAKE_IMPROC_VERSION", version)
    env = site.api.environment()
    assert env["improc_version"] == version and env["improc_versions_expected"] == list(IMPROC_VERSIONS) == ["1.4.2"]
    if version in IMPROC_VERSIONS:
        assert env["ok"] is True and env["problems"] == []
    else:
        assert env["ok"] is False and len(env["problems"]) == 1
        assert env["problems"][0].startswith(f"ImProc {version} is installed; this server is for ImProc 1.4.2")
        assert (f"(it was tested with {version} too)" in env["problems"][0]) is tested
        assert ("converts some images wrongly with the status ok" in env["problems"][0]) is older
        # 1.4.1 has a smaller fault, which needs a damaged source file: it is named, and a run of 1.4.1 can be a plain success
        assert ("lost some bytes among its pixels" in env["problems"][0]) is (version == "1.4.1")
    assert tested is (version in IMPROC_VERSIONS + EARLIER_VERSIONS)
    assert all(known in INSTRUCTIONS for known in IMPROC_VERSIONS)
    site.source("a", ["s1"])
    site.configure()
    run = site.api.convert(site.config, wait_seconds=WAIT)
    assert run["ok"] is True and run.get("improc_version") == (None if version == "unknown" else version)
    assert run["plain_success"] is (not older) and ("improc_version_problem" in run) is older
    assert ("improc_version_note" in run) is (version == "1.4.1")


@pytest.mark.parametrize("line, version", [
    ("[2026-12-26 10:00:00] lmproc 1.4.0 git 8c5efb041c59eb21903f61b06b65f8648bcd9ca7 Bio-Formats 8.0.0", "1.4.0"),
    ("lmproc 1.4.1rc1 git None Bio-Formats 8.0.0", "1.4.1rc1"), ("lmproc: could not start, nothing was run", None),
    ("[2026-12-26 10:00:00] ERROR /data/lmproc 1.4.0 git x.czi: no", None)])
def test_the_line_with_the_version(line, version):
    found = api.VERSION_LINE.match(line)
    assert (found and found[2]) == version


def test_an_answer_about_a_run_says_what_an_earlier_improc_gets_wrong(site, monkeypatch):
    """Also when improc_environment was not called, after a later run, beside a warning, and after a failure."""
    monkeypatch.setenv("FAKE_IMPROC_VERSION", "1.4.0")
    site.source("a", ["s1"])
    site.configure(fake_warnings=["2 .lif file(s) were converted by an earlier version"])
    for run in (site.api.catalog(site.config, wait_seconds=WAIT), site.api.convert(site.config, wait_seconds=WAIT),
                site.api.convert(site.config, steps="render", wait_seconds=WAIT)):
        assert run["exit_code"] == 0 and run["ok"] is True and run["plain_success"] is False and run["improc_version"] == "1.4.0"
        assert "ImProc 1.4.0 ran, an earlier version that converts some images wrongly" in run["exit_code_meaning"]
        problem = run["improc_version_problem"]
        assert problem.startswith("this run was made with ImProc 1.4.0. ") and "Install ImProc 1.4.2 before you convert" in problem
        assert ("ImProc gave 1 warning(s)" in run["exit_code_meaning"]) is (run["steps"] == "catalog,convert")

    monkeypatch.setenv("FAKE_IMPROC_VERSION", "1.4.1")
    site.source("b", [("s1", "FAILED_VERIFICATION")])
    new = site.api.convert(site.config, wait_seconds=WAIT)
    assert new["exit_code"] == 1 and new["improc_version"] == "1.4.1" and "improc_version_problem" not in new
    old = site.api.job_status(run["job_id"])                  # the version is that of the run, not of the one installed now
    assert "later_run" in old and old["improc_version"] == "1.4.0" and old["plain_success"] is False

    monkeypatch.setenv("FAKE_IMPROC_VERSION", "1.3.1")
    failed = site.api.convert(site.config, wait_seconds=WAIT)
    assert failed["exit_code"] == 1 and failed["plain_success"] is False and "1.3.1" in failed["improc_version_problem"]
    assert "NOT A PLAIN SUCCESS" not in failed["exit_code_meaning"]


@pytest.mark.parametrize("version", ["1.4.1", "1.4.0"])
@pytest.mark.parametrize("text", ["lmproc ", "WARNING"])
def test_a_console_that_is_refused_for_one_look_only(site, monkeypatch, version, text):
    """The version and the warnings are read apart: when either cannot be read, a plain success is not known."""
    monkeypatch.setenv("FAKE_IMPROC_VERSION", version)
    site.source("a", ["s1"])
    site.configure()
    run = site.api.convert(site.config, wait_seconds=WAIT)
    assert run["plain_success"] is (version == "1.4.1") and "console_note" not in run
    real = site.api.jobs.console_lines

    def locked(job_id, asked):
        if asked == text:
            raise PermissionError(13, "Permission denied")
        return real(job_id, asked)
    monkeypatch.setattr(site.api.jobs, "console_lines", locked)
    late = site.api.job_status(run["job_id"])
    assert late["ok"] is True and "Permission denied" in late["console_note"] and late["console_tail"]
    assert ("improc_version" in late) is (text == "WARNING")
    # what is known already makes it false; what cannot be read does not make it true
    assert late["plain_success"] is (False if version == "1.4.0" and text == "WARNING" else None)


@pytest.mark.parametrize("version, plain", [("1.4.1", None), ("1.4.0", False)])
def test_an_earlier_version_beside_a_table_that_cannot_be_read(site, monkeypatch, version, plain):
    """After a later run the value is null, and what the catalogue left out is no reason; the version makes it false, and then
    both are."""
    monkeypatch.setenv("FAKE_IMPROC_VERSION", version)
    site.source("a", ["s1"])
    site.configure()
    run = site.api.convert(site.config, wait_seconds=WAIT)
    site.api.convert(site.config, steps="render", wait_seconds=WAIT)
    real = records.settled_text

    def locked(path, *args):
        if path.endswith("catalog_files.csv"):
            raise PermissionError(13, "Permission denied")
        return real(path, *args)
    monkeypatch.setattr(records, "settled_text", locked)
    late = site.api.job_status(run["job_id"])
    assert "later_run" in late and "not_taken_in_unknown" in late and late["plain_success"] is plain
    for key in ("not_taken_in_unknown", "improc_version_problem"):
        assert (f"(see {key})" in late["exit_code_meaning"]) is (plain is False)


# ---------------------------------------------------------------- images to which an earlier version gave a wrong pixel size
def upgraded(site, monkeypatch):
    """Three series of 1.4.0, one of them with a wrong pixel size, and then ImProc 1.4.1."""
    monkeypatch.setenv("FAKE_IMPROC_VERSION", "1.4.0")
    site.source("a", ["s1", "s2"])
    site.source("palm", [("s1", "WRONG_SIZE")])
    site.configure()
    run = site.api.convert(site.config, wait_seconds=WAIT)
    assert run["series"]["verified_ok"] == 3 and run["plain_success"] is False           # nobody knows of the size yet
    monkeypatch.setenv("FAKE_IMPROC_VERSION", "1.4.1")


def by_earlier(site, what="series_status"):
    out = site.api.read_records(site.config, what)
    return out.get("converted_by_earlier_version", {}).get("series_total", 0), out


def test_the_records_say_which_version_wrote_them(site, monkeypatch):
    upgraded(site, monkeypatch)
    for what in ("overview", "series_status"):
        n, out = by_earlier(site, what)
        assert n == 3 and "steps=convert alone" in out["converted_by_earlier_version"]["note"]
    assert [e["improc_version"] for e in out["series"]] == ["1.4.0"] * 3
    os.remove(out_file(site, "a"))                         # an OME-TIFF that is gone has no pixel size
    assert by_earlier(site)[0] == 2
    assert site.api.convert(site.config, force=True, wait_seconds=WAIT)["plain_success"] is True
    assert by_earlier(site)[0] == 0 == by_earlier(site, "overview")[0]


def test_an_upgrade_converts_the_wrong_images_again(site, monkeypatch):
    upgraded(site, monkeypatch)
    for run in (site.api.catalog(site.config, wait_seconds=WAIT), site.api.convert(site.config, steps="render", wait_seconds=WAIT)):
        assert run["exit_code"] == 0 and run["plain_success"] is False and run["improc_version"] == "1.4.1"
        assert run["warnings"]["lines_total"] == 1 and "palm_s1" in run["warnings"]["lines"][0]
        assert "WRONG PIXEL SIZES: ImProc names images" in run["exit_code_meaning"] and run["series"]["verified_ok"] == 3
        assert ("ImProc left out series of this run" in run["exit_code_meaning"]) is (run["steps"] == "render")
    assert site.api.convert(site.config, steps="report", wait_seconds=WAIT)["exit_code"] == 1
    run = site.api.convert(site.config, wait_seconds=WAIT)
    assert run["exit_code"] == 0 and run["plain_success"] is True and "WRONG PIXEL SIZES" not in run["exit_code_meaning"]
    n, out = by_earlier(site)
    assert n == 2 and [e["improc_version"] for e in out["series"]] == ["1.4.0", "1.4.0", "1.4.1"]
    assert "NOT ACCEPTED AS DONE palm_s1" in site.api.read_records(site.config, "run_log", name="NOT ACCEPTED")["lines"][-1]


def test_a_wrong_image_without_its_source_file_is_never_said_to_be_right(site, monkeypatch):
    upgraded(site, monkeypatch)
    site.api.catalog(site.config, wait_seconds=WAIT)              # only a catalogue of 1.4.1 holds the size that the file states
    os.remove(os.path.join(site.data, "palm.fake"))
    run = site.api.convert(site.config, steps="convert", wait_seconds=WAIT)
    assert run["exit_code"] == 1 and run["ok"] is False and run["plain_success"] is False
    assert "WRONG PIXEL SIZES: ImProc names images" in run["exit_code_meaning"] and "NOT A PLAIN" not in run["exit_code_meaning"]
    assert "Put the source files back" in run["warnings"]["lines"][0]
    assert run["series"]["verified_ok"] == 2 and run["series"]["by_status"]["WRONG_PIXEL_SIZE"] == 1
    assert [e["status"] for e in run["series"]["failed_records"]] == ["WRONG_PIXEL_SIZE"]
    n, out = by_earlier(site)
    entry = out["series"][-1]
    assert n == 2 and out["verified_ok"] == 2 and entry["verified"] is False and "must not be used" in entry["meaning"]
    assert entry["improc_version"] == "1.4.0" and "X 0.1 um, stated 0.01 um" in entry["status_reason"]
    again = site.api.convert(site.config, steps="convert", wait_seconds=WAIT)
    assert again["exit_code"] == 1 and again["series"]["by_status"]["WRONG_PIXEL_SIZE"] == 1

    site.source("palm", [("s1", "WRONG_SIZE")])                   # the source file is back
    run = site.api.convert(site.config, wait_seconds=WAIT)
    assert run["exit_code"] == 0 and run["plain_success"] is True and run["series"]["verified_ok"] == 3


def test_all_steps_after_the_source_file_is_gone(site, monkeypatch):
    """The new catalogue does not hold the image: only the lines of the run name it."""
    upgraded(site, monkeypatch)
    os.remove(os.path.join(site.data, "palm.fake"))
    run = site.api.convert(site.config, steps="catalog,convert,render,analyse,report", wait_seconds=WAIT)
    assert run["exit_code"] == 0 and run["plain_success"] is False and run["series"]["to_convert"] == 2
    assert "was not compared with anything" in run["warnings"]["lines"][0] and "palm_s1" in run["warnings"]["lines"][0]
    assert "WRONG PIXEL SIZES" not in run["exit_code_meaning"]


@pytest.mark.parametrize("steps", ["render", "analyse", "report"])
def test_no_picture_over_the_catalogue_of_an_earlier_version(site, monkeypatch, steps):
    """ImProc 1.4.1 stops before it draws a scale bar that can be wrong. The answer repeats why, and what to do."""
    upgraded(site, monkeypatch)
    run = site.api.convert(site.config, steps=steps, wait_seconds=WAIT)
    assert run["exit_code"] == 1 and run["plain_success"] is False
    said = run["exit_code_meaning"].split(". ImProc says: STOPPED: ImProc 1.4.0 or an earlier version wrote the catalogue in ")[1]
    assert "Nothing was done. Run --steps catalog,convert,render,analyse,report once" in said
    assert "exit code 1: failed or not verified: catalogue_of_an_earlier_version 3" in said
    assert site.api.convert(site.config, steps="catalog,convert," + steps, wait_seconds=WAIT)["plain_success"] is True


def test_a_wrong_image_while_the_job_runs(site, monkeypatch):
    """ImProc writes WRONG_PIXEL_SIZE into the record of an earlier run and leaves its time: it is a result of this job."""
    monkeypatch.setenv("FAKE_IMPROC_VERSION", "1.4.0")
    site.source("palm", [("s1", "WRONG_SIZE")])
    site.configure(fake_gate=site.gates("catalog", "series_0"))
    site.api.convert(site.config, wait_seconds=WAIT)
    monkeypatch.setenv("FAKE_IMPROC_VERSION", "1.4.1")
    site.source("a", ["s1"])
    site.source("z", ["s1", "s2"])
    site.api.catalog(site.config, wait_seconds=WAIT)
    os.remove(os.path.join(site.data, "palm.fake"))
    site.gates(close=["series_0"])
    job = site.api.convert(site.config, steps="convert", wait_seconds=1.5)               # the records have whole seconds
    site.gates("series_0")                                                               # and then it waits at z_s2
    end = time.monotonic() + WAIT
    while job["series"]["by_status"].get("ok") != 2 and time.monotonic() < end:
        job = site.api.job_result(job["job_id"], wait_seconds=0.2)
    assert job["state"] == "running" and job["series"]["by_status"] == {"WRONG_PIXEL_SIZE": 1, "ok": 2}
    assert job["series"]["records_of_earlier_runs"] == {} and job["series"]["failed_records_total"] == 1
    site.gates("series_1")
    done = site.api.job_result(job["job_id"], wait_seconds=WAIT)
    assert done["series"]["records_written_by_this_job"] == {"WRONG_PIXEL_SIZE": 1, "ok": 3}


def test_a_run_that_selects_a_part_does_not_speak_for_the_others(site, monkeypatch):
    """Its counts are of all series: how many of the others an earlier version converted stands beside them."""
    upgraded(site, monkeypatch)
    said = "converted and this run did not select: "
    part = site.api.convert(site.config, match_base="a_s1", wait_seconds=WAIT)
    assert part["plain_success"] is True and part["series"]["verified_ok"] == 3 and said + "2." in part["series"]["note"]
    assert said not in site.api.convert(site.config, wait_seconds=WAIT)["series"]["note"]
    site.api.convert(site.config, force=True, wait_seconds=WAIT)
    assert said not in site.api.convert(site.config, match_base="a_s1", wait_seconds=WAIT)["series"]["note"]


def test_the_check_of_one_series_says_what_an_earlier_version_confirms():
    assert "before 1.4.1 can confirm an image with a wrong pixel size or wrong pixels" in api.meaning("verify_series", 0)


def test_an_image_whose_source_file_was_replaced(site):
    """ImProc 1.4.1 makes no picture of it. Its record still says ok, until the step report has said otherwise."""
    site.source("a", ["s1"])
    site.source("b", ["s1"])
    site.configure()
    site.api.convert(site.config, wait_seconds=WAIT)
    os.replace(os.path.join(site.data, "b.fake"), os.path.join(site.data, "b.fake.first"))
    site.source("b", ["s1", "s2"])
    for steps in ("render", "analyse"):
        run = site.api.convert(site.config, steps=steps, wait_seconds=WAIT)
        assert run["exit_code"] == 0 and run["plain_success"] is False and run["series"]["verified_ok"] == 2
        assert "SOURCE FILES CHANGED: ImProc names images whose source file was changed" in run["exit_code_meaning"]
        assert "b_s1" in run["warnings"]["lines"][0]
    time.sleep(1.1)                                               # the table must be newer than the record
    run = site.api.convert(site.config, steps="report", wait_seconds=WAIT)
    assert run["exit_code"] == 1 and "SOURCE FILES CHANGED" in run["exit_code_meaning"]
    assert run["series"]["by_status"] == {"ok": 1, "RECORD_OF_ANOTHER_SOURCE": 1} and run["series"]["verified_ok"] == 1
    assert [e["status"] for e in run["series"]["failed_records"]] == ["RECORD_OF_ANOTHER_SOURCE"]
    entry = site.api.read_records(site.config, "series_status")["series"][1]
    assert entry["verified"] is False and "was not the file that was converted" in entry["meaning"]
    # the same under every later run that converts nothing of it, and also when its OME-TIFF is cut: that of the first file is no help
    said = "NOT A PLAIN SUCCESS: SOURCE FILES CHANGED: when the step report last ran, the source file of 1 series was not the file"
    with open(entry["ome_tiff"], "ab") as fh:
        fh.write(b"more")
    run = site.api.convert(site.config, steps="catalog", wait_seconds=WAIT)
    assert run["exit_code"] == 0 and run["plain_success"] is False and said in run["exit_code_meaning"]
    assert run["series"]["by_status"] == {"ok": 1, "RECORD_OF_ANOTHER_SOURCE": 1, "NO_RECORD": 1}
    # without its source file ImProc cannot compare it, says what is wrong with the OME-TIFF, and leaves nothing out: that a
    # picture is missing would be wrong
    replaced = os.path.join(site.data, "b.fake")
    os.replace(replaced, replaced + ".new")
    assert site.api.read_records(site.config, "series_status")["series"][1]["status"] == "OUTPUT_CHANGED"
    os.truncate(entry["ome_tiff"], os.path.getsize(entry["ome_tiff"]) - 4)
    run = site.api.convert(site.config, steps="render", match_base="_s1$", wait_seconds=WAIT)
    assert run["exit_code"] == 0 and run["plain_success"] is False and said in run["exit_code_meaning"]
    assert "there is no current PNG" not in run["exit_code_meaning"]
    os.replace(replaced + ".new", replaced)
    # the first file is put back: ImProc takes its image as converted, and so does the server, without a new report
    os.replace(replaced, replaced + ".new")
    os.replace(replaced + ".first", replaced)
    entry = site.api.read_records(site.config, "series_status")["series"][1]
    assert entry["verified"] is True and "meaning" not in entry
    os.replace(replaced + ".new", replaced)
    assert site.api.read_records(site.config, "series_status")["series"][1]["verified"] is False
    # what the answer says to do makes it right, although the table is still that of the report before
    run = site.api.convert(site.config, wait_seconds=WAIT)
    assert run["plain_success"] is True and run["series"]["by_status"] == {"ok": 3}


def test_a_note_in_the_record_does_not_make_the_conversion_newer(site, monkeypatch):
    """ImProc 1.4.1 writes what it found for the pixel size into the record of an earlier version, also when it converts nothing:
    the record file is then newer than the report that named the replaced source file, and the image is still that of another file."""
    site.source("a", ["s1"])
    site.configure()
    monkeypatch.setenv("FAKE_IMPROC_VERSION", "1.4.0")
    site.api.convert(site.config, wait_seconds=WAIT)
    monkeypatch.delenv("FAKE_IMPROC_VERSION")
    site.source("a", ["s1", "s2"], check="incomplete")            # refused: ImProc keeps the earlier image and its record
    time.sleep(1.1)                                               # the table must be newer than the record
    site.api.convert(site.config, steps="catalog,report", wait_seconds=WAIT)
    first = site.api.read_records(site.config, "series_status")["series"][0]
    assert first["status"] == "RECORD_OF_ANOTHER_SOURCE" and first["source_replaced"] is True
    time.sleep(1.1)
    run = site.api.convert(site.config, steps="convert", wait_seconds=WAIT)
    with open(record_file(site, "a"), encoding="utf8") as fh:
        assert "pixel_size_compared_later" in json.load(fh)
    log = os.path.join(site.work, "reports", "conversion_log.csv")
    assert os.path.getmtime(record_file(site, "a")) > os.path.getmtime(log)
    assert run["exit_code"] == 1 and run["series"]["verified_ok"] == 0
    assert site.api.read_records(site.config, "series_status")["series"][0]["status"] == "RECORD_OF_ANOTHER_SOURCE"


def test_a_source_file_that_is_back(tmp_path):
    """ImProc compares the file that the catalogue names now, also when it lies in another folder than the one that was converted."""
    first, other = tmp_path / "first" / "a.czi", tmp_path / "other" / "a.czi"
    for path, content in ((first, b"one"), (other, b"another")):
        path.parent.mkdir()
        path.write_bytes(content)
    roots, origin = Roots([str(tmp_path)]), {"source": str(first), "source_used_files_sha256": {str(first): "sha of one"}}

    def state(path, sha):
        return {(str(path), path.stat().st_size, path.stat().st_mtime): sha}

    def back(row, hashes, origin=origin):
        return records.source_is_back(origin, {"path": str(row)}, hashes, roots)

    assert back(first, state(first, "sha of one")) and not back(first, state(first, "sha of another"))
    assert not back(first, {}) and not back(first, state(first, "sha of one"), {"source": str(first)})
    written_on_windows = {"source": "D:\\data\\a.czi", "source_used_files_sha256": {"D:\\data\\a.czi": "sha of one"}}
    assert back(first, state(first, "sha of one"), written_on_windows)          # the archive is read on another system now
    assert not back(first, state(first, "sha of another"), written_on_windows)
    both = state(first, "sha of one") | state(other, "sha of another")
    assert not back(other, both)                                  # the first one is still there, and is not in the sources
    assert back(other, state(other, "sha of one"))                # the archive was moved
    os.remove(first)
    assert not back(first, both)


def test_a_warning_of_the_catalogue(site):
    """ImProc 1.4.1 writes it with two blanks before the word."""
    site.source("a", ["s1"])
    site.configure(fake_catalog_warnings=["1 .czi file(s) hold photos of a slide that Bio-Formats does not give"])
    run = site.api.catalog(site.config, wait_seconds=WAIT)
    assert run["exit_code"] == 0 and run["plain_success"] is False and run["warnings"]["lines_total"] == 1
    assert run["warnings"]["lines"][0].startswith("WARNING: 1 .czi file(s)")


def test_what_a_check_says_beside_its_result(site, monkeypatch):
    """Exit code 0 of a check, and lines that limit it: the answer holds them, also when hundreds of others follow."""
    site.source("a", ["s1"])
    site.source("b", ["s1"], check="ends in zeros")
    site.configure()
    site.api.convert(site.config, steps="catalog,convert,render,analyse", wait_seconds=WAIT)
    lines = ["pixel size X: NOT CONFIRMED: 0.1 um rests on one reading of the source: x", "channel 1: the same name",
             "WARNING the source: the last 9 bytes are zero. Compare it with the file that the microscope saved",
             "pixels of the source: NOT CONFIRMED: they rest on Bio-Formats alone: x", "pixel size Y: confirmed",
             "channel names: channels [0] not compared: the source has no name for them",
             "excitation wavelengths (nm): not compared: differs, but x; source [488.0] file [561.0]",
             "time between time points: NOT CHECKED: the source states none, or the image has one time point; the file says 1.0 s"]
    monkeypatch.setenv("FAKE_IMPROC_VERIFY_LINES", "|".join(lines + ["plane"] * 1000))
    one = site.api.verify_series(os.path.join(site.data, "a.fake"), 0, out_file(site, "a"), os.path.join(site.root, "check"), wait_seconds=WAIT)
    assert one["exit_code"] == 0 and one["ok"] is True
    assert one["warnings"] == {"lines_total": 6, "lines": [lines[0], *lines[2:4], *lines[5:]]}
    assert "6 line(s) of ImProc limit this result (see warnings)" in one["exit_code_meaning"]
    monkeypatch.setenv("FAKE_IMPROC_QA_WARNING", "pixel size of 1 image(s) not confirmed by a second reading of the source")
    qa = site.api.qa(site.config, wait_seconds=WAIT)
    assert qa["exit_code"] == 0 and qa["warnings"]["lines_total"] == 1
    sources = site.api.check_sources([site.data], wait_seconds=WAIT)
    assert sources["exit_code"] == 0 and sources["warnings"]["lines_total"] == 1 and "b.fake" in sources["warnings"]["lines"][0]
    monkeypatch.delenv("FAKE_IMPROC_QA_WARNING")
    assert "warnings" not in site.api.qa(site.config, wait_seconds=WAIT)
    # a warning of a module that the check uses has no "qa_full_run:" in front
    monkeypatch.setenv("FAKE_IMPROC_QA_LINE", "WARNING: source_hashes.csv cannot be read (PermissionError: x)")
    qa = site.api.qa(site.config, wait_seconds=WAIT)
    assert qa["exit_code"] == 0 and qa["warnings"]["lines"] == ["WARNING: source_hashes.csv cannot be read (PermissionError: x)"]
    assert "improc_verify_output names such a file of the output" in qa["exit_code_meaning"]          # what exit code 0 does not say
    # an ImProc after 1.4.1 notes what is not there and is no fault of the outputs
    monkeypatch.setenv("FAKE_IMPROC_QA_LINE", "qa_full_run: note: 1 source file(s) are not where they were converted from: x.fake")
    qa = site.api.qa(site.config, wait_seconds=WAIT)
    assert qa["exit_code"] == 0 and "warnings" not in qa and len(qa["console_notes"]) == 1 and "see console_notes" in qa["exit_code_meaning"]


def test_a_photo_of_a_slide_that_is_not_whole(site):
    """1.4.1 refuses the photo and converts the scans of the same file: no damaged file, and nothing to copy again."""
    site.source("slide", ["scan", ("macro_image", "REFUSED_CUT_PHOTO")])
    site.configure()
    run = site.api.convert(site.config, wait_seconds=WAIT)
    assert run["exit_code"] == 1 and run["series"]["verified_ok"] == 1 and "SOURCE" not in run["exit_code_meaning"]
    meaning = run["series"]["failed_records"][0]["meaning"]
    assert "This is not a crash" in meaning and "look at the photo in ZEN" in meaning


def test_an_expression_that_improc_refuses(site):
    """ImProc ends with exit code 2 and has run nothing; the server must not stop at the same expression."""
    site.source("a", ["s1"])
    site.configure()
    site.api.convert(site.config, wait_seconds=WAIT)
    for part in ({"match": "a("}, {"match_base": "a("}):
        run = site.api.convert(site.config, steps="render", wait_seconds=WAIT, **part)
        assert run["exit_code"] == 2 and "nothing was run" in run["exit_code_meaning"]
        assert any("is not a valid regular expression" in line for line in run["console_tail"])


def test_a_console_that_is_refused_when_render_left_a_series_out(site, monkeypatch):
    site.source("a", ["s1", ("s2", "FAILED_VERIFICATION")])
    site.configure()
    site.api.convert(site.config, wait_seconds=WAIT)
    run = site.api.convert(site.config, steps="render", match_base="a_s2", wait_seconds=WAIT)
    assert run["exit_code"] == 0 and run["plain_success"] is False
    real = site.api.jobs.console_lines

    def locked(job_id, asked):
        if asked == api.LEFT_OUT[0]:
            raise PermissionError(13, "Permission denied")
        return real(job_id, asked)
    monkeypatch.setattr(site.api.jobs, "console_lines", locked)
    late = site.api.job_status(run["job_id"])
    assert late["plain_success"] is None and "Permission denied" in late["console_note"]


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
    assert "a part of what it says is to be done. Read the whole line before you act on it: improc_read_records " in run["warnings"]["note"]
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


@pytest.mark.parametrize("said", api.TABLE_NOT_USED)
def test_a_table_of_hashes_that_could_not_be_used(site, said):
    """ImProc names it, and it changes no image: the line is given, and the run is a plain success all the same."""
    site.source("a", ["s1"])
    table = f"content_hashes.csv cannot be used (PermissionError). {said}"
    site.configure(fake_warnings=[table])
    run = site.api.convert(site.config, wait_seconds=WAIT)
    assert run["warnings"]["lines"] == ["WARNING convert: " + table] and run["plain_success"] is True
    assert "NOT A PLAIN SUCCESS" not in run["exit_code_meaning"]
    # beside a warning that counts, the number is that of the ones that count
    with open(site.config, "a", encoding="utf8") as fh:
        fh.write(f"fake_warnings: {json.dumps([table, 'a run manifest of the output folder cannot be read'])}\n")
    run = site.api.convert(site.config, wait_seconds=WAIT)
    assert run["warnings"]["lines_total"] == 2 and run["plain_success"] is False
    assert "ImProc gave 1 warning(s)" in run["exit_code_meaning"] and "of its 2 lines the others are" in run["exit_code_meaning"]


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
                 "[2026-12-26 00:30:01]   WARNING: 1 .czi file(s) hold", "  WARNING: 1 .czi file(s) hold",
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


@pytest.mark.parametrize("version", ["1.3.1", "1.4.0", "1.4.1"])
def test_figures_of_series_that_are_not_converted(site, monkeypatch, version):
    """render and analyse leave these series out, and end with exit code 0."""
    monkeypatch.setenv("FAKE_IMPROC_VERSION", version)
    monkeypatch.setattr(api, "has_the_fault", lambda version: False)          # its pixel sizes are no matter of this test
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
    assert asked["ok"] is True and asked["plain_success"] is None and "improc_version" not in asked


# ---------------------------------------------------------------- statuses
@pytest.mark.parametrize("version, codes", [("1.3.1", (0, 0)), ("1.4.0", (1, 0)), ("1.4.1", (1, 1))])
def test_an_ome_tiff_that_is_gone_or_has_another_size_is_not_called_verified(site, monkeypatch, version, codes):
    """The exit code of the step report counts the first since ImProc 1.4.0, the second since 1.4.1; the answer names both always."""
    monkeypatch.setenv("FAKE_IMPROC_VERSION", version)
    site.source("a", ["s1", "s2"])
    site.configure()
    site.api.convert(site.config, wait_seconds=WAIT)
    path = out_file(site, "a")
    for status, code, says, todo in (("OUTPUT_CHANGED", codes[1], "another number of bytes", "must not be used. Put the verified"),
                                     ("OUTPUT_MISSING", codes[0], "is not there", "Put the file back")):
        if status == "OUTPUT_CHANGED":
            with open(path, "r+b") as fh:
                fh.truncate(5)                                    # a copy that was stopped
        else:
            os.remove(path)
        listed = site.api.read_records(site.config, "series_status")
        assert listed["by_status"] == {status: 1, "ok": 1} and listed["verified_ok"] == 1
        lost = listed["series"][0]
        assert lost["verified"] is False and todo in lost["meaning"] and lost["ome_tiff"] == path
        run = site.api.convert(site.config, steps="report", wait_seconds=WAIT)
        assert run["exit_code"] == code and run["plain_success"] is False
        assert f"{status.replace('_', ' ')}: of 1 series" in run["exit_code_meaning"] and says in run["exit_code_meaning"]
        assert run["series"]["failed_records_total"] == 1 and run["series"]["failed_records"][0]["status"] == status
        # the next run with the step convert makes it again
        assert site.api.convert(site.config, wait_seconds=WAIT)["series"]["by_status"] == {"ok": 2}


def test_an_ome_tiff_with_another_size_and_one_that_is_gone(site):
    site.source("a", ["s1", "s2", "s3"])
    site.configure()
    run = site.api.convert(site.config, wait_seconds=WAIT)
    os.remove(out_file(site, "a"))
    with open(out_file(site, "a", "s2"), "ab") as fh:
        fh.write(b"more")
    late = site.api.job_status(run["job_id"])
    assert late["ok"] is True and late["plain_success"] is False and late["series"]["verified_ok"] == 1
    assert ("NOT A PLAIN SUCCESS: OUTPUT MISSING: of 1 series" in late["exit_code_meaning"]
            and "NOT A PLAIN SUCCESS: OUTPUT CHANGED: of 1 series" in late["exit_code_meaning"])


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


def test_a_record_that_comes_after_its_file_is_not_a_changed_output(site, monkeypatch):
    """The first look finds the new file and the earlier record, the second one the new record too."""
    site.source("a", ["s1"])
    site.configure()
    site.api.convert(site.config, wait_seconds=WAIT)
    with open(out_file(site, "a"), "ab") as fh:
        fh.write(b"more")

    def meanwhile(_):
        with open(record_file(site, "a"), encoding="utf8") as fh:
            record = json.load(fh)
        with open(record_file(site, "a"), "w", encoding="utf8") as fh:
            json.dump({**record, "output_bytes": os.path.getsize(out_file(site, "a"))}, fh)
    monkeypatch.setattr(records.time, "sleep", meanwhile)
    assert site.api.read_records(site.config, "series_status")["by_status"] == {"ok": 1}


def test_only_what_is_known_to_be_gone_is_called_missing(site, monkeypatch):
    path = os.path.join(site.root, "a.ome.tif")
    assert records.output_fault(path, 3, site.api.roots) == "OUTPUT_MISSING"
    for other in (os.path.join(site.outside, "a.ome.tif"), "a.ome.tif", None):
        assert records.output_fault(other, 3, site.api.roots) == ""
    with open(path, "wb") as fh:
        fh.write(b"abc")
    # a record without the size, or with something else in its place, says nothing about it
    assert [records.output_fault(path, size, site.api.roots) for size in (3, None, "4", 4)] == ["", "", "", "OUTPUT_CHANGED"]
    monkeypatch.setattr(records.os, "stat", lambda _: (_ for _ in ()).throw(PermissionError(13, "Permission denied")))
    assert records.output_fault(path, 4, site.api.roots) == ""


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


def test_what_is_said_of_an_incomplete_file():
    """The reason names the cut file, the warning another fault: both are given, in either order of importance."""
    cut, less = "b (1).czi, another file of the same recording, is incomplete: cut", "the file holds 9 of the 12 time points"
    assert records.note_of({"outcome": "incomplete", "reason": cut, "warning": less}) == f"{cut}. {less}"
    assert records.note_of({"outcome": "incomplete", "reason": cut, "warning": ""}) == cut
    assert records.note_of({"outcome": "ends in zeros", "reason": cut, "warning": less}) == less
    assert records.note_of({"outcome": "not closed", "reason": cut}) == cut and records.note_of({}) == ""


def test_a_recording_that_was_divided_into_several_files(site):
    """ImProc 1.4.1 names the damaged file in its words only; the source is the file that stands for the recording."""
    whole = "Compare every file of the recording"
    site.source("a", ["s1"], check="ends in zeros\na (1).fake")
    site.source("b", ["s1"], check="ends in zeros")
    site.configure()
    run = site.api.convert(site.config, wait_seconds=WAIT)
    look = run["source_check"]["to_look_at"]
    assert run["plain_success"] is False and look["series_ok_total"] == 2 and look["meaning"].count(whole) == 1
    assert "a (1).fake, another file of the same recording: " in json.dumps(look)

    # refused over a verified output: only the line and the table name the file; refused without one, its record does too
    os.remove(site.config)
    site.configure(convert={"on_suspect_source": "refuse"})
    site.source("c", ["s1"], check="ends in zeros\nc (1).fake")
    run = site.api.convert(site.config, wait_seconds=WAIT)
    assert run["exit_code"] == 1 and run["exit_code_meaning"].count(whole) == 1
    assert "a (1).fake, another file of the same recording: " in json.dumps(run["source_check"]["to_look_at"]["source_files"])
    refused = run["source_check"]["refused_suspect"]
    assert whole in refused["meaning"] and [os.path.basename(p) for p in refused["source_files"]] == ["c.fake"]
    assert len(refused["reasons"]) == 1 and "c (1).fake, another file of the same recording: " in refused["reasons"][0]
    site.source("d", ["s1"], check="incomplete\nd (1).fake")
    site.source("e", ["s1"], check="incomplete")
    run = site.api.convert(site.config, wait_seconds=WAIT)
    cut = run["source_check"]["incomplete"]
    assert whole in cut["meaning"] and "d (1).fake, another file of the same recording, is incomplete" in json.dumps(cut)
    of = {os.path.basename(e["source"])[0]: e for e in site.api.read_records(site.config, "series_status")["series"]}
    assert {name: whole in e.get("meaning", "") for name, e in of.items()} == {
        "a": False, "b": False, "c": True, "d": True, "e": False}


def test_a_whole_file_that_cannot_be_converted_as_it_is(site):
    """Since ImProc 1.4.1: a .vsi without .ets files that holds several pictures. The status and the outcome are those of an
    incomplete file, the words are others, and a new copy does not help."""
    site.source("a", ["s1", "s2"], check="whole")
    site.source("b", ["s1"])
    site.configure()
    for _ in range(2):                                   # the second run finds the records of the first
        run = site.api.convert(site.config, wait_seconds=WAIT)
        cut = run["source_check"]["incomplete"]
        assert run["exit_code"] == 1 and "SOURCE INCOMPLETE: " in run["exit_code_meaning"] and "note" not in run["source_check"]
        assert "as a file of its own, do that instead" in cut["meaning"]
        assert [f["path"].endswith("a.fake") for f in cut["source_files"]] == [True]
        assert "another copy of it does not help" in json.dumps(cut["source_files"])
    of = [e for e in site.api.read_records(site.config, "series_status")["series"] if e["status"] == records.SOURCE_REFUSED]
    assert len(of) == 2 and all(e["reason"].startswith(api.WHOLE_LINE) for e in of)
    check = site.api.check_sources([site.data], wait_seconds=WAIT)
    assert check["exit_code"] == 1 and "a whole .vsi that ImProc 1.4.1 refuses" in check["exit_code_meaning"]

    # over an output that was verified before, only the line names the file; converted all the same, it is no plain success
    site.source("c", ["s1"])
    site.api.convert(site.config, match="c.fake", wait_seconds=WAIT)
    site.source("c", ["s1"], check="whole")
    run = site.api.convert(site.config, match="c.fake", wait_seconds=WAIT)
    assert run["exit_code"] == 1 and "SOURCE INCOMPLETE: " in run["exit_code_meaning"]
    assert "a.fake" in run["source_check"]["note"] and "c.fake" not in run["source_check"]["note"]
    os.remove(site.config)
    site.configure(convert={"on_incomplete_source": "convert"})
    run = site.api.convert(site.config, wait_seconds=WAIT)
    assert run["exit_code"] == 0 and run["plain_success"] is False and "note" not in run["source_check"]
    assert "or not convertible as they are" in run["exit_code_meaning"]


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


@pytest.mark.parametrize("version", ["1.4.0", "1.4.1"])
def test_a_copied_archive_without_a_catalogue_of_its_own(site, monkeypatch, version):
    """ImProc 1.4.0 and 1.4.1 stop before they do anything. Why, and what to do, stands in a line of its own, not in its last one."""
    monkeypatch.setenv("FAKE_IMPROC_VERSION", version)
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
    assert site.api.convert(config, steps="catalog,render", wait_seconds=WAIT)["plain_success"] is (version == "1.4.1")


def test_the_table_of_images_with_another_folder(site):
    """ImProc 1.4.1 writes earlier_images.csv when there is something to say. While another program holds the table on Windows, it stops
    before it converts, and a run without `convert` leaves the table as it was: the line that says so is in the answer."""
    site.source("a", ["s1"])
    site.configure()
    assert site.api.convert(site.config, wait_seconds=WAIT)["ok"]
    table = os.path.join(site.work, "earlier_images.csv")
    assert site.api.read_records(site.config)["files_present"]["earlier_images.csv"] is False
    with pytest.raises(records.RecordError, match="only when images of an earlier run have another folder or name now"):
        site.api.read_records(site.config, "earlier_images")
    with open(table, "w", encoding="utf8") as fh:
        fh.write("earlier_image,image_now,image_now_status,earlier_folder_can_be_deleted\n"
                 "2021-11-18_Xx/a_s1,2021-11-19_Xx/a_s1,ok,True\n")
    assert site.api.read_records(site.config)["files_present"]["earlier_images.csv"] is True
    read = site.api.read_records(site.config, "earlier_images")
    assert "delete nothing by it" in read["note"] and "name='earlier_images.csv in'" in read["note"]
    row = read["rows"][0]
    assert row["image_now"] == "2021-11-19_Xx/a_s1" and row["image_now_status"] == "ok"
    os.remove(table)
    os.mkdir(table)                                                                      # the stand-in cannot move it
    run = site.api.convert(site.config, wait_seconds=WAIT)
    assert run["exit_code"] == 1 and run["plain_success"] is False
    said = run["exit_code_meaning"].split(". ImProc says: STOPPED: earlier_images.csv in ")[1]
    assert "Nothing was converted" in said and "Close it, and run again; exit code 1: " in said and "table_in_use 1" in said
    for steps in ("catalog", "report"):
        run = site.api.convert(site.config, steps=steps, wait_seconds=WAIT)
        said = run["exit_code_meaning"].split(". ImProc says: ERROR earlier_images.csv in ")[1]
        assert run["exit_code"] == 1 and "do not use it" in said and "table_in_use 1" in said
    lines = site.api.read_records(site.config, "run_log", name="earlier_images.csv in")["lines"]
    assert ["STOPPED: " in line or "ERROR " in line for line in lines] == [True] * 3


def test_a_copy_of_an_archive_that_is_outside_the_roots(site, monkeypatch):
    """ImProc 1.3.1 goes on with the images of the original there. This server may not read their records: what the lines say is
    known, and nothing else."""
    monkeypatch.setenv("FAKE_IMPROC_VERSION", "1.3.1")
    monkeypatch.setattr(api, "has_the_fault", lambda version: False)          # its pixel sizes are no matter of this test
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
    with open(out_file(site, "a"), "r+b") as fh:                      # as a new conversion with another time in the file
        fh.write(b"new")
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
    site.gates(close=["catalog"])
    site.api.cancel_job(site.api.convert(site.config, wait_seconds=0)["job_id"])      # without force, and before it did anything
    run = site.api.verify_output(site.out, wait_seconds=WAIT)
    assert run["exit_code"] == 1 and "no damage" not in run["exit_code_meaning"]


def test_a_run_that_was_stopped_from_outside():
    text = api.meaning("convert", 130)
    assert "stopped from outside" in text and "start the same steps again" in text and "not an exit code" not in text
    assert "not an exit code that ImProc documents" in api.meaning("convert", 77)
