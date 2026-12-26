import json
import os
import subprocess
import sys

import anyio
import pytest

from mcp import ClientSession, StdioServerParameters, stdio_client

from conftest import FAKE

TOOLS = {"improc_environment", "improc_new_config", "improc_catalog", "improc_convert", "improc_verify_output",
         "improc_verify_series", "improc_qa", "improc_job_status", "improc_job_result", "improc_list_jobs",
         "improc_cancel_job", "improc_read_records", "improc_check_sources"}


def run_server(*args, env=None):
    return subprocess.run([sys.executable, "-m", "improc_mcp", *args], capture_output=True, text=True,
                          stdin=subprocess.DEVNULL, timeout=120, env=env)


def test_no_root_is_exit_code_2(tmp_path):
    env = {k: v for k, v in os.environ.items() if k != "IMPROC_MCP_ROOTS"}
    assert run_server(env=env).returncode == 2
    run = run_server("--root", str(tmp_path / "absent"), env=env)
    assert run.returncode == 2 and "not started" in run.stderr and run.stdout == ""


def test_version():
    run = run_server("--version")
    assert run.returncode == 0 and run.stdout.startswith("improc-mcp ")


def content(result):
    """What a tool returned, as the client is given it."""
    if getattr(result, "structured_content", None) is not None:
        return result.structured_content
    return json.loads(result.content[0].text)


def test_through_the_protocol(site):
    site.source("a", ["s1", ("bad", "FAILED_VERIFICATION")])
    env = dict(os.environ)                       # holds the PYTHONPATH of the stand-in ImProc
    params = StdioServerParameters(command=sys.executable, env=env,
                                   args=["-m", "improc_mcp", "--root", site.root, "--state-dir", site.state])

    async def talk():
        async with stdio_client(params) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                assert {t.name for t in (await session.list_tools()).tools} == TOOLS

                env_out = content(await session.call_tool("improc_environment", {}))
                assert env_out["ok"] and env_out["roots"] == [site.root]

                made = await session.call_tool("improc_new_config", {
                    "config_file": site.config, "sources": [site.data], "output_root": site.out,
                    "timezone": "Etc/UTC"})
                assert not made.is_error and content(made)["ok"]

                run = content(await session.call_tool("improc_convert", {"config_file": site.config,
                                                                         "wait_seconds": 50}))
                assert run["state"] == "finished" and run["exit_code"] == 1 and run["ok"] is False
                assert run["series"]["verified_ok"] == 1 and run["series"]["not_verified"] == 1

                status = content(await session.call_tool("improc_job_status", {"job_id": run["job_id"]}))
                assert status["exit_code"] == 1

                rec = content(await session.call_tool("improc_read_records", {
                    "config_file": site.config, "what": "series_record", "name": "a_bad"}))
                assert rec["status"] == "FAILED_VERIFICATION" and rec["verified"] is False

                refused = await session.call_tool("improc_verify_output", {"target": site.outside})
                assert refused.is_error and "outside the folders" in refused.content[0].text

    anyio.run(talk)

def test_job_goes_on_when_the_client_is_closed(site):
    """A client may end every process it started when it closes (the SDK's client does on Windows)."""
    site.source("a", ["s1", "s2", "s3", "s4"])
    site.configure(fake_sleep=2)
    params = StdioServerParameters(command=sys.executable, env=dict(os.environ),
                                   args=["-m", "improc_mcp", "--root", site.root, "--state-dir", site.state])

    async def talk():
        async with stdio_client(params) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                run = content(await session.call_tool("improc_convert", {"config_file": site.config,
                                                                         "wait_seconds": 1}))
                assert run["state"] == "running" and run["start"]["method"] != "child"
                return run["job_id"]

    job_id = anyio.run(talk)
    # the client and the server are closed; the job is read as a server started later reads it
    end = site.api.job_result(job_id, wait_seconds=50)
    if end["state"] == "running":
        end = site.api.job_result(job_id, wait_seconds=50)
    assert end["state"] == "finished" and end["exit_code"] == 0 and end["ok"] is True
    assert end["series"]["verified_ok"] == 4