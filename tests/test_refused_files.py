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

from improc_mcp import _runjob, api, jobs, records
from improc_mcp.jobs import JobError, JobStore

WAIT = 50


def refuse(monkeypatch, *names, always=False):
    """open() in the modules of the server refuses the files with these names (or paths): every odd attempt, so that each
    place that opens one is refused once, or always. The list of all attempts."""
    tries = []

    def refusing(path, *args, **kwargs):
        if path in names or os.path.basename(path) in names:
            tries.append(path)
            if always or len(tries) % 2:
                raise PermissionError(errno.EACCES, "Permission denied", path)
        return open(path, *args, **kwargs)
    for module in (_runjob, api, jobs, records):
        monkeypatch.setattr(module, "open", refusing, raising=False)
    return tries


def converted(site, check=None):
    site.source("a", ["s1", "s2"], check=check)
    site.configure()
    run = site.api.convert(site.config, wait_seconds=WAIT)
    assert run["state"] == "finished"
    return run


@pytest.mark.parametrize("check", [None, "incomplete"])
@pytest.mark.parametrize("name", ["job.json", "exit.json", "console.txt", "run.log", "catalog_series.csv", "catalog_files.csv",
                                  "source_checks.csv", "a_s1.conversion.json"])
def test_a_file_that_is_refused_for_an_instant_changes_no_answer(site, monkeypatch, name, check):
    run = converted(site, check)
    before = site.api.job_status(run["job_id"])
    assert before["exit_code"] == (1 if check else 0) and before["plain_success"] is (not check)
    assert before["series"]["verified_ok"] == (0 if check else 2) and before["run_log_tail"]
    records._READ.clear()                                    # so that the conversion records are opened again
    tries = refuse(monkeypatch, name)
    assert site.api.job_status(run["job_id"]) == before and len(tries) > 1


def test_records_and_configuration_that_are_refused_for_an_instant(site, monkeypatch):
    names = ("pipeline.yaml", "run.log", "run_config.used.yaml", "catalog_series.csv", "a_s1.conversion.json")
    ask = (("run_log", None), ("run_log", "exit code"), ("run_config", None), ("catalog_series", None), ("overview", None),
           ("series_record", "a_s1"))
    with monkeypatch.context() as patch:
        tries = refuse(patch, "pipeline.yaml")               # also when it is written
        converted(site)
        assert len(tries) > 1
    before = [site.api.read_records(site.config, what, name) for what, name in ask]
    for name in names:
        with monkeypatch.context() as patch:
            tries = refuse(patch, name)
            records._READ.clear()
            assert [site.api.read_records(site.config, what, name) for what, name in ask] == before and len(tries) > 1, name


def test_a_job_whose_end_cannot_be_read_is_no_success_and_not_running(site, monkeypatch):
    first, second = converted(site), site.api.catalog(site.config, wait_seconds=WAIT)
    monkeypatch.setattr(_runjob, "REFUSED_FOR", 0.2)
    with monkeypatch.context() as patch:
        refuse(patch, os.path.join(site.state, first["job_id"], "exit.json"), always=True)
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
    monkeypatch.setattr(_runjob, "REFUSED_FOR", 0.2)
    with monkeypatch.context() as patch:
        records._READ.clear()
        refuse(patch, "a_s1.conversion.json", always=True)
        asked = site.api.job_status(run["job_id"])
        assert site.api.read_records(site.config, "series_record", name="a_s1")["record_content"] is None
    assert asked["series"]["by_status"] == {"ok": 1, "RECORD_UNREADABLE": 1} and asked["series"]["verified_ok"] == 1
    assert asked["ok"] and asked["plain_success"] is None                      # it can hold any status
    entry = asked["series"]["failed_records"][0]
    assert entry["verified"] is False and "Permission denied" in entry["record_error"] and "Ask again" in entry["meaning"]

    # an image that was left out is known, whatever the record holds
    site.source("b", ["s1", ("undated", "NODATE")])
    run = site.api.convert(site.config, wait_seconds=WAIT)
    assert run["ok"] and run["plain_success"] is False
    records._READ.clear()
    refuse(monkeypatch, "a_s1.conversion.json", always=True)
    asked = site.api.job_status(run["job_id"])
    assert asked["series"]["by_status"]["RECORD_UNREADABLE"] == 1 and asked["plain_success"] is False


@pytest.mark.parametrize("name, note", [("console.txt", "console_note"), ("run.log", "run_log_note")])
def test_lines_that_stay_refused_do_not_take_the_answer_away(site, monkeypatch, name, note):
    run = converted(site, "incomplete")
    before = site.api.job_status(run["job_id"])
    monkeypatch.setattr(_runjob, "REFUSED_FOR", 0.2)
    refuse(monkeypatch, name, always=True)
    asked = site.api.job_status(run["job_id"])
    assert note not in before and "Permission denied" in asked.pop(note)
    lines = "console_tail" if name == "console.txt" else "run_log_tail"
    assert before.pop(lines) and asked.pop(lines) == []
    if name == "console.txt":          # a record of the second in which the job started does not say whose it is
        known, said = before.pop("exit_code_meaning"), asked.pop("exit_code_meaning")
        assert "ImProc says: exit code 1: " in known and "ImProc says" not in said
        assert known.split(". ImProc says: ")[0] == said.split(". SOURCE INCOMPLETE: ")[0]
        assert before.pop("improc_version") == "1.4.1" and "improc_version" not in asked
        assert "(Version 1.4.1)" in before.pop("citation")["reference"] and "citation" not in asked        # it names the version
    assert asked == before
    os.remove(os.path.join(site.work, "run.log"))
    asked = site.api.job_status(run["job_id"])
    assert ("console_tail has the lines" in asked["run_log_note"]) is (name != "console.txt") is bool(asked["console_tail"])


def test_checks_whose_lines_or_manifests_stay_refused(site, monkeypatch):
    converted(site)
    with open(os.path.join(site.out, "a", "ome", "loose.ome.tif"), "w") as fh:
        fh.write("no manifest lists this")
    good = site.api.verify_output(site.out, wait_seconds=WAIT)
    assert good["ok"] and good["ome_tiffs_not_checked"]["files_total"] == 1
    with open(os.path.join(site.out, "a", "ome", "a_s2.ome.tif"), "ab") as fh:
        fh.write(b"changed")
    bad = site.api.verify_output(site.out, wait_seconds=WAIT)
    assert bad["exit_code"] == 1 and "at least one listed file differs" in bad["exit_code_meaning"]
    monkeypatch.setattr(_runjob, "REFUSED_FOR", 0.2)
    with monkeypatch.context() as patch:
        refuse(patch, "improc_manifest.json", always=True)
        asked = site.api.job_status(good["job_id"])
        assert asked["ok"] and "Permission denied" in asked["ome_tiffs_not_checked"]["unknown"]
        assert "It is not known whether this folder holds OME-TIFFs" in asked["exit_code_meaning"]
    refuse(monkeypatch, "console.txt", always=True)               # without its lines exit code 1 can be a crash
    asked = site.api.job_status(bad["job_id"])
    assert asked["exit_code"] == 1 and asked["ok"] is False and "Permission denied" in asked["console_note"]
    assert "could not be read" in asked["exit_code_meaning"] and "differs" not in asked["exit_code_meaning"]


def test_the_time_for_refused_files_is_shared_where_there_are_many(site, monkeypatch):
    converted(site)
    lost = "20000101-000000-abcdef"
    os.makedirs(os.path.join(site.state, lost))
    lock_file = os.path.join(site.work, _runjob.LOCK_NAME)
    with open(os.path.join(site.state, lost, "job.json"), "w", encoding="utf8") as fh:
        json.dump({"job_id": lost, "kind": "convert", "command": ["x"], "work_dir": site.work, "lock_file": lock_file}, fh)
    with open(os.path.join(site.state, lost, "heartbeat"), "w", encoding="utf8") as fh:
        fh.write("2000-01-01T00:00:00+00:00")
    with open(lock_file, "w", encoding="utf8") as fh:
        fh.write(f"job {lost}, process 1\n")
    waits, real = [], _runjob.open_to_read

    def noted(path, *args, wait=None, **kwargs):
        waits.append((os.path.basename(path), wait))
        return real(path, *args, wait=wait, **kwargs)
    for module in (_runjob, jobs, records):
        monkeypatch.setattr(module, "open_to_read", noted)
    records._READ.clear()
    assert [j["state"] for j in site.api.list_jobs()["jobs"]] == ["finished", "lost"]
    site.api.read_records(site.config, "series_status")
    many = ("job.json", "exit.json", "heartbeat", "a_s1.conversion.json", "a_s2.conversion.json", _runjob.LOCK_NAME)
    assert {name for name, _ in waits} >= set(many) and all(wait == 0 for name, wait in waits if name in many)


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

    # the time begins after the first round, which can take longer by itself
    first = []

    def slow(key):
        first.append(key)
        if len(first) == 1:
            time.sleep(0.7)
            raise PermissionError(errno.EACCES, "Permission denied")
        return "read"
    assert _runjob.in_rounds(slow, ["a"], (OSError,)) == {"a": "read"}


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


def test_the_lock_file_of_a_lost_job_that_stays_refused_takes_no_answer_away(site, monkeypatch):
    run, lost, real = converted(site), "20260101-000000-abcdef", os.open
    lock = os.path.join(site.work, _runjob.LOCK_NAME)
    os.makedirs(os.path.join(site.state, lost))
    with open(os.path.join(site.state, lost, "job.json"), "w", encoding="utf8") as fh:
        json.dump({"job_id": lost, "kind": "convert", "started_utc": "2026-01-01T00:00:00+00:00", "lock_file": lock,
                   "work_dir": site.work}, fh)
    with open(os.path.join(site.state, lost, "heartbeat"), "w", encoding="utf8") as fh:
        fh.write("2026-01-01T00:00:00+00:00")
    with open(lock, "w", encoding="utf8") as fh:             # left behind by a power cut
        fh.write(f"job {lost}, convert")

    def refused(name, *args, **kwargs):                      # to write: another program lets the others only read it
        if name == lock:
            raise PermissionError(errno.EACCES, "Permission denied", name)
        return real(name, *args, **kwargs)
    ask = (site.api.list_jobs, lambda: site.api.read_records(site.config), lambda: site.api.job_status(run["job_id"]),
           lambda: site.api.job_status(lost))
    before = [question() for question in ask]
    assert before[-1]["state"] == "lost" and before[2]["exit_code"] == 0
    monkeypatch.setattr(_runjob, "REFUSED_FOR", 0.2)
    monkeypatch.setattr(_runjob.os, "open", refused)
    assert [question() for question in ask] == before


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
        refuse(patch, "job.json", always=True)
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
    path, moved = str(tmp_path / "Größe_測試.conversion.json"), str(tmp_path / "aside.json")
    with open(path, "w", encoding="utf8") as fh:
        fh.write("{}")

    def hold(access, share):
        return _runjob._create_file()(path, access, share, None, 3, 0x80, None)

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
    handle = hold(0x80000000, 0)
    with pytest.raises(PermissionError, match="Größe_測試"):                     # the error names the file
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
    with pytest.raises(FileNotFoundError, match="Größe_測試"):
        _runjob.open_to_read(path)
