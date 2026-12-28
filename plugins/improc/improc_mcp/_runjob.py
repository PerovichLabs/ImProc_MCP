# SPDX-License-Identifier: Apache-2.0
"""
improc_mcp._runjob -- runs one ImProc command and records how it ended.

    python -m improc_mcp._runjob <job folder> [--hold]

Started by the server, detached from it, so that a conversion of several hours does not end when the client
closes the server. Reads <job folder>/job.json (keys: command, env, lock_file, work_dir), runs the command with its output
in <job folder>/console.txt, rewrites <job folder>/heartbeat every second while the command runs, stops the
command when <job folder>/cancel appears, and at the end writes <job folder>/exit.json (exit_code, ended_utc,
cancelled, tables_after, run_log_end). The exit code is the one of the ImProc command, unchanged.

lock_file: a file this process keeps locked (an operating-system lock, gone with the process) for as long as the
command runs, so that no second command is started on the same work_dir. If it is locked already, nothing is run.

--hold: wait for the line "go" on standard input before anything else, and do nothing if it does not come. The
server uses it to check where the process landed before it lets it run.
"""
from __future__ import annotations

import datetime as dt
import functools
import hashlib
import json
import os
import signal
import subprocess
import sys
import time


REFUSED_FOR = 2.0            # seconds for which a file that Windows refuses is asked for again


def patiently(action, wait: float | None = None):
    """What action() gives. Windows refuses a file (PermissionError) for the instant in which another process gives it
    its name or removes it, and for as long as one, for example a virus scanner, has it for itself: tried again for
    `wait` seconds (None: REFUSED_FOR; 0: tried once), then the refusal is passed on."""
    end = time.monotonic() + (REFUSED_FOR if wait is None else wait)
    while True:
        try:
            return action()
        except PermissionError:
            if time.monotonic() >= end:
                raise
        time.sleep(0.02)


def in_rounds(read, keys, errors: tuple) -> dict:
    """{key: read(key), or the error of the kinds `errors` that it ended with}. Those that were refused (see `patiently`;
    read() must not wait itself) are read again together for REFUSED_FOR seconds in all, so that many files that stay
    closed do not take that time each, nor one of them the time of the others."""
    out, left, end = {}, list(keys), None
    while True:
        for key in left:
            try:
                out[key] = read(key)
            except errors as err:
                out[key] = err
        left = [key for key in left if isinstance(out[key], PermissionError)
                or isinstance(out[key], Exception) and isinstance(out[key].__cause__, PermissionError)]
        end = end or time.monotonic() + REFUSED_FOR            # the first round can take longer: thousands of records
        if not left or time.monotonic() >= end:
            return out
        time.sleep(0.05)


@functools.cache
def _create_file():
    """CreateFileW of Windows. Not _winapi.CreateFile: in Python 3.11.0 to 3.11.7, 3.12.0 and 3.12.1 that does not find a
    path with letters outside the code page of the system."""
    import ctypes
    from ctypes import wintypes
    function = ctypes.WinDLL("kernel32", use_last_error=True).CreateFileW
    function.argtypes = (wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID, wintypes.DWORD,
                         wintypes.DWORD, wintypes.HANDLE)
    function.restype = wintypes.HANDLE
    return function


def _open_and_share(path: str, flags: int) -> int:
    """Windows: open a file for reading and let other processes rename, replace or remove it meanwhile. The open() of
    Python does not: it is refused in the instant in which a file gets its name (os.replace holds the file for that),
    and as long as it has a file open, ImProc could not move that file aside."""
    import ctypes
    import msvcrt
    generic_read, share_all, open_existing, normal = 0x80000000, 1 | 2 | 4, 3, 0x80     # 4: others may delete and rename
    handle = _create_file()(path, generic_read, share_all, None, open_existing, normal, None)
    if handle in (None, ctypes.c_void_p(-1).value):
        code = ctypes.get_last_error()
        raise OSError(0, ctypes.FormatError(code), path, code)      # Python makes a PermissionError and so on of the code
    return msvcrt.open_osfhandle(handle, os.O_RDONLY)


_opener = _open_and_share if os.name == "nt" else None


def open_to_read(path: str, mode: str = "r", wait: float | None = None, **kwargs):
    """open() for a file that another process may be writing, renaming or reading at this moment; `wait` as in
    `patiently`. Every file of a job or of ImProc is read through this."""
    return patiently(lambda: open(path, mode, opener=_opener, **kwargs), wait)


def write_json_atomic(path: str, obj) -> None:
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf8") as fh:
        json.dump(obj, fh, indent=1)
    patiently(lambda: os.replace(tmp, path))


LOCK_NAME = ".improc_mcp_job.lock.tmp"     # a name ImProc leaves out of its run manifests (.<name>.tmp)
_LOCK_BYTE = 1 << 30                       # Windows locks one byte far behind the text, which stays readable


def take_lock(path: str, wait: float | None = None):
    """Open `path` and lock it without waiting for the lock. The open file, or None if another process holds the lock.
    `wait` as in `patiently`: Windows refuses the file while the last holder removes it."""
    fd = patiently(lambda: os.open(path, os.O_RDWR | os.O_CREAT, 0o644), wait)
    try:
        if os.name == "nt":
            import msvcrt
            os.lseek(fd, _LOCK_BYTE, os.SEEK_SET)
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        os.close(fd)
        return None
    return fd


def close_lock(fd) -> None:
    """Give up a lock that take_lock has given. Closing the file would do; Windows can take a moment for that, so the
    byte is unlocked first there. On POSIX it is not: the command shares the lock and may still need it."""
    try:
        if os.name == "nt":
            import msvcrt
            os.lseek(fd, _LOCK_BYTE, os.SEEK_SET)
            msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
    except OSError:
        pass
    os.close(fd)


def lock_text(path: str, wait: float | None = None) -> str:
    """What the holder of the lock wrote about itself, in one line; `wait` as in `patiently`."""
    try:
        with open_to_read(path, "rb", wait=wait) as fh:
            return "; ".join(fh.read(1000).decode("utf8", errors="replace").strip().splitlines())
    except OSError:
        return ""


def release_lock(fd, path: str) -> None:
    try:
        close_lock(fd)
        os.remove(path)
    except OSError:
        pass                               # another run has taken it meanwhile, or the folder is gone


def write_exit(folder: str, record: dict) -> None:
    end = time.monotonic() + 30            # the last thing known about the job: worth trying for a while
    while True:
        try:
            write_json_atomic(os.path.join(folder, "exit.json"), record)
            return
        except OSError:
            if time.monotonic() >= end:
                return
        time.sleep(1.0)


# The tables in work_dir that a run replaces: the catalogue step the first three, the convert step the last one.
RUN_TABLES = ("access_denied.csv", "catalog_files.csv", "catalog_series.csv", "source_checks.csv")


def table_stamps(work_dir: str) -> dict:
    """Time and size of each of RUN_TABLES as text, None for one that is not there. ImProc leaves the tables of an
    earlier run in place until it writes its own; a stamp taken before and one taken after a run tell which are
    its own. Stamps are only compared with each other, so it does not matter whose clock made them."""
    out = {}
    for name in RUN_TABLES:
        try:
            st = os.stat(os.path.join(work_dir, name))
            out[name] = f"{st.st_mtime_ns} {st.st_size}"
        except OSError:
            out[name] = None
    return out


def log_mark(path: str, end: int) -> str:
    """A mark of the text just before byte `end` of a log, to see later whether it is still the same log."""
    with open_to_read(path, "rb") as fh:
        fh.seek(max(0, end - 200))
        return hashlib.sha256(fh.read(end - max(0, end - 200))).hexdigest()[:16]


def log_end(path: str, work_dir: str) -> dict:
    """Where the part of a job in run.log ends (a later run writes on from there), and the mark of the log there;
    0 = the job wrote no log; {} when nothing can be said, for example because a network drive is away."""
    try:
        size = os.path.getsize(path)
        return {"run_log_end": size, "run_log_mark": log_mark(path, size)}
    except FileNotFoundError:
        return {"run_log_end": 0} if os.path.isdir(work_dir) else {}
    except OSError:
        return {}


def utc_now() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")


def stop_tree(proc: subprocess.Popen) -> None:
    """Stop the command and the processes it started (the workers of --jobs)."""
    if proc.poll() is not None:
        return
    if os.name == "nt":
        subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
    else:
        try:
            os.killpg(proc.pid, signal.SIGTERM)
        except ProcessLookupError:
            return
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) not in (1, 2) or argv[1:] not in ([], ["--hold"]):
        print("usage: python -m improc_mcp._runjob <job folder> [--hold]", file=sys.stderr)
        return 2
    folder = argv[0]
    if len(argv) == 2 and sys.stdin.readline().strip() != "go":
        return 0
    try:
        with open_to_read(os.path.join(folder, "job.json"), encoding="utf8") as fh:
            job = json.load(fh)
    except PermissionError as err:                 # said at once: without a report the job would look like a slow start
        write_exit(folder, {"exit_code": None, "ended_utc": utc_now(), "cancelled": False,
                            "error": f"nothing was run: the job record could not be opened: {err}"})
        return 2
    env = dict(os.environ)
    env.update(job.get("env") or {})
    heartbeat, cancel = os.path.join(folder, "heartbeat"), os.path.join(folder, "cancel")
    record = {"exit_code": None, "ended_utc": None, "cancelled": False, "error": None}
    lock_file, lock, proc = job.get("lock_file"), None, None
    try:
        if lock_file:
            os.makedirs(os.path.dirname(lock_file), exist_ok=True)
            lock = take_lock(lock_file)
            if lock is None:
                record["error"] = (f"nothing was run: another run holds {lock_file} "
                                   f"({lock_text(lock_file) or 'no details'})")
                return 2
            os.ftruncate(lock, 0)
            os.lseek(lock, 0, os.SEEK_SET)
            os.write(lock, f"job {job.get('job_id')}, process {os.getpid()}, since {utc_now()}\n".encode("utf8"))
        with open(os.path.join(folder, "console.txt"), "ab") as console:
            try:
                # on POSIX the command inherits the lock: it stays taken while the command or anything it
                # started is alive, even if this process is not
                proc = subprocess.Popen(job["command"], cwd=folder, env=env, stdin=subprocess.DEVNULL,
                                        stdout=console, stderr=subprocess.STDOUT,
                                        start_new_session=(os.name != "nt"),
                                        pass_fds=(lock,) if lock is not None and os.name != "nt" else ())
            except OSError as err:
                record["error"] = f"the command could not be started: {err}"
                return 2
            if lock is not None:                       # who has to stop ImProc by hand needs its own number
                try:
                    os.write(lock, f"ImProc runs as process {proc.pid}\n".encode("utf8"))
                except OSError:
                    pass
            problems = 0
            while True:
                # neither a heartbeat that cannot be written nor a cancel file that cannot be looked at may
                # end this loop: the command goes on, and its exit code must still be recorded
                try:
                    with open(heartbeat, "w", encoding="utf8") as fh:
                        fh.write(utc_now())
                except OSError as err:
                    problems += 1
                    record["heartbeat_problems"] = {"count": problems, "last": str(err)}
                try:
                    proc.wait(timeout=1.0)
                    break
                except subprocess.TimeoutExpired:
                    pass
                try:
                    if os.path.exists(cancel):         # in every turn: an attempt to stop the command can fail
                        record["cancelled"] = True
                        stop_tree(proc)
                except OSError:
                    record["cancelled"] = False        # not stopped: look again in a second
            record["exit_code"] = proc.returncode
        return 0
    except BaseException as err:
        record["error"] = f"the process that watched the command ended early: {type(err).__name__}: {err}"
        raise
    finally:
        if proc is not None and proc.poll() is None:
            record["error"] = (f"{record['error']}; the command (process {proc.pid}) was still running, its exit "
                               "code is not known")
        record["ended_utc"] = utc_now()
        if job.get("work_dir") and os.path.isdir(job["work_dir"]):       # while the lock still keeps others out
            record["tables_after"] = table_stamps(job["work_dir"])
        if job.get("run_log"):
            record.update(log_end(job["run_log"], job["work_dir"]))
        write_exit(folder, record)
        if lock is not None:
            release_lock(lock, lock_file)


if __name__ == "__main__":
    sys.exit(main())