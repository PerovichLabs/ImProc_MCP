"""What readers who did not know the server found in its answers: an output that is not there (any more), two configurations with one
output_root, tables that are older than the images, copies of which ImProc did not compare the pixel size.

Run: python -m pytest tests/test_other_readers.py       (with the stand-in for ImProc in tests/fake_improc)

Credit: Reilly Perovich, https://orcid.org/0009-0002-2767-9060"""
import csv
import json
import os
import shutil

import pytest

from improc_mcp import records
from improc_mcp.records import BOTH_SIZES_TEXT, LOOK_AT_TEXT, OTHER_FILES_TEXT, OTHER_SIZE_TEXT
from test_job_answers import next_second

WAIT = 50


def test_a_run_whose_output_is_gone_is_no_plain_success(site):
    site.source("a", ["s1", "s2"])
    site.configure()
    run = site.api.convert(site.config, wait_seconds=WAIT)
    assert run["plain_success"] is True and "OUTPUT NOT THERE NOW" not in run["exit_code_meaning"]
    for name in os.listdir(site.out):                                   # the person moves the folder of the images away
        if name != "_pipeline":
            shutil.move(os.path.join(site.out, name), os.path.join(site.outside, name))
    now = site.api.job_status(run["job_id"])
    assert now["ok"] is True and now["plain_success"] is False
    assert "OUTPUT NOT THERE NOW: 2 series" in now["exit_code_meaning"]


def test_a_run_counts_only_the_series_that_it_selected(site):
    site.source("a", ["s1", "s2"])
    site.configure()
    run = site.api.convert(site.config, match_base="s1", wait_seconds=WAIT)
    assert run["plain_success"] is True and "OUTPUT NOT THERE NOW" not in run["exit_code_meaning"]


def test_a_record_of_another_file_of_the_same_name_is_not_this_series(tmp_path):
    from improc_mcp.roots import Roots
    roots = Roots([str(tmp_path)])
    one, two = tmp_path / "one.czi", tmp_path / "two.czi"
    one.write_bytes(b"a" * 200000)
    two.write_bytes(b"a" * 200000)
    assert not records.another_file(str(one), str(two), roots)                    # a copy: the same image
    two.write_bytes(b"a" * 199999 + b"b")
    os.utime(two, (1, 1))
    assert records.another_file(str(one), str(two), roots)                        # as long, and another file
    two.write_bytes(b"a")
    assert records.another_file(str(one), str(two), roots)
    assert not records.another_file(str(one), str(one), roots)
    assert not records.another_file(str(tmp_path / "gone.czi"), str(two), roots)  # moved or renamed: not known
    assert not records.another_file(None, str(two), roots)


def test_a_catalogue_row_of_another_file_makes_the_run_no_plain_success(site):
    """Two configurations with one output_root: the record under the name of a series is of the source file of the other one."""
    site.source("a", ["s1"])
    site.configure()
    run = site.api.convert(site.config, wait_seconds=WAIT)
    assert run["plain_success"] is True
    os.makedirs(os.path.join(site.root, "other"))
    other = os.path.join(site.root, "other", "a.fake")
    with open(other, "w", encoding="utf8") as fh:
        fh.write('[{"name": "s1", "more": "another image"}]')

    path = records.series_status(site.work, site.api.roots)[0]["record"]
    with open(path, encoding="utf8") as fh:
        record = json.load(fh)
    with open(path, "w", encoding="utf8") as fh:
        json.dump({**record, "source": other}, fh)
    now = site.api.job_status(run["job_id"])
    assert now["plain_success"] is False and "OUTPUT NOT THERE NOW: 1 series" in now["exit_code_meaning"]


@pytest.mark.parametrize("version, reason, named", [
    ("1.4.1", "", True), ("1.4.2", "", True), ("", "", True), ("1.5.0", "", False),
    ("1.5.0", "same pixels; whether it states the same pixel size is not known", True)])
def test_copies_whose_pixel_size_was_not_compared_are_named(tmp_path, version, reason, named):
    with open(tmp_path / "catalog_files.csv", "w", encoding="utf8", newline="") as fh:
        out = csv.writer(fh)
        out.writerow(["path", "canonical_copy", "duplicate_relation", "reason"])
        out.writerow(["/r/b.oif", "/r/a.oif", "same-pixels-different-header", reason])
        out.writerow(["/r/c.czi", "/r/a.czi", "identical", ""])                    # the whole file is the same: so is the size
    with open(tmp_path / "catalog_series.csv", "w", encoding="utf8", newline="") as fh:
        out = csv.writer(fh)
        out.writerow(["path", "catalog_version", "duplicate_check"])
        out.writerow(["/r/a.oif", version, ""])
    found = records.sizes_not_compared(str(tmp_path))
    assert bool(found) is named
    if named:
        assert found["source_files"] == [{"path": "/r/b.oif", "converted_for_it": "/r/a.oif"}] and found["source_files_total"] == 1


def test_a_run_with_such_a_copy_is_no_plain_success(site, monkeypatch):
    site.source("a", ["s1"])
    site.configure()
    monkeypatch.setenv("FAKE_IMPROC_SAME_PIXEL_FILES", "1")
    for steps in ("catalog,convert", "render"):
        run = site.api.convert(site.config, steps=steps, wait_seconds=WAIT)
        assert run["exit_code"] == 0 and run["plain_success"] is False and run["pixel_sizes_not_compared"]["source_files_total"] == 1
        assert "PIXEL SIZE OF A COPY NOT COMPARED: ImProc left out 1 source" in run["exit_code_meaning"]
    assert site.api.read_records(site.config, "overview")["pixel_sizes_not_compared"]["source_files_total"] == 1


def test_a_table_of_the_report_says_that_it_is_older_than_the_images(site):
    site.source("a", ["s1", "s2"])
    site.configure()
    site.api.convert(site.config, steps="catalog,convert,report", wait_seconds=WAIT)
    note = site.api.read_records(site.config, "conversion_log")["note"]
    assert "when that step last ran" in note and "OUT OF DATE" not in note
    next_second()
    site.api.convert(site.config, force=True, match_base="s1", wait_seconds=WAIT)
    assert "OUT OF DATE: 1 conversion record(s)" in site.api.read_records(site.config, "conversion_log")["note"]


def test_pngs_without_a_scale_bar_are_named(site):
    site.source("a", ["s1"])
    site.configure()
    run = site.api.convert(site.config, steps="catalog,convert,render", wait_seconds=WAIT)
    assert "pngs_without_scale_bar" not in run and "WITHOUT A SCALE BAR" not in run["exit_code_meaning"]
    with open(os.path.join(site.work, "scale_bar_missing.csv"), "w", encoding="utf8") as fh:
        fh.write("out_folder,base,variant,png,reason\nx,a_s1,merge,/r/a_s1.png,no pixel size\n")
    now = site.api.job_status(run["job_id"])
    assert now["pngs_without_scale_bar"]["pngs"] == [{"png": "/r/a_s1.png", "reason": "no pixel size"}]
    assert "WITHOUT A SCALE BAR: 1 PNG(s)" in now["exit_code_meaning"]


def test_an_image_that_the_catalogue_does_not_name_is_told(site):
    site.source("a", ["s1"])
    site.configure()
    site.api.convert(site.config, wait_seconds=WAIT)
    overview = site.api.read_records(site.config, "overview")
    assert "ome_tiffs_not_in_the_catalogue" not in overview
    image = site.api.read_records(site.config, "series_status")["series"][0]["ome_tiff"]
    shutil.copy(image, os.path.join(os.path.dirname(image), "left.ome.tif"))
    kept = site.api.read_records(site.config, "overview")["ome_tiffs_not_in_the_catalogue"]
    assert kept["files_total"] == 1 and kept["files"][0].endswith("left.ome.tif")


def test_lines_of_the_run_log_are_said_to_be_of_every_run(site):
    site.source("a", ["s1"])
    site.configure()
    site.api.convert(site.config, wait_seconds=WAIT)
    assert "every run" in site.api.read_records(site.config, "run_log", name="lmproc")["note"]


def test_a_stop_during_the_figures_does_not_say_that_images_are_missing():
    from improc_mcp.api import PIPELINE_CODES
    assert "were not converted" not in PIPELINE_CODES[130] and "no record says so" in PIPELINE_CODES[130]


def test_what_to_do_names_who_does_it():
    for text in (OTHER_SIZE_TEXT, OTHER_FILES_TEXT, BOTH_SIZES_TEXT):
        assert "a person edits it" in text and "do not use " in text
    assert "a regular expression" in LOOK_AT_TEXT


def test_a_table_that_cannot_be_read_makes_every_run_no_plain_success(site, monkeypatch):
    """The tables of the catalogue tell what stands in doubt. When one cannot be read, that is not known, also for a run of render."""
    site.source("a", ["s1"])
    site.configure()
    assert site.api.convert(site.config, wait_seconds=WAIT)["plain_success"] is True
    render = site.api.convert(site.config, steps="render", wait_seconds=WAIT)
    assert render["plain_success"] is True

    def refused(work):
        raise records.RecordError("catalog_files.csv cannot be read just now")
    monkeypatch.setattr(records, "sizes_not_compared", refused)
    now = site.api.job_status(render["job_id"])
    assert now["ok"] is True and now["plain_success"] is False
    assert now["not_taken_in_unknown"] == "catalog_files.csv cannot be read just now"
    assert now["exit_code_meaning"].count("(see not_taken_in_unknown)") == 1


def test_a_later_run_leaves_the_doubt_about_the_same_catalogue(site, monkeypatch):
    site.source("a", ["s1"])
    site.configure()
    monkeypatch.setenv("FAKE_IMPROC_SAME_PIXEL_FILES", "1")
    first = site.api.convert(site.config, wait_seconds=WAIT)
    site.api.convert(site.config, steps="convert", wait_seconds=WAIT)
    again = site.api.job_status(first["job_id"])
    assert again["later_run"] and again["plain_success"] is False and "NOT COMPARED" in again["exit_code_meaning"]
    monkeypatch.delenv("FAKE_IMPROC_SAME_PIXEL_FILES")
    site.api.convert(site.config, wait_seconds=WAIT)                           # another catalogue: nothing is known of the first
    again = site.api.job_status(first["job_id"])
    assert again["plain_success"] is None and "NOT COMPARED" not in again["exit_code_meaning"]


def test_the_check_with_the_superseded_files_says_what_changed_means(site):
    site.source("a", ["s1"])
    site.configure()
    site.api.convert(site.config, wait_seconds=WAIT)
    image = site.api.read_records(site.config, "series_status")["series"][0]["ome_tiff"]
    with open(image, "ab") as fh:
        fh.write(b"more")
    plain = site.api.verify_output(site.out, wait_seconds=WAIT)
    both = site.api.verify_output(site.out, include_superseded=True, wait_seconds=WAIT)
    assert plain["exit_code"] == both["exit_code"] == 1
    assert "With include_superseded every" in both["exit_code_meaning"] and "With include_superseded every" not in plain["exit_code_meaning"]
