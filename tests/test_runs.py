import json
import os
import subprocess
import sys
import time

import pytest
import yaml

from improc_mcp import jobs as jobs_module
from improc_mcp.api import Refused
from improc_mcp.jobs import JobError

WAIT = 50


def test_environment(site, monkeypatch):
    monkeypatch.setenv("FAKE_IMPROC_VERSION", "1.4.1")
    env = site.api.environment()
    assert env["ok"] and env["java_and_bioformats_present"] and env["improc_version"] == "1.4.1"
    monkeypatch.setenv("FAKE_IMPROC_NO_JAVA", "1")
    env = site.api.environment()
    assert not env["ok"] and not env["java_and_bioformats_present"]
    assert len(env["problems"]) == 2 and "exit code 2" in env["consequence"]


def test_environment_without_improc(site, monkeypatch):
    monkeypatch.delenv("PYTHONPATH")
    if subprocess.run([sys.executable, "-c", "import lmproc"], capture_output=True).returncode == 0:
        pytest.skip("ImProc is installed in this environment")
    env = site.api.environment()
    assert not env["ok"] and env["improc_version"] is None and not env["java_and_bioformats_present"]


def test_new_config(site):
    out = site.api.new_config(site.config, [site.data], site.out, "Etc/UTC")
    with open(site.config, encoding="utf8") as fh:
        cfg = yaml.safe_load(fh)
    assert cfg["sources"] == [site.data] and cfg["output_root"] == site.out
    assert cfg["work_dir"] == site.work == out["work_dir"] and cfg["config_dir"] == site.root
    assert cfg["timezone"] == "Etc/UTC" and cfg["convert"] == {"compression": "zlib"}
    before = open(site.config, encoding="utf8").read()
    with pytest.raises(Refused, match="never overwritten"):
        site.api.new_config(site.config, [site.data], site.out, "Etc/UTC")
    assert open(site.config, encoding="utf8").read() == before


def test_catalog_then_convert_all_verified(site):
    site.source("a", ["s1", "s2", ("dup", "DUPLICATE")])
    site.configure()
    cat = site.api.catalog(site.config, WAIT)
    assert cat["state"] == "finished" and cat["exit_code"] == 0 and cat["ok"]
    assert cat["series"]["to_convert"] == 2 and cat["series"]["verified_ok"] == 0
    assert cat["series"]["by_status"] == {"NO_RECORD": 2}
    assert not os.path.isdir(os.path.join(site.out, "a"))

    run = site.api.convert(site.config, steps="catalog,convert,report", jobs=2, wait_seconds=WAIT)
    assert run["command"][-2:] == ["--jobs", "2"] and run["command"][1:3] == ["-m", "lmproc"]
    assert run["ok"] and run["exit_code"] == 0
    assert run["series"]["verified_ok"] == 2 and run["series"]["not_verified"] == 0
    assert any("jobs 2" in line for line in run["run_log_tail"])
    assert not any("catalog: " in line for line in run["run_log_tail"][:1])   # only this run's lines
    assert site.api.job_status(run["job_id"])["exit_code"] == 0
    assert site.api.list_jobs()["jobs"][0]["job_id"] in (run["job_id"], cat["job_id"])

    rec = site.api.read_records(site.config, "series_record", name="a_s1")
    assert rec["verified"] and rec["record_content"]["status"] == "ok"
    assert isinstance(rec["record_content"]["plane_sha256"], str)
    full = site.api.read_records(site.config, "series_record", name="a_s1", full=True)
    assert len(full["record_content"]["plane_sha256"]) == 2
    over = site.api.read_records(site.config)
    # earlier_images.csv is only there when an image of an earlier run has another folder or name now
    assert [name for name, there in over["files_present"].items() if not there] == ["earlier_images.csv"]
    assert over["series"]["verified_ok"] == 2
    table = site.api.read_records(site.config, "catalog_series", limit=2, offset=1)
    assert table["rows_total"] == 3 and len(table["rows"]) == 2 and table["rows"][1]["action"].startswith("skip")
    assert site.api.read_records(site.config, "summary")["summary"]["series_in_catalogue"] == 3
    assert site.api.read_records(site.config, "conversion_log")["rows_total"] == 3
    assert site.api.read_records(site.config, "run_log", limit=1)["last_lines"][0].endswith("exit code 0")
    assert "work_dir" in site.api.read_records(site.config, "run_config")["text"]
    names = [f["name"] for f in site.api.read_records(site.config, "reports")["files"]]
    assert names == ["conversion_log.csv", "summary.json"]
    assert site.api.read_records(site.config, "report_table", name="conversion_log.csv")["rows_total"] == 3
    with pytest.raises(Refused):
        site.api.read_records(site.config, "report_table", name="../catalog_series.csv")

    assert site.api.qa(site.config, wait_seconds=WAIT)["exit_code"] == 0


def test_failed_series_gives_exit_code_1_and_is_not_verified(site):
    site.source("a", ["good", ("bad", "FAILED_VERIFICATION"), ("heap", "FAILED_JAVA_HEAP")])
    site.configure()
    run = site.api.convert(site.config, wait_seconds=WAIT)
    assert run["state"] == "finished" and run["exit_code"] == 1 and run["ok"] is False
    assert "failed" in run["exit_code_meaning"]
    assert run["series"]["verified_ok"] == 1 and run["series"]["not_verified"] == 2
    assert run["series"]["by_status"] == {"ok": 1, "FAILED_VERIFICATION": 1, "FAILED_JAVA_HEAP": 1}
    assert {e["out_base"] for e in run["series"]["failed_records"]} == {"a_bad", "a_heap"}
    assert all(not e["verified"] and e["reason"] for e in run["series"]["failed_records"])
    listed = site.api.read_records(site.config, "series_status", name="FAILED_JAVA_HEAP")
    assert [e["out_base"] for e in listed["series"]] == ["a_heap"]
    qa = site.api.qa(site.config, wait_seconds=WAIT)
    assert qa["exit_code"] == 1 and not qa["ok"]


def test_file_without_record_is_not_a_converted_series(site):
    """Exit code 0 and an OME-TIFF on disk, and no conversion record: the series is not reported as verified."""
    site.source("a", ["good", ("orphan", "ORPHAN")])
    site.configure()
    run = site.api.convert(site.config, wait_seconds=WAIT)
    assert run["exit_code"] == 0
    assert os.path.isfile(os.path.join(site.out, "a", "ome", "a_orphan.ome.tif"))
    assert run["series"]["verified_ok"] == 1 and run["series"]["by_status"]["NO_RECORD"] == 1
    entry = site.api.read_records(site.config, "series_record", name="a_orphan")
    assert entry["status"] == "NO_RECORD" and entry["verified"] is False and entry["record_content"] is None


def test_unreadable_record_is_not_verified(site):
    site.source("a", ["s1"])
    site.configure()
    site.api.convert(site.config, wait_seconds=WAIT)
    with open(os.path.join(site.out, "a", "meta", "a_s1.conversion.json"), "w", encoding="utf8") as fh:
        fh.write('{"status": "ok"')
    entry = site.api.read_records(site.config, "series_status")["series"][0]
    assert entry["status"] == "RECORD_UNREADABLE" and entry["verified"] is False


def test_no_java_gives_exit_code_2(site, monkeypatch):
    site.source("a", ["s1"])
    site.configure()
    monkeypatch.setenv("FAKE_IMPROC_NO_JAVA", "1")
    for run in (site.api.catalog(site.config, WAIT), site.api.convert(site.config, wait_seconds=WAIT)):
        assert run["state"] == "finished" and run["exit_code"] == 2 and run["ok"] is False
        assert "Java" in run["exit_code_meaning"] and any("Java" in ln or "jar" in ln for ln in run["console_tail"])
        assert "unknown" in run["series"]                       # no catalogue was written


def test_undocumented_exit_code_is_failed(site):
    site.source("a", [("s1", "CRASH")])
    site.configure()
    run = site.api.convert(site.config, wait_seconds=WAIT)
    assert run["exit_code"] == 7 and run["ok"] is False and "failed" in run["exit_code_meaning"]
    assert run["series"]["verified_ok"] == 0


def test_python_that_cannot_be_started(site):
    site.source("a", ["s1"])
    site.configure()
    site.api.python = os.path.join(site.root, "no-such-python")
    run = site.api.convert(site.config, wait_seconds=WAIT)
    assert run["state"] == "finished" and run["exit_code"] is None and run["ok"] is False
    assert "could not be started" in run["error"]


def test_long_run_does_not_block_and_can_be_cancelled_and_resumed(site):
    site.source("a", ["s1", "s2", "s3", "s4"])
    site.configure(fake_sleep=3)
    started = time.monotonic()
    run = site.api.convert(site.config, wait_seconds=0)
    assert time.monotonic() - started < 15
    assert run["state"] == "running" and run["ok"] is False and run["exit_code"] is None and "next" in run
    with pytest.raises(Refused, match="still running"):
        site.api.convert(site.config, wait_seconds=0)
    with pytest.raises(Refused, match="still running"):
        site.api.catalog(site.config, 0)
    assert site.api.job_result(run["job_id"], wait_seconds=1)["state"] == "running"

    end = site.api.cancel_job(run["job_id"])
    assert end["state"] == "cancelled" and end["ok"] is False and "failed" in end["exit_code_meaning"]
    assert end["series"]["verified_ok"] < 4
    done_before = end["series"]["verified_ok"]

    with open(site.config, encoding="utf8") as fh:
        text = fh.read().replace("fake_sleep: 3", "fake_sleep: 0")
    with open(site.config, "w", encoding="utf8") as fh:
        fh.write(text)
    again = site.api.convert(site.config, wait_seconds=WAIT)
    assert again["ok"] and again["series"]["verified_ok"] == 4
    assert sum("verified before" in line for line in again["run_log_tail"]) == done_before


def test_a_run_that_is_stopped_with_steps_after_convert(site):
    """What render and analyse had not finished is no failed conversion: the answer says what is to be run again."""
    site.source("a", ["s1", "s2"])
    site.configure(fake_sleep=3)
    run = site.api.convert(site.config, "catalog,convert,render", wait_seconds=0)
    end = site.api.cancel_job(run["job_id"])
    assert end["state"] == "cancelled" and "stop during render or analyse leaves the converted images" in end["exit_code_meaning"]


def test_lost_job_is_failed(site):
    folder = os.path.join(site.state, "20000101-000000-abcdef")
    os.makedirs(folder)
    with open(os.path.join(folder, "job.json"), "w", encoding="utf8") as fh:
        json.dump({"job_id": "20000101-000000-abcdef", "kind": "convert", "command": ["x"],
                   "started_utc": "2000-01-01T00:00:00+00:00"}, fh)
    # a start may be slow: without a first heartbeat the job is not given up after the heartbeat time
    slow = time.time() - jobs_module.HEARTBEAT_MAX_AGE - 60
    os.utime(os.path.join(folder, "job.json"), (slow, slow))
    job = site.api.job_status("20000101-000000-abcdef")
    assert job["state"] == "running" and "has not reported yet" in job["note"]
    assert "console_note" not in job and job["console_tail"] == []               # it has written nothing: no file is refused

    old = time.time() - jobs_module.START_MAX_AGE - 60
    os.utime(os.path.join(folder, "job.json"), (old, old))
    job = site.api.job_result("20000101-000000-abcdef", wait_seconds=0)
    assert job["state"] == "lost" and job["ok"] is False and job["exit_code"] is None
    assert "treat the run as failed" in job["exit_code_meaning"]
    assert "has not reported at all within 300 s" in job["exit_code_meaning"] and "30 s" not in job["exit_code_meaning"]
    assert "console.txt could not be read" in job["console_note"]

    # with a heartbeat, the heartbeat time counts, however new job.json is
    os.utime(os.path.join(folder, "job.json"))
    with open(os.path.join(folder, "heartbeat"), "w", encoding="utf8") as fh:
        fh.write("x")
    os.utime(os.path.join(folder, "heartbeat"), (slow, slow))
    job = site.api.job_status("20000101-000000-abcdef")
    assert job["state"] == "lost" and "has not reported for more than 30 s" in job["exit_code_meaning"]


@pytest.mark.parametrize("refused", [(), ("breakaway",), ("breakaway", "wmi"), ("breakaway", "wmi", "child")])
def test_the_start_says_first_whether_the_job_needs_the_client(site, monkeypatch, refused):
    """The three ways of Windows, on every system: a way that did not work is no statement about the one that did."""
    def way(method):
        def start(runner, folder):
            if method in refused:
                raise OSError(f"{method} did not work")
        return start
    ways = ("breakaway", "wmi", "child")
    monkeypatch.setattr(jobs_module, "START_METHODS", ways)
    monkeypatch.setattr(jobs_module, "_START", {method: way(method) for method in ways})
    job = site.api.jobs.start("convert", ["x"], {})
    start = job["start"]
    assert start["method"] == ways[min(len(refused), 2)] and list(start)[:2] == ["method", "goes_on_without_the_client"]
    assert start.get("tried_before_and_not_used", []) == [f"{m}: {m} did not work" for m in refused[:2]]
    if len(refused) < 2:
        assert start["goes_on_without_the_client"] is True and "goes on when the client" in start["meaning"]
        assert "warning" not in start and job["state"] == "running"
    else:
        assert start["goes_on_without_the_client"] is False and "it ends" in start["warning"] and "meaning" not in start
        assert job["state"] == ("finished" if len(refused) == 3 else "running")

    # nothing is said to go on of a job that has ended; of a lost one, that it can have ended with the client
    asked = site.api.job_status(job["job_id"])
    if len(refused) == 3:
        assert list(asked["start"]) == ["method", "tried_before_and_not_used"]
        assert "could not be started: breakaway" in asked["exit_code_meaning"]
        return
    assert asked["start"] == start
    monkeypatch.setattr(jobs_module, "START_MAX_AGE", -1.0)
    lost = site.api.job_status(job["job_id"])
    assert lost["state"] == "lost" and set(lost["start"]) - {"tried_before_and_not_used"} == (
        {"method"} if len(refused) < 2 else {"method", "warning"})


@pytest.mark.parametrize("printed, error, said", [
    ("IMPROC_MCP_STARTED 0 4711\n", "", None),
    ("IMPROC_MCP_STARTED 8 \n", "", "return value 8"),
    ("IMPROC_MCP_STARTED  \n", "Invoke-CimMethod : Access denied", "Invoke-CimMethod : Access denied"),       # it goes on
    ("", "powershell.exe is blocked by group policy", "blocked by group policy")])
def test_what_windows_answers_to_the_start_through_wmi(monkeypatch, tmp_path, printed, error, said):
    """Everything but the return value 0 leads on to the next way, with the reason."""
    monkeypatch.setattr(jobs_module.subprocess, "CREATE_NO_WINDOW", 0, raising=False)
    monkeypatch.setattr(jobs_module.subprocess, "run", lambda *_, **__: subprocess.CompletedProcess([], 0, printed, error))
    if said is None:
        return jobs_module._start_wmi(["x"], str(tmp_path))
    with pytest.raises(OSError, match="did not start the process: .*" + said):
        jobs_module._start_wmi(["x"], str(tmp_path))


@pytest.mark.skipif(sys.platform != "win32", reason="the start through Windows Management Instrumentation")
def test_a_call_that_wmi_refuses(site, monkeypatch):
    """Really asked, with a class that Windows does not have: as with a call that a policy refuses, there is an error and
    no return value. The job is then started in the next way, and says what that means."""
    script = jobs_module._WMI_SCRIPT.replace("-ClassName Win32_Process ", "-ClassName Win32_NoSuchClass ")
    assert script != jobs_module._WMI_SCRIPT
    monkeypatch.setattr(jobs_module, "_WMI_SCRIPT", script)
    monkeypatch.setattr(jobs_module, "START_METHODS", ("wmi", "child"))
    site.source("a", ["s1"])
    site.configure()
    run = site.api.convert(site.config, wait_seconds=WAIT)
    assert run["state"] == "finished" and run["exit_code"] == 0 and run["start"]["method"] == "child"
    print(run["start"])
    assert run["start"]["tried_before_and_not_used"][0].startswith("wmi: Win32_Process.Create did not start the process: ")
    assert "return value" not in run["start"]["tried_before_and_not_used"][0]


def test_unknown_job(site):
    for bad in ("20000101-000000-abcdef", "../x", ""):
        with pytest.raises(JobError):
            site.api.job_status(bad)


def test_verify_output(site):
    site.source("a", ["s1", "s2"])
    site.configure()
    site.api.convert(site.config, wait_seconds=WAIT)
    good = site.api.verify_output(site.out, wait_seconds=WAIT)
    assert good["exit_code"] == 0 and good["ok"]
    with open(os.path.join(site.out, "a", "ome", "a_s2.ome.tif"), "ab") as fh:
        fh.write(b"x")
    bad = site.api.verify_output(site.out, wait_seconds=WAIT)
    assert bad["exit_code"] == 1 and bad["ok"] is False and any("CHANGED" in ln for ln in bad["console_tail"])
    none = site.api.verify_output(site.data, wait_seconds=WAIT)
    assert none["exit_code"] == 2 and none["ok"] is False and "nothing was checked" in none["exit_code_meaning"]


def test_verify_series(site, monkeypatch):
    site.source("a", ["s1", "s2"])
    site.configure()
    site.api.convert(site.config, wait_seconds=WAIT)
    source, tif = os.path.join(site.data, "a.fake"), os.path.join(site.out, "a", "ome", "a_s1.ome.tif")
    check = os.path.join(site.root, "check")
    assert site.api.verify_series(source, 0, tif, check, jvm_heap="1g", wait_seconds=WAIT)["exit_code"] == 0
    wrong = site.api.verify_series(source, 1, tif, check, wait_seconds=WAIT)
    assert wrong["exit_code"] == 1 and wrong["ok"] is False
    with pytest.raises(Refused):
        site.api.verify_series(source, -1, tif, check)
    with pytest.raises(Refused):
        site.api.verify_series(source, 0, tif, check, jvm_heap="1g; rm")
    monkeypatch.setenv("FAKE_IMPROC_NO_JAVA", "1")
    assert site.api.verify_series(source, 0, tif, check, wait_seconds=WAIT)["exit_code"] == 2


def test_arguments_are_checked(site):
    site.source("a", ["s1"])
    site.configure()
    for kwargs in ({"jobs": 0}, {"jobs": True}, {"limit": 0}, {"steps": "--force"}, {"steps": ""}):
        with pytest.raises(Refused):
            site.api.convert(site.config, **kwargs)
    assert site.api.list_jobs()["jobs_total"] == 0