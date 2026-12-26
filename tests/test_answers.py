"""What a client is told about each tool, and the size of one answer."""
import json
import subprocess
import sys

import anyio
import pytest

from improc_mcp import records
from improc_mcp.api import Refused
from improc_mcp.server import build

READ_ONLY = {"improc_environment", "improc_verify_output", "improc_check_sources", "improc_job_status",
             "improc_job_result", "improc_list_jobs", "improc_read_records"}
MAY_REPLACE = {"improc_catalog", "improc_convert", "improc_qa", "improc_cancel_job", "improc_verify_series"}


def test_every_tool_has_a_title_and_its_hints(site):
    tools = anyio.run(build(site.api).list_tools)
    assert len(tools) == 13
    for tool in tools:
        assert tool.title and tool.annotations is not None, tool.name
        assert tool.annotations.read_only_hint is (tool.name in READ_ONLY), tool.name
        assert tool.annotations.destructive_hint is (tool.name in MAY_REPLACE), tool.name
        assert tool.annotations.open_world_hint is False, tool.name


def test_a_long_table_comes_in_parts_that_fit(site, monkeypatch):
    for i in range(12):
        site.source(f"f{i:02d}", ["s1"])
    site.configure()
    assert site.api.catalog(site.config, wait_seconds=50)["exit_code"] == 0
    whole = site.api.read_records(site.config, "catalog_series", limit=500)
    assert whole["rows_total"] == whole["rows_returned"] == 12 and "next_offset" not in whole
    monkeypatch.setattr(records, "MAX_ANSWER_CHARS", len(json.dumps(whole["rows"])) // 3)
    rows, offset, calls = [], 0, 0
    while offset is not None:
        part = site.api.read_records(site.config, "catalog_series", offset=offset, limit=500)
        assert part["rows_returned"] == len(part["rows"]) >= 1
        rows, offset, calls = rows + part["rows"], part.get("next_offset"), calls + 1
    assert rows == whole["rows"] and calls > 1            # nothing left out, nothing twice
    monkeypatch.setattr(records, "MAX_ANSWER_CHARS", 1)   # one row is given even if it alone is too long
    assert site.api.read_records(site.config, "series_status")["rows_returned"] == 1


def test_a_missing_improc_is_not_a_failed_check(site, monkeypatch):
    """Python ends `-m improc verify` with exit code 1 when there is no ImProc: the code of a file that differs."""
    site.source("a", ["s1"])
    site.configure()
    monkeypatch.delenv("PYTHONPATH")
    if subprocess.run([sys.executable, "-c", "import lmproc"], capture_output=True).returncode == 0:
        pytest.skip("ImProc is installed in this environment")
    for run in (lambda: site.api.verify_output(site.out), lambda: site.api.check_sources([site.data]),
                lambda: site.api.catalog(site.config)):
        with pytest.raises(Refused, match="ImProc is not installed.*nothing was run or checked"):
            run()
    assert site.api.list_jobs()["jobs_total"] == 0
    assert "without ImProc" in site.api.environment()["consequence"]
