"""
Files that Windows does not open for an instant: while another process gives them their name (os.replace) or has them for
itself, open() ends with PermissionError. Met on a workstation: the answer about a job that had just ended was now and
then an error instead of its result. The refusal is made here by the tests, so that it comes every time and on
every system; the last two tests use the real thing.
"""
import errno
import json
import os
import threading
import time

import pytest

from improc_mcp import _runjob, records
from improc_mcp.jobs import JobError, JobStore

WAIT = 50


def refuse(monkeypatch, name, times):
    """The first `times` attempts to open a file called `name` for reading are refused; the list of all attempts."""
    real, tries = _runjob._opener or os.open, []

    def opener(path, flags):
        if os.path.basename(path) == name:
            tries.append(path)
            if len(tries) <= times:
                raise PermissionError(errno.EACCES, "Permission denied", path)
        return real(path, flags)
    monkeypatch.setattr(_runjob, "_opener", opener)
    return tries


def converted(site, *series):
    site.source("a", list(series) or ["s1", "s2"])
    site.configure()
    run = site.api.convert(site.config, wait_seconds=WAIT)
    assert run["state"] == "finished"
    return run


@pytest.mark.parametrize("name", ["job.json", "exit.json", "console.txt", "run.log", "catalog_series.csv", "catalog_files.csv",
                                  "source_checks.csv", "a_s1.conversion.json"])
def test_a_file_that_is_refused_for_an_instant_changes_no_answer(site, monkeypatch, name):
    run = converted(site)
    before = site.api.job_status(run["job_id"])
    assert before["ok"] and before["plain_success"] is True and before["series"]["verified_ok"] == 2
    records._READ.clear()                                    # so that the conversion records are opened again
    tries = refuse(monkeypatch, name, 3)
    assert site.api.job_status(run["job_id"]) == before and len(tries) > 3


def test_a_job_whose_end_cannot_be_read_is_no_success_and_not_running(site, monkeypatch):
    first, second = converted(site), site.api.catalog(site.config, wait_seconds=WAIT)
    monkeypatch.setattr(_runjob, "REFUSED_FOR", 0.2)
    with monkeypatch.context() as patch:
        real = _runjob._opener or os.open

        def opener(path, flags):
            if path == os.path.join(site.state, first["job_id"], "exit.json"):
                raise PermissionError(errno.EACCES, "Permission denied", path)
            return real(path, flags)
        patch.setattr(_runjob, "_opener", opener)
        for ask in (site.api.job_status, site.api.job_result, site.api.cancel_job):
            with pytest.raises(JobError, match="cannot be opened at this moment.*nothing can be said about this job"):
                ask(first["job_id"])
        listed = site.api.list_jobs()
        assert listed["damaged_job_records"] == [first["job_id"]]
        assert [j["job_id"] for j in listed["jobs"]] == [second["job_id"]]
        assert not os.path.exists(os.path.join(site.state, first["job_id"], "cancel"))
    assert site.api.job_status(first["job_id"])["exit_code"] == 0


def test_a_record_that_stays_refused_is_not_verified_and_no_plain_success(site, monkeypatch):
    run = converted(site)
    records._READ.clear()
    monkeypatch.setattr(_runjob, "REFUSED_FOR", 0.2)
    refuse(monkeypatch, "a_s1.conversion.json", 10 ** 9)
    asked = site.api.job_status(run["job_id"])
    assert asked["series"]["by_status"] == {"ok": 1, "RECORD_UNREADABLE": 1} and asked["series"]["verified_ok"] == 1
    assert asked["ok"] and asked["plain_success"] is None                      # it can hold any status
    entry = asked["series"]["failed_records"][0]
    assert entry["verified"] is False and "Permission denied" in entry["record_error"] and "Ask again" in entry["meaning"]
    assert site.api.read_records(site.config, "series_record", name="a_s1")["record_content"] is None


def test_a_record_that_comes_between_two_looks_is_not_called_unreadable(site, monkeypatch):
    converted(site)
    path = os.path.join(site.out, "a", "meta", "a_s1.conversion.json")
    in_rounds = records.in_rounds

    def before_it_is_there(read, keys, errors):
        os.rename(path, path + ".later")
        try:
            return in_rounds(read, keys, errors)
        finally:
            os.rename(path + ".later", path)
    monkeypatch.setattr(records, "in_rounds", before_it_is_there)
    assert site.api.read_records(site.config, "series_status")["by_status"] == {"NO_RECORD": 1, "ok": 1}


def test_many_files_that_stay_refused_share_the_time(monkeypatch):
    monkeypatch.setattr(_runjob, "REFUSED_FOR", 0.5)
    tries = {}

    def read(key):
        tries[key] = tries.get(key, 0) + 1
        if key == "soon" and tries[key] > 3:
            return "read"
        if key == "gone":
            raise FileNotFoundError(key)
        raise records.RecordError(key) from PermissionError(errno.EACCES, "Permission denied")
    begun = time.monotonic()
    got = _runjob.in_rounds(read, [*range(40), "soon", "gone"], (records.RecordError, OSError))
    assert 0.5 <= time.monotonic() - begun < 5 and list(got) == [*range(40), "soon", "gone"]
    assert got["soon"] == "read" and tries["gone"] == 1 and isinstance(got["gone"], FileNotFoundError)
    assert all(isinstance(got[k], records.RecordError) and tries[k] > 3 for k in range(40))


def test_a_file_is_put_in_place_although_that_is_refused_at_first(tmp_path, monkeypatch):
    path, replace, tries = str(tmp_path / "exit.json"), os.replace, []

    def refused(src, dst):
        tries.append(dst)
        if len(tries) < 4:
            raise PermissionError(errno.EACCES, "Access is denied", src)
        replace(src, dst)
    monkeypatch.setattr(_runjob.os, "replace", refused)
    _runjob.write_json_atomic(path, {"exit_code": 0})
    with open(path, encoding="utf8") as fh:
        assert json.load(fh) == {"exit_code": 0} and len(tries) == 4


def test_the_lock_is_taken_although_its_file_is_refused_at_first(tmp_path, monkeypatch):
    path, real, tries = str(tmp_path / "lock"), os.open, []

    def refused(name, *args, **kwargs):
        if name == path:
            tries.append(name)
            if len(tries) < 4:
                raise PermissionError(errno.EACCES, "Permission denied", name)
        return real(name, *args, **kwargs)
    monkeypatch.setattr(_runjob.os, "open", refused)
    lock = _runjob.take_lock(path)
    assert lock is not None and len(tries) == 4
    _runjob.close_lock(lock)


def test_a_runner_that_cannot_open_its_job_says_so_at_once(site, monkeypatch):
    folder = os.path.join(site.state, "20260101-000000-abcdef")
    os.makedirs(folder)
    with open(os.path.join(folder, "job.json"), "w", encoding="utf8") as fh:
        json.dump({"job_id": "20260101-000000-abcdef", "kind": "convert", "command": ["never started"],
                   "started_utc": _runjob.utc_now()}, fh)
    waits = site.api.job_status("20260101-000000-abcdef")
    assert waits["state"] == "running" and "ended before its first report" in waits["note"]
    assert "has not reported" in waits["exit_code_meaning"]
    monkeypatch.setattr(_runjob, "REFUSED_FOR", 0.2)
    with monkeypatch.context() as patch:
        refuse(patch, "job.json", 10 ** 9)
        assert _runjob.main([folder]) == 2
    end = site.api.job_status("20260101-000000-abcdef")
    assert end["state"] == "finished" and end["exit_code"] is None and end["ok"] is False
    assert "nothing was run" in end["exit_code_meaning"] and "Permission denied" in end["exit_code_meaning"]


def test_jobs_that_end_while_they_are_asked_for(tmp_path):
    """The race itself: the state is asked for without a pause while the last file of the job is put in place."""
    store = JobStore(str(tmp_path / "state"))
    for n in range(300):
        folder = os.path.join(store.state_dir, f"20260101-000000-{n:06x}")
        os.makedirs(folder)
        for name, content in (("job.json", {"job_id": os.path.basename(folder), "kind": "convert"}), ("heartbeat", None)):
            with open(os.path.join(folder, name), "w", encoding="utf8") as fh:
                fh.write(json.dumps(content) if content else _runjob.utc_now())
        writer = threading.Thread(target=_runjob.write_exit, args=(folder, {"exit_code": 0}))
        writer.start()
        end = time.monotonic() + 30
        while store.get(os.path.basename(folder))["state"] != "finished":
            assert time.monotonic() < end
        writer.join()


@pytest.mark.skipif(os.name != "nt", reason="only Windows refuses to open a file that another process has open")
def test_what_windows_refuses_and_what_not(tmp_path):
    import _winapi
    path, moved = str(tmp_path / "a.conversion.json"), str(tmp_path / "aside.json")
    with open(path, "w", encoding="utf8") as fh:
        fh.write("{}")

    def hold(access, share):
        return _winapi.CreateFile(path, access, share, _winapi.NULL, _winapi.OPEN_EXISTING, 0, _winapi.NULL)

    # as os.replace holds the file that it renames: with the right to delete it, shared with everyone
    handle = hold(0x00010000, 7)
    try:
        with pytest.raises(PermissionError):
            open(path, encoding="utf8")
        with _runjob.open_to_read(path, encoding="utf8", wait=0) as fh:
            assert fh.read() == "{}"
    finally:
        _winapi.CloseHandle(handle)

    # as a program that has the file for itself: refused until it gives it back
    handle = hold(_winapi.GENERIC_READ, 0)
    with pytest.raises(PermissionError):
        _runjob.open_to_read(path, wait=0)
    timer = threading.Timer(0.5, _winapi.CloseHandle, (handle,))
    timer.start()
    with _runjob.open_to_read(path, encoding="utf8", wait=20) as fh:
        assert fh.read() == "{}"
    timer.join()

    # ImProc can move a file aside while this server reads it
    with open(path, encoding="utf8"):
        with pytest.raises(PermissionError):
            os.replace(path, moved)
    with _runjob.open_to_read(path, encoding="utf8") as fh:
        os.replace(path, moved)
        assert fh.read() == "{}" and not os.path.exists(path)
