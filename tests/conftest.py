import json
import os
import sys

import pytest

from improc_mcp.api import Api
from improc_mcp.roots import Roots

FAKE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fake_improc")


class Site:
    """A root folder with source files of the stand-in ImProc, and the server functions on it."""

    def __init__(self, tmp_path):
        self.root = os.path.realpath(tmp_path / "root")
        self.outside = os.path.realpath(tmp_path / "outside")
        self.state = os.path.realpath(tmp_path / "state")
        self.data = os.path.join(self.root, "data")
        self.out = os.path.join(self.root, "out")
        self.work = os.path.join(self.out, "_pipeline")
        self.config = os.path.join(self.root, "pipeline.yaml")
        for folder in (self.data, self.out, self.outside):
            os.makedirs(folder)
        self.api = Api(Roots([self.root]), self.state, sys.executable)

    def source(self, name, series, check=None):
        """Write <name>.fake; `series` is a list of names or (name, behaviour). `check` is what ImProc's check of
        the source file finds: "incomplete", "ends in zeros", "not closed"; None = complete."""
        mark = os.path.join(self.data, name + ".fake.check")
        if check:
            with open(mark, "w", encoding="utf8") as fh:
                fh.write(check)
        elif os.path.exists(mark):
            os.remove(mark)
        listed = [{"name": s} if isinstance(s, str) else {"name": s[0], "behave": s[1]} for s in series]
        with open(os.path.join(self.data, name + ".fake"), "w", encoding="utf8") as fh:
            json.dump(listed, fh)

    def gates(self, *names, close=()):
        """Let the stand-in go on at these points (see gate in fake_improc/lmproc/__main__.py); `close`: wait there."""
        folder = os.path.join(self.root, "gate")
        os.makedirs(folder, exist_ok=True)
        for name in names:
            open(os.path.join(folder, name), "w").close()
        for name in close:
            os.remove(os.path.join(folder, name))
        return folder

    def configure(self, **extra):
        self.api.new_config(self.config, [self.data], self.out, "Etc/UTC")
        if extra:
            with open(self.config, "a", encoding="utf8") as fh:
                for key, value in extra.items():
                    fh.write(f"{key}: {json.dumps(value)}\n")
        return self.config


@pytest.fixture
def site(tmp_path, monkeypatch):
    old = os.environ.get("PYTHONPATH")
    monkeypatch.setenv("PYTHONPATH", FAKE + (os.pathsep + old if old else ""))
    monkeypatch.delenv("FAKE_IMPROC_NO_JAVA", raising=False)
    return Site(tmp_path)