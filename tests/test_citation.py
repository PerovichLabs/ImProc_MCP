"""How to cite ImProc: the same words in every place, and in the answers with the version that a record names."""
import json
import os
import re

import pytest

from improc_mcp import __version__, api

TOP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def text_of(name):
    """A file of this repository in one line, without the marks of Markdown and of a quotation."""
    with open(os.path.join(TOP, name), encoding="utf8") as fh:
        return " ".join(re.sub(r"^> |\*", "", fh.read(), flags=re.M).split())


def test_the_reference_is_the_same_in_every_place():
    who, doi = api.CITATION.split(" (Version {version})")[0], re.search(r"10\.5281/zenodo\.\d+", api.CITATION)[0]
    assert api.CITATION.format(version="1.4.2") in text_of("NOTICE")
    assert api.CITATION.format(version="1.4.2") in text_of("README.md")
    description = json.loads(text_of("mcpb/manifest.json"))["long_description"]
    assert who in description and doi in description
    assert f"doi: {doi}" in text_of("CITATION.cff") and who.split("(2026). ")[1] in text_of("CITATION.cff")


def test_the_version_of_the_server_is_the_same_in_every_place():
    server = json.loads(text_of("server.json"))
    assert {server["version"], server["packages"][0]["version"], json.loads(text_of("mcpb/manifest.json"))["version"]} == {__version__}
    assert f'version: "{__version__}"' in text_of("CITATION.cff")
    for command in re.findall(r"improc-mcp(?:==|@)([\w.]+)", text_of("README.md")):
        assert command == __version__


@pytest.mark.parametrize("version", ["1.4.2", "1.4.1", "1.4.0"])
def test_the_answers_name_the_version_that_ran(site, monkeypatch, version):
    monkeypatch.setenv("FAKE_IMPROC_VERSION", version)
    site.source("a", ["s1"])
    site.configure()
    assert f"(Version {version})" in site.api.environment()["citation"]["reference"]
    assert "citation" not in site.api.catalog(site.config, wait_seconds=50)               # it made no image
    run = site.api.convert(site.config, wait_seconds=50)
    assert run["exit_code"] == 0 and run["improc_version"] == version and run["improc_mcp_version"] == __version__
    assert f"(Version {version})" in run["citation"]["reference"] and f"improc-mcp {__version__}" in run["citation"]["note"]
    # another ImProc is installed since: the answer about the run stays that of the run
    monkeypatch.setenv("FAKE_IMPROC_VERSION", "1.3.1")
    assert site.api.job_status(run["job_id"])["citation"] == run["citation"]
    # a job that an earlier version of this server started: it did not record its version, so none is named
    path = os.path.join(site.state, run["job_id"], "job.json")
    with open(path, encoding="utf8") as fh:
        job = json.load(fh)
    del job["improc_mcp_version"]
    with open(path, "w", encoding="utf8") as fh:
        json.dump(job, fh)
    old = site.api.job_status(run["job_id"])
    assert "improc_mcp_version" not in old and "(improc-mcp)" in old["citation"]["note"]
