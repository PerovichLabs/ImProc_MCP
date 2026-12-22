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


def test_exit_code_is_recorded_when_the_heartbeat_cannot_be_written(tmp_path):
    folder = job_folder(tmp_path, [sys.executable, "-c", "import time, sys; time.sleep(2.5); sys.exit(3)"])
    os.makedirs(os.path.join(folder, "heartbeat"))           # a folder: every write of the heartbeat fails
    assert _runjob.main([folder]) == 0
    end = exit_record(folder)
    assert end["exit_code"] == 3 and end["error"] is None and end["heartbeat_problems"]["count"] >= 2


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