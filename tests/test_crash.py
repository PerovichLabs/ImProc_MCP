"""A run or a check that the operating system ends, and the surroundings that a program needs so that it is not."""
import json
import os
import signal
import sys

import pytest

from improc_mcp import IMPROC_VERSIONS, api, jobs

WAIT = 50


# ------------------------------------------------------ the PATH of an environment that nobody activated
def conda_environment(tmp_path):
    folder = tmp_path / "env"
    (folder / "conda-meta").mkdir(parents=True)
    return str(folder), str(folder / "python.exe")


def test_the_path_of_a_conda_environment_on_windows(tmp_path, monkeypatch):
    folder, python = conda_environment(tmp_path)
    parts = [folder] + [os.path.join(folder, part) for part in jobs.CONDA_FOLDERS[1:]]
    others = [str(tmp_path / "LLVM" / "bin"), str(tmp_path / "Windows")]
    # an environment that is activated behind another program: its folders are not taken twice, and come first
    monkeypatch.setenv("PATH", os.pathsep.join([others[0], "", parts[3], others[1], parts[0]]))
    monkeypatch.setattr(jobs.os, "name", "nt")
    given = jobs.activated_path(python)
    monkeypatch.undo()
    assert list(given) == ["PATH"] and given["PATH"].split(os.pathsep) == parts + others


def test_the_order_is_that_of_conda():
    """conda, activate.py, _get_path_dirs: prefix, Library/mingw-w64/bin, Library/usr/bin, Library/bin, Scripts, bin."""
    assert jobs.CONDA_FOLDERS == ("", r"Library\mingw-w64\bin", r"Library\usr\bin", r"Library\bin", "Scripts", "bin")


def test_the_path_stays_as_it_is_elsewhere(tmp_path, monkeypatch):
    folder, python = conda_environment(tmp_path)
    plain = str(tmp_path / "venv" / "Scripts" / "python.exe")
    monkeypatch.setattr(jobs.os, "name", "nt")
    of_a_venv = jobs.activated_path(plain)
    monkeypatch.setattr(jobs.os, "name", "posix")
    on_linux = jobs.activated_path(python)
    monkeypatch.undo()
    assert of_a_venv == {} and on_linux == {}


def test_every_start_gets_the_path(site, monkeypatch):
    """Jobs and the short questions to ImProc's Python; and nobody is told the PATH of this computer."""
    site.source("a", ["s1"])
    site.configure()
    # ImProc's Python under another name than the Python of the server: the PATH must be made for ImProc's
    site.api.python = os.path.join(os.path.dirname(sys.executable), ".", os.path.basename(sys.executable))
    first = os.path.join(site.root, "first on the path")
    given = {"PATH": first + os.pathsep + os.environ["PATH"]}
    monkeypatch.setattr(jobs, "activated_path", lambda python: given if python == site.api.python else {})
    monkeypatch.setattr(api, "activated_path", jobs.activated_path)
    run = site.api.convert(site.config, wait_seconds=WAIT)
    assert run["ok"] and "first on the path" not in json.dumps(run) and "env" not in run
    with open(os.path.join(site.state, run["job_id"], "job.json"), encoding="utf8") as fh:
        assert json.load(fh)["env"]["PATH"] == given["PATH"]
    # what the runner gives to the command, and what a question gets
    code = "import os; print('PATH=' + os.environ['PATH'])"
    job = site.api._start("check_sources", [site.api.python, "-c", code], WAIT)
    assert ("PATH=" + given["PATH"])[:300] == job["console_tail"][0][:300]
    assert site.api._ask_python("-c", code, timeout=60).stdout.startswith("PATH=" + first)


def test_a_python_beside_that_of_the_server(tmp_path, monkeypatch):
    """Windows finds a bare name in the folder of the program that asks for it, before it looks at the PATH."""
    folder, name = str(tmp_path), "python-of-improc" + (".exe" if os.name == "nt" else "")
    with open(os.path.join(folder, name), "w") as fh:
        fh.write("#!/bin/sh\n")
    os.chmod(os.path.join(folder, name), 0o755)
    monkeypatch.setattr(api.sys, "executable", os.path.join(folder, "python"))
    on_windows = os.name == "nt"
    assert api.Api(None, str(tmp_path / "state"), name).python == (os.path.join(folder, name) if on_windows else name)
    monkeypatch.setenv("PATH", folder)
    assert api.Api(None, str(tmp_path / "state"), name).python == os.path.join(folder, name)


# ------------------------------------------------------------------ improc_environment
@pytest.fixture
def right_version(monkeypatch):
    monkeypatch.setenv("FAKE_IMPROC_VERSION", IMPROC_VERSIONS[0])           # any other is a problem of its own


def test_the_environment_can_calculate(site, right_version):
    env = site.api.environment()
    assert env["ok"] is True and env["matrix_calculation_works"] is True


@pytest.mark.parametrize("kind, said", [("crash", "CRASHED: "), ("missing", "No module named 'numpy'"), ("wrong", "wrong result"),
                                        ("openmp", "exit code 3 (OMP: Error #15: ")])
def test_an_environment_that_cannot_calculate(site, monkeypatch, right_version, kind, said):
    monkeypatch.setenv("FAKE_IMPROC_NUMPY", kind)
    env = site.api.environment()
    assert env["ok"] is False and env["matrix_calculation_works"] is False and env["java_and_bioformats_present"] is True
    assert len(env["problems"]) == 1 and said in env["problems"][0] and "The step analyse" in env["problems"][0]
    if kind == "crash":
        assert ("0xC06D007F" if os.name == "nt" else "SIGSEGV") in env["problems"][0]


def test_a_calculation_that_does_not_end(site, monkeypatch, right_version):
    ask = site.api._ask_python

    def slow(*args, timeout):
        if args[1] == api.CALCULATION:
            raise api.subprocess.TimeoutExpired(args, timeout)
        return ask(*args, timeout=timeout)
    monkeypatch.setattr(site.api, "_ask_python", slow)
    problem = site.api.environment()["problems"][0]
    assert "did not end within 120 s" in problem and "import numpy" not in problem


# ------------------------------------------------------------------ exit codes of a crash
@pytest.mark.parametrize("code, begins, holds", [
    (0xC06D007F, "CRASHED: ", "3228369023 = 0xC06D007F: a function was not found in a library when it was needed first"),
    (0xC0000005, "CRASHED: ", "0xC0000005: access violation"),
    (0xC0000420, "CRASHED: ", "0xC0000420)"),
    (0xC000013A, "STOPPED FROM OUTSIDE: ", "0xC000013A"),
    (0x40010004, "STOPPED FROM OUTSIDE: ", "end of the Windows session"),
])
def test_codes_of_windows(code, begins, holds):
    text = api.how_it_ended(code)
    assert text.startswith(begins) and holds in text


@pytest.mark.skipif(os.name == "nt", reason="Windows has no such signals")
@pytest.mark.parametrize("code, begins, holds", [
    (-signal.SIGSEGV, "CRASHED: ", "SIGSEGV (exit code -11)"),
    (-signal.SIGABRT, "CRASHED: ", "SIGABRT"),
    (-signal.SIGTERM, "STOPPED FROM OUTSIDE: ", "SIGTERM"),
    (143, "STOPPED FROM OUTSIDE: ", "SIGTERM (exit code 143)"),
    (-9, "KILLED: ", "memory ran out"),
    (-200, "CRASHED: ", "signal 200"),
])
def test_codes_of_signals(code, begins, holds):
    text = api.how_it_ended(int(code))
    assert text.startswith(begins) and holds in text


@pytest.mark.parametrize("code", [None, 0, 1, 2, 7, 130, 0xFFFFFFFF])
def test_codes_that_a_program_gives_itself(code):
    assert api.how_it_ended(code) is None


# ------------------------------------------------------------------ what is said of a run and of a check
def crashed_run(site, monkeypatch, **more):
    monkeypatch.setenv("FAKE_IMPROC_FAULT", "analyse")
    run = site.api.convert(site.config, steps="catalog,convert,analyse", wait_seconds=WAIT, **more)
    monkeypatch.delenv("FAKE_IMPROC_FAULT")
    assert run["state"] == "finished" and run["ok"] is False and run["plain_success"] is False
    assert run["exit_code"] == (0xC06D007F if os.name == "nt" else -11)
    assert run["exit_code_meaning"].startswith("CRASHED: ") and "failed" in run["exit_code_meaning"]
    assert "improc_environment" in run["exit_code_meaning"] and run["run_log_tail"][-1].endswith("ok")
    return run


def test_a_run_that_crashed(site, monkeypatch):
    site.source("a", ["s1"])
    site.configure()
    run = crashed_run(site, monkeypatch)
    text = run["exit_code_meaning"]
    assert "It ended before it had written its manifests: no manifest lists what it made" in text and "(exit code 2 " in text
    assert "start the same steps again" in text and "force" not in text
    assert run["series"]["verified_ok"] == 1                    # its conversion had ended before
    again = site.api.convert(site.config, steps="catalog,convert,analyse", wait_seconds=WAIT)
    assert again["exit_code"] == 0 and again["plain_success"] is True


def run_with(site, monkeypatch, fault, **more):
    monkeypatch.setenv("FAKE_IMPROC_FAULT", fault)
    run = site.api.convert(site.config, steps="catalog,convert,analyse", wait_seconds=WAIT, **more)
    monkeypatch.delenv("FAKE_IMPROC_FAULT")
    assert run["state"] == "finished" and run["ok"] is False and run["plain_success"] is False
    return run


def make_again(site):
    """An OME-TIFF with other bytes than its manifest says, as after a new conversion or after damage."""
    with open(os.path.join(site.out, "a", "ome", "a_s1.ome.tif"), "ab") as fh:
        fh.write(b"made again")
    check = site.api.verify_output(site.out, wait_seconds=WAIT)
    assert check["exit_code"] == 1
    return check["exit_code_meaning"]


@pytest.mark.parametrize("fault, begins", [("java", "CRASHED: Java"), ("java memory", "CRASHED: Java"),
                                           ("jpeg xr", "CRASHED: Java"),
                                           ("taskkill", "the process ended with exit code 1, and ImProc gave no reason")])
def test_exit_code_1_without_a_reason(site, monkeypatch, fault, begins):
    """On Windows Java ends the process with exit code 1 for an error in itself, and the Task Manager gives that code too.
    It is also ImProc's code for a failed item, but then ImProc says so."""
    site.source("a", ["s1"])
    site.configure()
    run = run_with(site, monkeypatch, fault)
    assert run["exit_code"] == 1 and run["exit_code_meaning"].startswith(begins)
    assert "It ended before it had written its manifests" in run["exit_code_meaning"]
    assert ("Known issue 257 of ImProc 1.4.1" in run["exit_code_meaning"]) is (fault == "jpeg xr")
    # a run with force that ended so has replaced files which no manifest lists
    site.api.convert(site.config, wait_seconds=WAIT)
    run = run_with(site, monkeypatch, fault, force=True)
    assert f"Job {run['job_id']}, a run with force on this folder, did not come to its end" in make_again(site)


@pytest.mark.parametrize("fault", ["worker", "error"])
def test_exit_code_1_with_a_reason(site, monkeypatch, fault):
    """The words of Java can be those of a worker process of --jobs: here ImProc went on, and an error of its own ended it.
    An error of Python before ImProc's own lines begin is a reason too."""
    site.source("a", ["s1"])
    site.configure()
    run = run_with(site, monkeypatch, fault)
    assert run["exit_code"] == 1 and run["exit_code_meaning"].startswith("at least one item failed")
    assert "the run was stopped by an error" in run["exit_code_meaning"]


def test_the_manifests_after_a_crash(site, monkeypatch):
    """Whether the run wrote them is read from its own lines. What the check then finds is said only while it is known."""
    site.source("a", ["s1"])
    site.configure()
    manifest = os.path.join(site.out, "improc_manifest.json")
    with open(manifest, "w", encoding="utf8") as fh:
        json.dump({"files": {}}, fh)
    run = crashed_run(site, monkeypatch)
    assert "are of earlier runs and do not list what this run made" in run["exit_code_meaning"]
    assert "manifests_before" not in run
    with open(manifest, "w", encoding="utf8") as fh:           # a later run, or that of ImProc 1.4.0 for an earlier one
        json.dump({"files": {}, "written": "since"}, fh)
    now = site.api.job_status(run["job_id"])["exit_code_meaning"]
    assert now.startswith("CRASHED: ") and ". It ended before it had written its manifests. A series" in now
    os.remove(os.path.join(site.state, run["job_id"], "console.txt"))           # then nothing is known
    assert "written its manifests" not in site.api.job_status(run["job_id"])["exit_code_meaning"]


def test_a_manifest_that_is_not_in_the_output_folder(site, monkeypatch):
    """A catalogue writes its manifest into work_dir, which can lie beside output_root: the check does not find it there."""
    site.source("a", ["s1"])
    site.configure(work_dir=os.path.join(site.root, "work"))
    os.makedirs(os.path.join(site.root, "work"))
    with open(os.path.join(site.root, "work", "improc_manifest.json"), "w", encoding="utf8") as fh:
        json.dump({"files": {}}, fh)
    run = crashed_run(site, monkeypatch)
    assert run["work_dir"] == os.path.join(site.root, "work")
    assert "no manifest lists what it made" in run["exit_code_meaning"]


def test_a_crash_after_the_last_file(site, monkeypatch):
    """The manifests list every file of such a run: another file than they say is damaged, not made again."""
    site.source("a", ["s1"])
    site.configure()
    site.api.convert(site.config, wait_seconds=WAIT)
    run = run_with(site, monkeypatch, "end", force=True)
    assert run["exit_code_meaning"].startswith("CRASHED: ") and "manifest" not in run["exit_code_meaning"]
    assert "did not come to its end" not in make_again(site)


def test_a_run_with_force_that_came_to_its_end(site):
    """Exit code 1 for a series that failed: the manifests were written, so nothing explains a file that differs."""
    site.source("a", ["s1", ("s2", "FAILED_VERIFICATION")])
    site.configure()
    assert site.api.convert(site.config, force=True, wait_seconds=WAIT)["exit_code"] == 1
    assert "no damage" not in make_again(site)


def test_a_run_with_force_that_crashed(site, monkeypatch):
    site.source("a", ["s1"])
    site.configure()
    site.api.convert(site.config, wait_seconds=WAIT)
    run = crashed_run(site, monkeypatch, force=True)
    assert "again, with force as this run. This was a run with force:" in run["exit_code_meaning"]
    assert f"Job {run['job_id']}, a run with force on this folder, did not come to its end" in make_again(site)
    # a later run of 1.3.1 lists nothing of it; one of 1.4.0 does so at its start: from then on a file that differs is damaged
    site.api.convert(site.config, wait_seconds=WAIT)
    assert "did not come to its end" in make_again(site)
    run_with(site, monkeypatch, "analyse")                  # the stand-in gives the line of 1.4.0 before it crashes
    assert "did not come to its end" not in make_again(site)


def test_a_check_that_crashed_is_no_result(site, monkeypatch):
    site.source("a", ["s1"])
    site.configure()
    site.api.convert(site.config, wait_seconds=WAIT)
    monkeypatch.setenv("FAKE_IMPROC_FAULT", "verify")
    check = site.api.verify_output(site.out, wait_seconds=WAIT)
    assert check["ok"] is False and check["exit_code_meaning"].startswith("CRASHED: ")
    assert "This is not a result" in check["exit_code_meaning"] and "same steps" not in check["exit_code_meaning"]
