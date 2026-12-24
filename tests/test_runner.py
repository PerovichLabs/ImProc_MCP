import json
import os
import sys

import pytest

from improc_mcp import _runjob
from improc_mcp.api import Refused
from improc_mcp.records import RecordError


def job_folder(tmp_path, command, **more):
    folder = str(tmp_path / "job")
    os.makedirs(folder)
    with open(os.path.join(folder, "job.json"), "w", encoding="utf8") as fh:
        json.dump({"job_id": "j", "command": command, **more}, fh)
    return folder


def exit_record(folder):
    with open(os.path.join(folder, "exit.json"), encoding="utf8") as fh:
        return json.load(fh)


def test_exit_code_is_recorded_when_the_heartbeat_cannot_be_written(tmp_path, monkeypatch):
    # The command ends when the file `release` appears, and the test makes it when the runner waits for the
    # third time: three writes of the heartbeat have failed by then, however slow the machine is.
    release = str(tmp_path / "release")
    code = ("import os, sys, time\n"
            "end = time.monotonic() + 120\n"
            f"while not os.path.exists({release!r}) and time.monotonic() < end:\n"
            "    time.sleep(0.05)\n"
            f"sys.exit(3 if os.path.exists({release!r}) else 9)\n")
    folder = job_folder(tmp_path, [sys.executable, "-c", code])
    os.makedirs(os.path.join(folder, "heartbeat"))           # a folder: every write of the heartbeat fails
    wait, waits = _runjob.subprocess.Popen.wait, []

    def counted(self, timeout=None):
        waits.append(timeout)
        if len(waits) == 3:
            open(release, "w").close()
        return wait(self, timeout)
    monkeypatch.setattr(_runjob.subprocess.Popen, "wait", counted)
    assert _runjob.main([folder]) == 0
    end = exit_record(folder)
    assert end["exit_code"] == 3 and end["error"] is None and end["heartbeat_problems"]["count"] >= 3


def test_exit_is_recorded_when_the_runner_is_interrupted(tmp_path, monkeypatch):
    folder = job_folder(tmp_path, [sys.executable, "-c", "import time; time.sleep(4)"])

    def interrupted():
        raise KeyboardInterrupt
    monkeypatch.setattr(_runjob.subprocess.Popen, "wait", lambda self, timeout=None: interrupted())
    with pytest.raises(KeyboardInterrupt):
        _runjob.main([folder])
    end = exit_record(folder)
    assert end["exit_code"] is None and "still running" in end["error"]


def test_runner_runs_nothing_on_a_locked_work_dir(tmp_path):
    lock_file = str(tmp_path / "work" / _runjob.LOCK_NAME)
    marker = str(tmp_path / "ran")
    folder = job_folder(tmp_path, [sys.executable, "-c", f"open({marker!r}, 'w').close()"], lock_file=lock_file)
    os.makedirs(os.path.dirname(lock_file))
    held = _runjob.take_lock(lock_file)
    try:
        assert held is not None and _runjob.main([folder]) == 2
    finally:
        os.close(held)
    end = exit_record(folder)
    assert end["exit_code"] is None and "nothing was run" in end["error"] and not os.path.exists(marker)


def test_second_run_on_a_work_dir_is_refused_by_the_lock(site):
    site.source("a", ["s1"])
    site.configure()
    os.makedirs(site.work)
    lock_file = os.path.join(site.work, _runjob.LOCK_NAME)
    held = _runjob.take_lock(lock_file)                      # a run this server has no running job for
    os.lseek(held, 0, os.SEEK_SET)
    os.write(held, b"job x, process 1\n")
    try:
        with pytest.raises(Refused, match="job x, process 1"):
            site.api.convert(site.config, wait_seconds=0)
    finally:
        os.close(held)
    # the file alone, left by a process that is gone, holds nothing back; the run removes it at its end
    run = site.api.convert(site.config, wait_seconds=50)
    assert run["state"] == "finished" and run["exit_code"] == 0 and not os.path.exists(lock_file)


def test_lock_is_held_while_a_job_runs(site):
    site.source("a", ["s1", "s2", "s3"])
    site.configure(fake_sleep=2)
    run = site.api.convert(site.config, wait_seconds=0)
    lock_file = os.path.join(site.work, _runjob.LOCK_NAME)
    for _ in range(100):
        if os.path.isfile(lock_file) and run["job_id"] in _runjob.lock_text(lock_file):
            break
        _runjob.time.sleep(0.2)
    assert _runjob.take_lock(lock_file) is None
    assert site.api.job_result(run["job_id"], wait_seconds=50)["exit_code"] == 0


def test_summary_and_conversion_log_name_the_report_step(site):
    site.source("a", ["s1"])
    site.configure()
    assert site.api.convert(site.config, wait_seconds=50)["exit_code"] == 0
    for what in ("summary", "conversion_log"):
        with pytest.raises(RecordError, match="written by the report step"):
            site.api.read_records(site.config, what)

def test_stopping_a_command_is_tried_again(tmp_path, monkeypatch):
    folder = job_folder(tmp_path, [sys.executable, "-c", "import time; time.sleep(60)"])
    open(os.path.join(folder, "cancel"), "w").close()
    stop, tries = _runjob.stop_tree, []

    def second_time(proc):
        tries.append(proc.pid)
        if len(tries) > 1:
            stop(proc)
    monkeypatch.setattr(_runjob, "stop_tree", second_time)
    assert _runjob.main([folder]) == 0
    assert len(tries) == 2 and exit_record(folder)["cancelled"] is True


def test_the_state_of_the_tables_at_the_end_is_recorded(tmp_path):
    work = str(tmp_path / "work")
    os.makedirs(work)
    before = _runjob.table_stamps(work)
    assert set(before) == set(_runjob.RUN_TABLES) and not any(before.values())
    table = os.path.join(work, "catalog_files.csv")
    folder = job_folder(tmp_path, [sys.executable, "-c", f"open({table!r}, 'w').write('path')"], work_dir=work)
    assert _runjob.main([folder]) == 0
    after = exit_record(folder)["tables_after"]
    assert after == _runjob.table_stamps(work) and after["catalog_files.csv"] and not after["catalog_series.csv"]
