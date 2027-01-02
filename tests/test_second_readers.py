"""Whether something beside Bio-Formats confirmed the pixels of an image, and whether Bio-Formats is the file that ImProc was tested
with: what the answers say of it, with the stand-in. An ImProc after 1.4.1 reads more formats a second time and names its Bio-Formats."""
import json
import os

import pytest

from improc_mcp import IMPROC_VERSIONS, records
from improc_mcp.api import LINK_LINE

WAIT = 50


@pytest.fixture
def right_version(monkeypatch):
    monkeypatch.setenv("FAKE_IMPROC_VERSION", IMPROC_VERSIONS[0])           # any other is a problem of its own


def test_another_bioformats_is_a_problem_of_the_environment(site, monkeypatch, right_version):
    env = site.api.environment()                 # ImProc 1.4.1 names no file: nothing is said
    assert env["ok"] is True and not any(key.startswith("bioformats_") and key != "bioformats_jar" for key in env)
    monkeypatch.setenv("FAKE_IMPROC_JAR", "tested")
    env = site.api.environment()
    assert env["ok"] is True and env["bioformats_jar_is_the_tested_file"] is True and env["bioformats_tested"] == "9.0.0"
    monkeypatch.setenv("FAKE_IMPROC_JAR", "another")
    env = site.api.environment()
    assert env["ok"] is False and env["bioformats_jar_is_the_tested_file"] is False and env["java_and_bioformats_present"] is True
    assert len(env["problems"]) == 1 and "tested with (Bio-Formats 9.0.0)" in env["problems"][0] and env["bioformats_jar"] in env["problems"][0]
    monkeypatch.setenv("FAKE_IMPROC_JAR", "unread")           # not known: neither a "yes" nor a "no"
    env = site.api.environment()
    assert env["ok"] is False and "bioformats_jar_is_the_tested_file" not in env and "is not known" in env["problems"][0]


def test_a_missing_second_reader_is_named(site, monkeypatch, right_version):
    monkeypatch.setenv("FAKE_IMPROC_READERS", ".lif=os")
    assert "second_readers_missing" not in site.api.environment()
    monkeypatch.setenv("FAKE_IMPROC_READERS", ".lif=os,.lsm=no_such_reader,.czi=json")
    env = site.api.environment()
    missing = env["second_readers_missing"]
    assert set(missing) == {"meaning", ".lsm", ".czi"} and "No module named 'no_such_reader'" in missing[".lsm"][0]
    assert missing[".czi"] == ["json: pip install json"]         # there, and too old
    assert env["ok"] is True and env["problems"] == []           # ImProc converts, and says of each image what confirmed it


def test_an_image_says_whether_a_second_reader_gave_its_pixels(site, monkeypatch):
    why = "czifile is not installed or cannot be loaded"
    monkeypatch.setenv("FAKE_IMPROC_SECOND", json.dumps({
        "a_s1": {"status": "identical", "reason": ""}, "a_s2": {"status": "not compared", "reason": why}, "a_s4": {"status": "identical"}}))
    site.source("a", ["s1", "s2", "s3", "s4"])
    site.configure()
    run = site.api.convert(site.config, wait_seconds=WAIT)
    names = {e["out_base"]: e for e in site.api.read_records(site.config, "series_status")["series"]}
    found = {base: (e["second_decode"], e.get("second_decode_reason")) for base, e in names.items()}
    assert found == {"a_s1": ("identical", None), "a_s2": ("not compared", why), "a_s3": ("not recorded", None), "a_s4": ("identical", None)}
    assert run["exit_code"] == 0 and run["series"]["second_decode_of_verified_ok"] == {"identical": 2, "not compared": 1, "not recorded": 1}
    # an OME-TIFF that is not the one of the record: what confirmed the other one is not said of it
    with open(names["a_s4"]["ome_tiff"], "ab") as fh:
        fh.write(b"x")
    status = site.api.read_records(site.config, "series_status")
    entry = next(e for e in status["series"] if e["out_base"] == "a_s4")
    assert entry["verified"] is False and "second_decode" not in entry
    assert status["second_decode_of_verified_ok"]["identical"] == 1


def test_the_check_of_one_series_passes_the_warning_on(site, monkeypatch):
    site.source("a", ["s1"])
    site.configure()
    site.api.convert(site.config, wait_seconds=WAIT)
    entry = site.api.read_records(site.config, "series_status")["series"][0]
    args = (entry["source"], 0, entry["ome_tiff"], os.path.join(site.root, "check"))
    assert "warnings" not in site.api.verify_series(*args, wait_seconds=WAIT)
    monkeypatch.setenv("FAKE_IMPROC_JAR", "another")
    one = site.api.verify_series(*args, wait_seconds=WAIT)
    assert one["exit_code"] == 0 and one["warnings"]["lines_total"] == 1 and "Bio-Formats 8.0.0" in one["warnings"]["lines"][0]
    assert "1 line(s) of ImProc limit this result" in one["exit_code_meaning"]
    monkeypatch.delenv("FAKE_IMPROC_JAR")
    # no second reader saw the pixels: the first line says it, and it is a result, also when only the manifest is missing
    monkeypatch.setenv("FAKE_IMPROC_ALONE", "0")
    one = site.api.verify_series(*args, wait_seconds=WAIT)
    assert one["exit_code"] == 0 and "against the reading of Bio-Formats alone" in one["exit_code_meaning"]
    monkeypatch.setenv("FAKE_IMPROC_ALONE", "1")
    one = site.api.verify_series(*args, wait_seconds=WAIT)
    assert one["exit_code"] == 1 and "manifest of the check could not be written" in one["exit_code_meaning"].replace("\n", " ")


@pytest.mark.skipif(os.name == "nt", reason="a link needs a right that a test on Windows need not have")
def test_a_link_that_the_check_of_source_files_does_not_follow(site, monkeypatch):
    """An ImProc after 1.4.2 ends with exit code 1 for it, beside files that are all complete: the answer gives this reason."""
    site.source("a", ["s1"])
    os.makedirs(os.path.join(site.root, "elsewhere"))
    os.symlink(os.path.join(site.root, "elsewhere"), os.path.join(site.data, "link"))
    before = site.api.check_sources([site.data], wait_seconds=WAIT)
    assert before["exit_code"] == 0 and "console_notes" not in before
    monkeypatch.setenv("FAKE_IMPROC_LINKS", "1")
    for counts in (False, True):
        after = site.api.check_sources([site.data], counts=counts, wait_seconds=WAIT)
        assert after["exit_code"] == 1 and len(after["console_notes"]) == 1
        assert "LINKS NOT FOLLOWED: 1 link(s)" in after["exit_code_meaning"]


@pytest.mark.parametrize("line, link", [
    ("NOT CHECKED /r/a: a link to /s, which is not followed: name that folder too", True),
    ("NOT CHECKED: a link that is not followed or leads to nothing", True),
    ("NOT CHECKED /r/a.czi: the file cannot be read", False), ("NOT CHECKED: no vendor file found", False)])
def test_which_lines_are_about_links(line, link):
    assert bool(LINK_LINE.match(line)) is link


def test_only_the_notes_of_the_check_of_a_run_are_given_as_notes(site, monkeypatch):
    site.source("a", ["s1"])
    site.configure()
    site.api.convert(site.config, wait_seconds=WAIT)
    monkeypatch.setenv("FAKE_IMPROC_QA_LINE", "qa_full_run: 1 note of another kind")
    assert "console_notes" not in site.api.qa(site.config, wait_seconds=WAIT)
    monkeypatch.setenv("FAKE_IMPROC_QA_LINE", "qa_full_run: note: 1 source file(s) are not where they were converted from")
    assert len(site.api.qa(site.config, wait_seconds=WAIT)["console_notes"]) == 1


def test_the_last_line_of_improc_is_the_reason_of_exit_code_2(site, monkeypatch):
    """ImProc can print other lines of its own before the one with which it stops."""
    site.source("a", ["s1"])
    site.configure()
    tail = site.api.jobs.console_tail
    monkeypatch.setattr(site.api.jobs, "console_tail", lambda *args: ["lmproc: a line before", *tail(*args)])
    said = site.api.convert(site.config, match="(", wait_seconds=WAIT)["exit_code_meaning"]
    assert "ImProc says: lmproc: --match '('" in said and "a line before" not in said


def test_images_of_another_source_file_that_were_replaced(tmp_path):
    from improc_mcp.roots import Roots
    roots, meta = Roots([str(tmp_path)]), tmp_path / "out" / "meta"
    (meta / "_superseded").mkdir(parents=True)
    one, two = tmp_path / "one.czi", tmp_path / "two.czi"
    one.write_bytes(b"one")
    two.write_bytes(b"another")
    entry = {"record": str(meta / "a.conversion.json"), "source": str(two), "out_base": "a"}
    begin = 1767225600                                           # 2026-01-01T00:00:00Z
    aside = meta / "_superseded" / "20260101T000005Z_2__a.conversion.json"
    aside.write_text(json.dumps({"source": str(one)}), encoding="utf8")
    assert records.replaced_other_sources([entry], begin, begin + 60, roots) == [
        {"out_base": "a", "source": str(two), "replaced_image_of": str(one)}]
    assert records.replaced_other_sources([entry], begin + 30, begin + 60, roots) == []           # moved by an earlier run
    assert records.replaced_other_sources([entry], begin - 60, begin, roots) == []                # by a later one
    two.write_bytes(b"one")                                                                        # a copy: the same image
    assert records.replaced_other_sources([entry], begin, begin + 60, roots) == []
    aside.write_text("no json", encoding="utf8")
    assert records.replaced_other_sources([entry], begin, begin + 60, roots) == []


def test_exit_code_2_comes_with_the_reason_of_improc(site):
    """For example, after ImProc 1.4.2, that another run works in the same work_dir."""
    site.source("a", ["s1"])
    site.configure()
    run = site.api.convert(site.config, match="(", wait_seconds=WAIT)
    assert run["exit_code"] == 2 and "ImProc says: lmproc: --match '(' is not a valid regular expression" in run["exit_code_meaning"]


def test_a_step_that_did_not_end_well_is_no_changed_file(site, monkeypatch):
    """An ImProc after 1.4.2 ends its check of an output folder with exit code 1 for either; the answer says which it was."""
    site.source("a", ["s1"])
    site.configure()
    site.api.convert(site.config, wait_seconds=WAIT)
    entry = site.api.read_records(site.config, "series_status")["series"][0]
    assert "steps_not_ok" not in site.api.verify_output(site.out, wait_seconds=WAIT)
    monkeypatch.setenv("FAKE_IMPROC_STEP", "NOT VERIFIED")
    only = site.api.verify_output(site.out, wait_seconds=WAIT)
    assert only["exit_code"] == 1 and only["steps_not_ok"]["steps_total"] == 1 and "mrc" in only["steps_not_ok"]["steps"][0]
    assert only["exit_code_meaning"].startswith("every data file listed") and "differs or is missing" not in only["exit_code_meaning"]
    os.remove(entry["ome_tiff"])
    both = site.api.verify_output(site.out, wait_seconds=WAIT)
    assert both["exit_code"] == 1 and "differs or is missing" in both["exit_code_meaning"]
    assert "STEPS THAT DID NOT END WELL: 1" in both["exit_code_meaning"]


def test_copies_with_other_channel_names_are_named(tmp_path):
    """As ImProc 1.5 says it, in both tables; one line can hold the size and the channels."""
    said = "same pixels, but other channels than /r/a.czi series 0, which is converted: channel 0 is GFP here, mCherry there"
    size = "same pixels, but another pixel size than /r/a.czi series 0, which is converted: X 0.2 um here, 0.1 um there"
    (tmp_path / "catalog_series.csv").write_text(f'path,series,duplicate_check\n/r/a.czi,0,\n/r/b.czi,0,"{said}"\n/r/c.czi,0,"{size}; {said}"\n', encoding="utf8")
    (tmp_path / "catalog_files.csv").write_text(f'path,reason\n/r/a.czi,Zeiss\n/r/d.oif,"same PIXEL files as /r/a.oif; {said}"\n', encoding="utf8")
    found = records.other_channels(str(tmp_path))
    assert [e["source"] for e in found["series"]] == ["/r/b.czi", "/r/c.czi", "/r/d.oif"] and found["series_total"] == 3
    assert [e["source"] for e in records.other_pixel_sizes(str(tmp_path))["series"]] == ["/r/c.czi"]
    (tmp_path / "catalog_series.csv").write_text("path,series\n/r/a.czi,0\n", encoding="utf8")
    (tmp_path / "catalog_files.csv").write_text("path,reason\n/r/a.czi,Zeiss\n", encoding="utf8")
    assert records.other_channels(str(tmp_path)) == {}


def test_a_copy_of_which_neither_the_size_nor_the_channels_are_known(tmp_path):
    """The words of the newest ImProc 1.5: "size and channels is not known"."""
    (tmp_path / "catalog_series.csv").write_text("path,series,catalog_version\n/r/a.oif,0,1.5.0.dev0\n", encoding="utf8")
    (tmp_path / "catalog_files.csv").write_text(
        "path,canonical_copy,duplicate_relation,reason\n/r/b.oif,/r/a.oif,same-pixels-different-header,"
        "same PIXEL files; whether it states the same pixel size and channels is not known: it cannot be opened\n", encoding="utf8")
    assert records.sizes_not_compared(str(tmp_path))["source_files_total"] == 1
