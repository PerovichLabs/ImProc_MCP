"""
The two public Leica files that tests/test_real_improc.py uses. They are not part of this repository: they are fetched at a
fixed commit of the repositories that hold them, and checked by their SHA-256.

    python tests/public_files.py <folder>          # puts both into a folder; a file that is there and right is kept

The tests take a file from the path that its environment variable names, and fetch it themselves without one. Continuous
integration fetches both once with the command above and keeps them for all its jobs.
"""
import hashlib
import http.client
import os
import sys
import time
import urllib.request

# three XZ scans, 2 MB, from the test files of the readlif project (GPL-3.0)
SMALL = "xz-example.lif"
# one lifetime (FLIM) image, 36 MB, from the test data of the PhasorPy project (figshare 22336594)
LIFETIME = "FLIM_testdata.lif"
FILES = {
    SMALL: {"url": "https://raw.githubusercontent.com/Arcadia-Science/readlif/"
                   "9bfd7e5edf1b7ac67806a0ec11223bb9368c4b20/tests/artifacts/xz-example/xz-example.lif",
            "sha256": "1b69f2a44d82992d675cb7b7666c32593ea688166bc887e1f1158583cad2cb1b", "size": 2024563,
            "local": "IMPROC_MCP_REAL_SOURCE"},
    LIFETIME: {"url": "https://raw.githubusercontent.com/phasorpy/phasorpy-data/"
                      "e3e5dcf4c989a60a7c943dbdf5591f5b2b7221be/figshare_22336594/FLIM_testdata.lif",
               "sha256": "902d8fa6cd39da7cf062b32d43aab518fa2a851eab72b4bd8b8eca1bad591850", "size": 36473836,
               "local": "IMPROC_MCP_REAL_LIFETIME"},
}
WAITS = (5, 15, 30, 60, 120, 0)          # seconds after each attempt that failed: the server that holds the files can be busy
_fetched = {}                           # a file that two tests use is asked for once


def right(data: bytes, name: str) -> bool:
    return len(data) == FILES[name]["size"] and hashlib.sha256(data).hexdigest() == FILES[name]["sha256"]


def read(name: str) -> bytes:
    """The content of a file: from the path that its environment variable names, else from its address."""
    if name in _fetched:
        return _fetched[name]
    local, url = os.environ.get(FILES[name]["local"]), FILES[name]["url"]
    if local:
        with open(local, "rb") as fh:
            data = fh.read()
    else:
        for wait in WAITS:
            try:
                with urllib.request.urlopen(url, timeout=120) as response:
                    data = response.read()
                break
            except (OSError, http.client.HTTPException) as err:         # also a download that breaks off
                last = err
                print(f"{url}: {err}", flush=True)
                time.sleep(wait)
        else:
            raise RuntimeError(f"{url} could not be fetched: {last}")
    assert right(data, name), f"{local or url} is not the file that the tests were written for"
    _fetched[name] = data
    return data


def fetch(name: str, path: str) -> None:
    data = read(name)
    with open(path, "wb") as fh:
        fh.write(data)


if __name__ == "__main__":
    folder = sys.argv[1]
    os.makedirs(folder, exist_ok=True)
    for file in FILES:
        target = os.path.join(folder, file)
        if os.path.isfile(target):
            with open(target, "rb") as there:
                kept = right(there.read(), file)
        else:
            kept = False
        if not kept:
            fetch(file, target)
        print("kept" if kept else "fetched", target)
