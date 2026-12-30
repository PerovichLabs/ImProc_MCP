import json
import os
import re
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


# what an answer can hold beside exit code 0 that makes plain_success false. "warnings" is no such key, for some of its lines
# count for nothing or stand under source_check too: test_improc_140.py says when they count
REASONS = ("series_without_a_date", "source_files_without_pixel_data", "source_files_taken_for_thumbnails",
           "series_with_too_long_paths", "folders_not_read", "improc_version_problem", "replaced_images_of_other_sources")
# how the reasons begin that have no key of their own, or one that can hold other things as well
BEGINNINGS = (r"IMAGES OF OTHER SOURCE FILES REPLACED: ", r"OUTPUT NOT THERE NOW: ", r"(ANOTHER PIXEL SIZE IN A|PIXEL SIZE OF A|OTHER CHANNELS IN A) COPY", r"LEFT OUT BY THE CATALOGUE, ", r"OUTPUT (MISSING|CHANGED): of ", r"SOURCE FILES CHANGED: when ", r"ImProc gave \d+ warning",
              r"(ImProc left out series of this run, because it counts them as not converted or not verified|"
              r"(at least )?\d+ series( that this run selected)? have no verified OME-TIFF) \(see ",
              r"THE EARLIER CATALOGUE THAT THIS RUN USED LACKS ",
              r"ImProc held back \d+ series and did not convert them, ")


def check_reasons(out):
    """In every answer about a job: exit_code_meaning names each reason for plain_success false behind the same mark, and the
    mark stands nowhere else. A reader takes a finding without it for no reason."""
    text = out["exit_code_meaning"]
    first, *marked = text.split("NOT A PLAIN SUCCESS: ")
    if out["ok"] and any(key in out for key in REASONS):
        assert out["plain_success"] is False, text
    if not (out["ok"] and out.get("plain_success") is False):
        assert not marked, text
        return
    keys = [key for key in REASONS if key in out]
    if "later_run" not in out:
        keys += ["source_check." + key for key in out.get("source_check", {}) if key != "note"]
    if "not_taken_in_unknown" in out:
        keys.append("not_taken_in_unknown")
    assert marked, text
    for key in keys:
        assert any(f"(see {key})" in part for part in marked) and f"(see {key})" not in first, (key, text)
    for begin in BEGINNINGS:                                    # each one that is there stands right behind the mark
        assert len(re.findall(begin, text)) == sum(1 for part in marked if re.match(begin, part)), (begin, text)


@pytest.fixture(autouse=True)
def reasons_are_marked(monkeypatch):
    """Every test that asks for a job checks this too."""
    describe = Api._describe

    def checked(self, job, tail_lines):
        out = describe(self, job, tail_lines)
        check_reasons(out)
        return out
    monkeypatch.setattr(Api, "_describe", checked)


@pytest.fixture
def site(tmp_path, monkeypatch):
    old = os.environ.get("PYTHONPATH")
    monkeypatch.setenv("PYTHONPATH", FAKE + (os.pathsep + old if old else ""))
    monkeypatch.delenv("FAKE_IMPROC_NO_JAVA", raising=False)
    return Site(tmp_path)