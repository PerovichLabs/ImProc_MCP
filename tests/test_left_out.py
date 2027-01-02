"""
Images that a run did not convert although its exit code can be 0: series without an acquisition date, files taken for
thumbnails, series left out by a rule, and series whose conversion ended with an error that stands in run.log only.
"""
import csv
import json
import os

import pytest

from improc_mcp import records
from improc_mcp.api import Refused

WAIT = 50


def test_series_without_a_date_are_named_and_no_plain_success(site, monkeypatch):
    site.source("a", ["s1"])
    site.source("b", [("s1", "NODATE"), ("s2", "NODATE")])
    site.configure()
    run = site.api.convert(site.config, wait_seconds=WAIT)
    assert run["exit_code"] == 0 and run["ok"] is True                          # ImProc's own answer, unchanged ...
    assert run["plain_success"] is False and run["series"]["to_convert"] == 1       # ... and what it does not say
    held = run["series_without_a_date"]
    assert held["series_total"] == 2 and [s["name"] for s in held["series"]] == ["s1", "s2"]
    assert held["series"][0]["path"].endswith("b.fake") and "undated.action: convert" in held["meaning"]
    assert "2 series without an acquisition date (see series_without_a_date)" in run["exit_code_meaning"]
    assert site.api.read_records(site.config)["series_without_a_date"]["series_total"] == 2
    # a run without the catalogue step did not decide this: ImProc 1.4.1 says all the same that they are held
    only = site.api.convert(site.config, steps="convert", wait_seconds=WAIT)
    assert only["exit_code"] == 0 and only["plain_success"] is False and "series_without_a_date" not in only
    assert "NOT A PLAIN SUCCESS: ImProc held back 2 series and did not convert them" in only["exit_code_meaning"]
    assert only["exit_code_meaning"].count("NOT A PLAIN SUCCESS") == 1
    monkeypatch.setenv("FAKE_IMPROC_VERSION", "1.4.0")
    only = site.api.convert(site.config, steps="convert", wait_seconds=WAIT)
    assert "ImProc held back" not in only["exit_code_meaning"] and only["improc_version"] == "1.4.0"
    monkeypatch.delenv("FAKE_IMPROC_VERSION")

    # the way out that is given works
    with open(site.config, "a", encoding="utf8") as fh:
        fh.write("undated:\n  action: convert\n")
    run = site.api.convert(site.config, wait_seconds=WAIT)
    assert run["plain_success"] is True and run["series"]["verified_ok"] == 3 and "series_without_a_date" not in run


def test_a_file_taken_for_a_thumbnail_is_not_said_to_lack_its_pixels(site):
    for name, mark in (("a", None), ("b", ".thumbnail"), ("c", ".nopixels")):
        site.source(name, ["s1"])
        if mark:
            open(os.path.join(site.data, name + ".fake" + mark), "w").close()
    site.configure()
    run = site.api.convert(site.config, wait_seconds=WAIT)
    assert run["exit_code"] == 0 and run["plain_success"] is False
    for key, name in (("source_files_taken_for_thumbnails", "b.fake"), ("source_files_without_pixel_data", "c.fake")):
        assert run[key]["source_files_total"] == run[key]["without_a_converted_copy"] == 1
        assert run[key]["source_files"][0]["path"].endswith(name) and f"(see {key})" in run["exit_code_meaning"]


def test_the_kinds_of_header_only_are_told_apart(tmp_path):
    with open(tmp_path / "catalog_files.csv", "w", encoding="utf8") as fh:
        fh.write("path,file_class,reason,converted_copy\n"
                 "photo.lif,header_only,; only cellSens thumbnail readable,\n"
                 "x.vsi,header_only,; only cellSens thumbnail readable,\n"                 # its .ets files hold no image
                 "z.vsi,header_only,taken in place of x.vsi; only cellSens thumbnail readable,\n"            # a copy of x.vsi
                 "y.vsi,header_only,no .ets pixel folder; only cellSens thumbnail readable,/elsewhere/y.vsi\n")
    found = records.not_taken_in(str(tmp_path))
    # the second one: its .ets files are there, and hold a small colour image or none that can be read
    assert [f["path"] for f in found["source_files_taken_for_thumbnails"]["source_files"]] == ["photo.lif", "x.vsi", "z.vsi"]
    lack = found["source_files_without_pixel_data"]
    assert [f["path"] for f in lack["source_files"]] == ["y.vsi"] and lack["without_a_converted_copy"] == 0
    assert all("happens to have its name" in found[key]["meaning"] for key in found)


def test_photos_of_slides_of_which_no_image_is_made(tmp_path):
    """The scans of such a .czi are converted (file_class raw); ImProc 1.4.1 says it in the column reason."""
    with open(tmp_path / "catalog_files.csv", "w", encoding="utf8") as fh:
        fh.write("path,file_class,reason,converted_copy\n"
                 "a.czi,raw,the file holds a photo of the slide of which Bio-Formats gives no image; so there is none in the output,\n"
                 "b.czi,raw,Bio-Formats gives a part of the photo of the label only: 10 x 10 pixels; no image is made of it,\n"
                 "c.czi,raw,,\n")
    found = records.not_taken_in(str(tmp_path))
    assert list(found) == ["photos_of_slides_left_out"] and found["photos_of_slides_left_out"]["source_files_total"] == 2
    assert "Look at the photo in ZEN" in found["photos_of_slides_left_out"]["meaning"]


def test_folders_that_were_not_searched(tmp_path):
    """A folder that is not there and a link (access_denied.csv), and the folders of a source inside output_root (excluded_paths.csv)."""
    with open(tmp_path / "access_denied.csv", "w", encoding="utf8") as fh:
        fh.write("path,error,winerror,errno\n/n/gone,\"FileNotFoundError(2, 'No such file or directory')\",,2\n"
                 "/d/link,a link to /e/real: not followed,,\n")
    with open(tmp_path / "excluded_paths.csv", "w", encoding="utf8") as fh:
        fh.write("path,rule,reason,n_files,bytes\n"
                 "/d/out/raw/day1,exclude_paths:/d/out,output_root of this run (always excluded),4,100\n"
                 "/d/out,exclude_paths:/d/out,output_root of this run (always excluded),9,900\n"          # as it should be
                 "/d/old,exclude_dir_names:old,,3,30\n")                                                  # asked for
    found = records.not_taken_in(str(tmp_path))["folders_not_read"]
    assert [f["path"] for f in found["folders"]] == ["/n/gone", "/d/link", "/d/out/raw/day1"]
    assert "lies inside output_root (/d/out)" in found["folders"][2]["error"]
    assert not records.not_taken_in(str(tmp_path), tables=("catalog_files.csv",))        # a run that did not write these tables


def test_links_between_the_sources_and_the_output_folder(site):
    """ImProc goes by the names of the folders, not by the place to which a link leads."""
    real, elsewhere = os.path.join(site.out, "raw"), os.path.join(site.root, "elsewhere")
    os.makedirs(real)
    os.makedirs(elsewhere)
    to_output, in_output = os.path.join(site.root, "to_output"), os.path.join(site.out, "link")
    try:
        os.symlink(real, to_output, target_is_directory=True)
        os.symlink(elsewhere, in_output, target_is_directory=True)
    except OSError as err:
        pytest.skip(f"no links can be made here: {err}")
    with pytest.raises(Refused, match="lies inside output_root"):
        site.api.new_config(site.config, [in_output], site.out, "Etc/UTC")
    assert site.api.new_config(site.config, [to_output], site.out, "Etc/UTC")["ok"] is True


@pytest.mark.parametrize("version", ["1.4.1", "1.4.0"])
def test_a_source_folder_inside_the_output_folder(site, monkeypatch, version):
    monkeypatch.setenv("FAKE_IMPROC_VERSION", version)
    raw = os.path.join(site.out, "raw")
    os.makedirs(os.path.join(raw, "day1"))
    with pytest.raises(Refused, match="lies inside output_root"):
        site.api.new_config(site.config, [site.data, raw], site.out, "Etc/UTC")
    assert not os.path.exists(site.config)
    # a configuration that was not written by this server
    site.source("a", ["s1"])
    site.configure(sources=[site.data, raw])
    run = site.api.convert(site.config, wait_seconds=WAIT)
    assert run["folders_not_read"]["folders_total"] == 1 and run["plain_success"] is False
    said = {"1.4.1": (1, "SOURCE FOLDERS NOT READ: 1 folder(s)"), "1.4.0": (0, "1 folder(s) in the sources that were not searched")}[version]
    assert run["exit_code"] == said[0] and said[1] in run["exit_code_meaning"]
    assert (f"ImProc says: catalog FAILED: the source folder {raw} lies inside output_root" in run["exit_code_meaning"]) is (version == "1.4.1")


def test_a_folder_with_nothing_but_undated_images_says_what_was_left_out(site):
    site.source("a", [("s1", "NODATE")])
    site.configure()
    run = site.api.convert(site.config, wait_seconds=WAIT)
    assert run["exit_code"] == 1 and "nothing else to convert: 1 series without" in run["exit_code_meaning"]
    # the catalogue alone found an image, so it ends with 0; without any it ends with 1
    assert site.api.catalog(site.config, wait_seconds=WAIT)["exit_code"] == 0
    os.remove(os.path.join(site.data, "a.fake"))
    empty = site.api.catalog(site.config, wait_seconds=WAIT)
    assert empty["exit_code"] == 1 and "finds no image series" in empty["exit_code_meaning"]


def test_series_left_out_by_a_rule_are_counted(site):
    site.source("a", ["s1", ("s2", "DUPLICATE")])
    site.configure()
    run = site.api.convert(site.config, wait_seconds=WAIT)
    assert run["series_left_out"]["by_action"] == {"skip:duplicate-series": 1} and run["plain_success"] is True


def test_files_of_other_types_are_counted_by_their_ending(site):
    site.source("a", ["s1"])
    for name in ("cells.STK", "old.zvi", "more.zvi", "export.tif", "notes"):
        open(os.path.join(site.data, name), "w").close()
    site.configure()
    run = site.api.convert(site.config, wait_seconds=WAIT)
    assert run["files_left_out"]["by_class"] == {"other": {".stk": 1, ".zvi": 2, "(none)": 1}, "derived_tif": {".tif": 1}}
    assert ".lsm and .ims" in run["files_left_out"]["meaning"]
    assert run["exit_code"] == 0 and run["plain_success"] is True               # texts and exports are no fault
    assert site.api.read_records(site.config)["files_left_out"] == run["files_left_out"]


def test_the_endings_of_the_files_left_out_do_not_fill_the_answer(tmp_path):
    with open(tmp_path / "catalog_files.csv", "w", encoding="utf8") as fh:
        fh.write("path,file_class,reason,converted_copy\n" + "".join(f"x.e{i},other,,\n" for i in range(50)))
    ends = records.not_taken_in(str(tmp_path))["files_left_out"]["by_class"]["other"]
    assert len(ends) == 21 and ends["(others)"] == 30


def test_a_series_that_failed_without_a_record_is_explained(site):
    site.source("a", ["s1", ("s2", "NO_RECORD")])
    site.configure()
    run = site.api.convert(site.config, wait_seconds=WAIT)
    assert run["exit_code"] == 1 and run["series"]["by_status"] == {"ok": 1, "NO_RECORD": 1}
    assert "name=ERROR" in run["series"]["note"]
    entry = site.api.read_records(site.config, "series_status", name="NO_RECORD")["series"][0]
    assert "run.log" in entry["meaning"]
    log = site.api.read_records(site.config, "run_log", name="ERROR")
    assert log["lines_total"] == 1 and "a_s2: OSError" in log["lines"][0]


def test_two_series_of_one_name_can_both_be_read(site):
    for folder in ("day1", "day2"):
        os.makedirs(os.path.join(site.data, folder))
    site.source(os.path.join("day1", "a"), ["s1"])
    site.configure()
    site.api.convert(site.config, wait_seconds=WAIT)
    # as ImProc's catalogue has it when two session folders hold a file of the same name
    table = os.path.join(site.work, "catalog_series.csv")
    with open(table, encoding="utf8") as fh:
        lines = fh.read().splitlines()
    other = os.path.join(site.out, "other", "ome")
    lines.append(lines[1].replace(os.path.join(site.out, "a", "ome"), other))
    with open(table, "w", encoding="utf8") as fh:
        fh.write("\n".join(lines) + "\n")
    with pytest.raises(Refused, match="ask again with one of these") as err:
        site.api.read_records(site.config, "series_record", name="a_s1")
    assert f"{other}/a_s1" in str(err.value)
    assert site.api.read_records(site.config, "series_record", name=f"{other}/a_s1")["status"] == "NO_RECORD"


# ---------------------------------------------------------------- records of ImProc 1.3.0 and of moved folders
def test_the_mark_of_a_file_counts_for_records_without_a_check(site):
    site.source("a", ["s1", "s2"], check="ends in zeros")
    site.configure()
    site.api.convert(site.config, wait_seconds=WAIT)
    for base in ("a_s1", "a_s2"):                                   # as ImProc 1.3.0 wrote them
        path = os.path.join(site.out, "a", "meta", base + ".conversion.json")
        with open(path, encoding="utf8") as fh:
            rec = json.load(fh)
        del rec["source_check"]
        with open(path, "w", encoding="utf8") as fh:
            json.dump(rec, fh)
    again = site.api.convert(site.config, wait_seconds=WAIT)
    assert again["series"]["verified_ok_to_look_at"] == 2 and again["plain_success"] is False
    assert again["source_check"]["to_look_at"]["series_ok_total"] == 2
    entry = site.api.read_records(site.config, "series_status")["series"][0]
    assert entry["look_at"] is True and "source_checks.csv" in entry["source_check_from"]


def test_a_refused_file_whose_series_keep_an_earlier_output(site):
    site.source("a", ["s1", "s2"])
    site.configure()
    site.api.convert(site.config, wait_seconds=WAIT)
    # as ImProc writes it when the file was copied again and broke off: the earlier output is kept, with its record
    table = os.path.join(site.work, "source_checks.csv")
    with open(table, encoding="utf8") as fh:
        text = fh.read()
    with open(table, "w", encoding="utf8") as fh:
        fh.write(text.replace("complete", "incomplete"))
    cut = site.api.read_records(site.config)["source_check"]["incomplete"]
    assert cut["series_refused"] == 0 and cut["series_with_a_verified_output"] == 2


def test_names_that_begin_with_a_space_are_the_same_file():
    row = {"series": "0", "rel": os.path.join(" day2", "a.lif"), "path": os.path.join(os.sep, "data", " day2", "a.lif")}
    assert records.of_this_series({"source": row["path"], "source_series": 0}, row)
    assert not records.of_this_series({"source": os.path.join(os.sep, "data", "day2", "a.lif"), "source_series": 0}, row)


def test_the_place_of_an_output_is_the_one_it_has_now(site):
    site.source("a", ["s1"])
    site.configure()
    site.api.convert(site.config, wait_seconds=WAIT)
    moved = os.path.join(site.root, "archive")
    os.rename(site.out, moved)
    with open(site.config, encoding="utf8") as fh:
        text = fh.read().replace(json.dumps(site.out)[1:-1], json.dumps(moved)[1:-1])
    with open(site.config, "w", encoding="utf8") as fh:
        fh.write(text)
    assert site.api.convert(site.config, wait_seconds=WAIT)["series"]["verified_ok"] == 1
    entry = site.api.read_records(site.config, "series_status")["series"][0]
    assert entry["ome_tiff"].startswith(moved) and os.path.isfile(entry["ome_tiff"])


# ---------------------------------------------------------------- tables and records that cannot be read, or are long
def test_a_table_that_cannot_be_read_is_not_an_empty_one(site, monkeypatch):
    site.source("a", ["s1"])
    site.configure()
    run = site.api.convert(site.config, wait_seconds=WAIT)
    real = records.settled_text

    def locked(path, *args):
        if path.endswith("catalog_files.csv"):
            raise PermissionError(13, "Permission denied")
        return real(path, *args)
    monkeypatch.setattr(records, "settled_text", locked)
    with pytest.raises(records.RecordError, match="catalog_files.csv cannot be read"):
        site.api.read_records(site.config)
    late = site.api.job_status(run["job_id"])
    assert "cannot be read" in late["not_taken_in_unknown"] and late["plain_success"] is False


def test_a_table_that_is_written_for_long_is_not_given_in_part(tmp_path, monkeypatch):
    table = str(tmp_path / "catalog_files.csv")
    with open(table, "w", encoding="utf8") as fh:
        fh.write("path,file_class,reason\n")

    def goes_on(seconds):
        with open(table, "a", encoding="utf8") as fh:
            fh.write("a.fake,raw,\n")
    monkeypatch.setattr(records.time, "sleep", goes_on)
    with pytest.raises(records.RecordError, match="being written"):
        records.settled_text(table, wait=0.2)


def test_a_record_with_thousands_of_source_files_fits():
    files = {f"/data/a.oif.files/s_C001Z{i:04d}.tif": "ab" * 32 for i in range(1000)}
    record = {"status": "ok", "source_used_files_sha256": files, "plane_sha256": ["ab" * 32] * 500,
              "plane_zct": [[z, 0, 0] for z in range(500)]}
    short = records.short_record(record)
    assert records.length(short) < 5000 and "20 of 1000" in short["note_source_used_files"]
    part = records.part_of_record(record, 0, 500)
    assert part["planes_returned"] > 200 and records.length(part) < records.MAX_ANSWER_CHARS + 1000
    few = {"status": "ok", "source_used_files_sha256": dict(list(files.items())[:30])}
    assert records.short_record(few) == few                        # not cut when it fits


def test_a_copy_with_another_pixel_size(site, monkeypatch):
    """Two files, the same pixels, two pixel sizes: ImProc converts one of them. It warns in the step catalog only, and the image is no
    better after a run of the other steps."""
    site.source("a", ["s1", ("s2", "DUPLICATE")])
    site.configure()
    run = site.api.convert(site.config, wait_seconds=WAIT)
    assert run["plain_success"] is True and "other_pixel_sizes" not in run             # ImProc 1.4.1 does not say it
    monkeypatch.setenv("FAKE_IMPROC_OTHER_SIZE", "1")
    run = site.api.convert(site.config, wait_seconds=WAIT)
    assert run["exit_code"] == 0 and run["plain_success"] is False and run["other_pixel_sizes"]["series_total"] == 1
    assert run["warnings"]["lines_total"] == 1 and "ANOTHER PIXEL SIZE" in run["exit_code_meaning"]
    for steps in ("convert", "render"):
        later = site.api.convert(site.config, steps=steps, wait_seconds=WAIT)
        assert later["exit_code"] == 0 and later["ok"] is True and later["plain_success"] is False and "warnings" not in later
        assert "ANOTHER PIXEL SIZE IN A COPY: for 1 series" in later["exit_code_meaning"]
    entry = site.api.read_records(site.config, "overview")["other_pixel_sizes"]["series"][0]
    assert entry["series"] == "1" and "X 0.2 um here, 0.1 um there" in entry["duplicate_check"]


def test_a_recording_that_can_be_incomplete(site, monkeypatch):
    site.source("a", ["s1"])
    site.configure()
    monkeypatch.setenv("FAKE_IMPROC_OTHER_FILES", "1")
    for steps in ("catalog,convert", "convert"):
        run = site.api.convert(site.config, steps=steps, wait_seconds=WAIT)
        assert run["exit_code"] == 0 and run["plain_success"] is False and run["recordings_in_doubt"]["source_files_total"] == 1
    assert "RECORDINGS THAT CAN BE INCOMPLETE: 1 .oir files" in run["exit_code_meaning"]
    assert site.api.read_records(site.config, "overview")["recordings_in_doubt"]["source_files"][0]["path"].endswith("a.fake")


def table(folder, name, rows):
    with open(folder / name, "w", encoding="utf8", newline="") as fh:
        writer = csv.DictWriter(fh, list(dict.fromkeys(key for row in rows for key in row)))
        writer.writeheader()
        writer.writerows(rows)


def test_the_sizes_of_copies_are_compared_for_an_improc_that_does_not_say_it(tmp_path):
    """The columns of catalog_series.csv of ImProc 1.4.1."""
    def series(path, number, size, of=""):
        return {"path": path, "series": number, "name": f"Image {number}", "action": "skip:duplicate-series" if of else "convert", "duplicate_of": of,
                "physical_size_x_um": size, "physical_size_y_um": size, "physical_size_z_um": ""}
    rows = [series("a.czi", 0, "0.1"), series("a.czi", 1, "0.1"), series("a.czi", 2, ""), series("a.lif", 0, "0.5"),
            series("b.czi", 0, "0.2", "a.czi::s0"), series("c.czi", 0, "0.1000000001", "a.czi::s1"), series("d.czi", 0, "0.1", "a.czi::s2"),
            series("b.lif", 0, "0.4", "a.lif::Image 0"), series("e.czi", 0, "0.3", "gone.czi::s0"),
            {**series("f.czi", 0, "0.3"), "duplicate_of": "DIFFERENT-PIXELS: same key as a.czi::s0 (kept)"}]
    table(tmp_path, "catalog_series.csv", rows)
    found = records.other_pixel_sizes(str(tmp_path))
    assert found["series_total"] == 3 and [e["source"] for e in found["series"]] == ["b.czi", "d.czi", "b.lif"]
    assert found["series"][0]["duplicate_check"].endswith("a.czi series 0: X 0.2 um here, 0.1 um there; Y 0.2 um here, 0.1 um there")
    assert found["meaning"] == records.OTHER_SIZE_TEXT and not any(e["both_converted"] for e in found["series"])
    assert "X 0.1 um here, none there" in found["series"][1]["duplicate_check"]
    table(tmp_path, "catalog_series.csv", rows[:4])
    assert records.other_pixel_sizes(str(tmp_path)) == {}


def test_copies_with_another_size_that_are_both_converted(tmp_path):
    """The columns and words of ImProc 1.5, for one series and for a whole file with pixel files of its own. A third file, left out as a copy of
    the second, has the size of that one and is not named."""
    sizes = "X 0.2 um here, 0.1 um there; Y 0.2 um here, 0.1 um there"
    row = {"series": 0, "name": "", "action": "convert", "duplicate_of": "", "duplicate_check": "", "physical_size_x_um": "0.1"}
    table(tmp_path, "catalog_series.csv", [
        {**row, "path": "a.czi"}, {**row, "path": "a.oif"}, {**row, "path": "b.oif", "physical_size_x_um": "0.2"},
        {**row, "path": "b.czi", "physical_size_x_um": "0.2", "duplicate_of": "SAME-PIXELS-OTHER-SIZE: same pixels as a.czi::s0 (kept)",
         "duplicate_check": f"same pixels, but another pixel size than a.czi series 0: {sizes}"},
        {**row, "path": "c.czi", "physical_size_x_um": "0.2", "action": "skip:duplicate-series", "duplicate_of": "b.czi::s0"}])
    table(tmp_path, "catalog_files.csv", [
        {"path": "a.oif", "duplicate_relation": "", "reason": "Olympus"},
        {"path": "b.oif", "duplicate_relation": "same-pixels-OTHER-PIXEL-SIZE (kept)",
         "reason": f"same PIXEL files as a.oif, but another pixel size: both kept; series 0: {sizes}"}])
    found = records.other_pixel_sizes(str(tmp_path))
    assert [e["source"] for e in found["series"]] == ["b.czi", "b.oif"] and all(e["both_converted"] is True for e in found["series"])
    assert found["meaning"] == records.BOTH_SIZES_TEXT and all(e["duplicate_check"].endswith(sizes) for e in found["series"])


def test_oir_recordings_of_which_only_the_first_file_is_the_same(tmp_path):
    """The columns of catalog_files.csv of ImProc 1.4.1, which compares the first file only."""
    def file(path, kind, sha="", size="9"):
        return {"path": path, "bytes": size, "file_class": kind, "reason": "", "content_sha256": sha}
    whole = [file("/one/r.oir", "duplicate", "1"), file("/one/r_00001", "other"), file("/two/r.oir", "raw", "1")]
    same = [file("/three/q.oir", "raw", "2"), file("/three/q_00001", "other"), file("/four/s.oir", "duplicate", "2"), file("/four/s_00001", "other")]
    table(tmp_path, "catalog_files.csv", whole + same)
    found = records.recordings_in_doubt(str(tmp_path))
    assert found["source_files_total"] == 2 and [e["path"] for e in found["source_files"]] == ["/one/r.oir", "/two/r.oir"]
    assert "1 further file(s) here; duplicate" in found["source_files"][0]["reason"] and "0 further file(s) here; raw" in found["source_files"][1]["reason"]
    table(tmp_path, "catalog_files.csv", same)
    assert records.recordings_in_doubt(str(tmp_path)) == {}
    same[-1]["bytes"] = "8"                      # a further file that was cut short
    table(tmp_path, "catalog_files.csv", same)
    assert records.recordings_in_doubt(str(tmp_path))["source_files_total"] == 2
