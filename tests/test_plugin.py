"""The plugin in plugins/improc: that it is the server of this repository, and that its start (server.py) finds the
settings, says what is missing and runs a conversion through the stand-in for ImProc."""
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys

import anyio
import pytest

from mcp import ClientSession, StdioServerParameters, stdio_client

from test_server import TOOLS, content

TOP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PLUGIN = os.path.join(TOP, "plugins", "improc")
if not os.path.isdir(PLUGIN):
    pytest.skip("the source archive from PyPI does not hold the plugin", allow_module_level=True)
VARIABLES = ("IMPROC_PLUGIN_ENVIRONMENT", "IMPROC_PLUGIN_FOLDERS", "IMPROC_MCP_PYTHON", "IMPROC_MCP_ROOTS")


def read(*names):
    with open(os.path.join(TOP, *names), encoding="utf8") as fh:
        return json.load(fh)


def test_the_plugin_is_the_server_of_this_repository():
    run = subprocess.run([sys.executable, os.path.join(TOP, "plugins", "build.py"), "--check"], capture_output=True,
                         text=True, timeout=60)
    assert run.returncode == 0, run.stdout + run.stderr


def test_every_client_starts_the_same_command():
    claude = read("plugins", "improc", ".mcp.json")["mcpServers"]["improc"]
    codex = read("plugins", "improc", "mcp.json")["mcpServers"]["improc"]
    gemini = read("gemini-extension.json")["mcpServers"]["improc"]
    plain = [json.dumps(c["args"]).replace("${extensionPath}${/}plugins${/}improc", "ROOT").replace("${/}", "/")
             .replace("${CLAUDE_PLUGIN_ROOT}", "ROOT").replace("${PLUGIN_ROOT}", "ROOT") for c in (claude, codex, gemini)]
    assert plain[0] == plain[1] == plain[2] and "ROOT/server.py" in plain[0]
    assert claude["command"] == codex["command"] == gemini["command"] == "uv"
    settings = read("plugins", "improc", ".claude-plugin", "plugin.json")["userConfig"]
    assert {re.fullmatch(r"\$\{user_config\.(\w+)\}", v).group(1) for v in claude["env"].values()} == set(settings)
    assert {s["envVar"] for s in read("gemini-extension.json")["settings"]} == set(claude["env"])


def test_listing_texts_fit_the_directories():
    codex = read("plugins", "improc", "plugin.json")["extensions"]["com.openai"]["interface"]
    assert len(codex["displayName"]) <= 30 and len(codex["shortDescription"]) <= 30
    assert len(codex["longDescription"]) <= 4000 and len(codex["defaultPrompt"]) <= 3
    assert all(len(p) <= 128 for p in codex["defaultPrompt"])
    for folder, _, names in os.walk(PLUGIN):                   # Claude's directory holds back a larger file
        if "__pycache__" not in folder:
            assert all(os.path.getsize(os.path.join(folder, n)) < 256 * 1024 for n in names)


@pytest.fixture
def start(monkeypatch, tmp_path):
    """server.py of the plugin as a module, without settings and with a home folder of its own."""
    for name in VARIABLES:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    spec = importlib.util.spec_from_file_location("improc_plugin_start", os.path.join(PLUGIN, "server.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert module.SETTINGS_FILE.startswith(str(tmp_path))
    return module


def test_a_setting_that_the_client_did_not_fill_in_is_none(start, monkeypatch):
    monkeypatch.setenv("IMPROC_PLUGIN_ENVIRONMENT", "${user_config.improc_environment}")
    assert start.setting("IMPROC_PLUGIN_ENVIRONMENT", "IMPROC_MCP_PYTHON") == ""
    monkeypatch.setenv("IMPROC_MCP_PYTHON", sys.executable)
    assert start.setting("IMPROC_PLUGIN_ENVIRONMENT", "IMPROC_MCP_PYTHON") == sys.executable


@pytest.mark.parametrize("text, says", [
    ("{", "cannot be used"), ('["a"]', "cannot be used"), ('{"environment": 3}', "must be a text"),
    ('{"environment": "x", "folders": "D:\\\\a"}', "list of texts")])
def test_a_damaged_settings_file_is_named(start, text, says):
    os.makedirs(os.path.dirname(start.SETTINGS_FILE))
    with open(start.SETTINGS_FILE, "w", encoding="utf8") as fh:
        fh.write(text)
    environment, folders, wrong = start.settings_file()
    assert not environment and not folders and len(wrong) == 1 and says in wrong[0]


def test_problems_name_what_is_missing(start, tmp_path):
    assert len(start.problems("", [])) == 2
    assert start.problems(sys.executable, [str(tmp_path)]) == []
    assert "no Python" in start.problems(str(tmp_path), [str(tmp_path)])[0]
    assert "existing folder" in start.problems(sys.executable, ["relative"])[0]


def talk_to(command, args, env, talk):
    async def run():
        async with stdio_client(StdioServerParameters(command=command, args=args, env=env)) as (read_, write):
            async with ClientSession(read_, write) as session:
                await session.initialize()
                await talk(session)
    anyio.run(run)


def commands() -> list:
    """The start by this Python, and by uv exactly as the clients do it (needs uv and its package index)."""
    args = [a.replace("${CLAUDE_PLUGIN_ROOT}", PLUGIN) for a in read("plugins", "improc", ".mcp.json")["mcpServers"]
            ["improc"]["args"]]
    no_uv = pytest.mark.skipif(not (shutil.which("uv") and os.environ.get("IMPROC_MCP_TEST_UV")),
                               reason="IMPROC_MCP_TEST_UV is not set")
    return [pytest.param([sys.executable, os.path.join(PLUGIN, "server.py")], id="python"),
            pytest.param(["uv", *args], id="uv", marks=no_uv)]


@pytest.mark.parametrize("command", commands())
def test_without_settings_one_tool_says_what_to_do(command, tmp_path):
    env = {k: v for k, v in os.environ.items() if k not in VARIABLES}
    env["IMPROC_MCP_ROOTS"] = str(tmp_path / "absent")

    async def talk(session):
        assert {t.name for t in (await session.list_tools()).tools} == {"improc_environment"}
        answer = content(await session.call_tool("improc_environment", {}))
        assert answer["ok"] is False and "absent" in " ".join(answer["problems"])
        assert answer["settings_file"].endswith("plugin.json") and answer["what_to_do"]
    talk_to(command[0], command[1:], env, talk)


@pytest.mark.parametrize("command", commands())
def test_a_conversion_that_outlives_the_client(command, site):
    """With uv the server's own environment is a temporary one, which is gone when the client has closed: the job must go
    on without it."""
    site.source("a", ["s1", "s2", "s3", "s4"])
    site.configure(fake_sleep=2)
    env = dict(os.environ, IMPROC_PLUGIN_ENVIRONMENT=sys.executable, IMPROC_PLUGIN_FOLDERS=site.root,
               IMPROC_MCP_STATE_DIR=site.state, IMPROC_MCP_ROOTS=site.outside)
    job = {}

    async def begin(session):
        assert {t.name for t in (await session.list_tools()).tools} == TOOLS
        answer = content(await session.call_tool("improc_environment", {}))
        assert answer["ok"] and answer["roots"] == [site.root]                 # and not IMPROC_MCP_ROOTS too
        job.update(content(await session.call_tool("improc_convert", {"config_file": site.config, "wait_seconds": 1})))
        assert job["state"] == "running" and job["start"]["method"] != "child"

    async def after(session):
        for _ in range(6):
            done = content(await session.call_tool("improc_job_result", {"job_id": job["job_id"], "wait_seconds": 20}))
            if done["state"] != "running":
                break
        assert done["state"] == "finished" and done["exit_code"] == 0, done
        assert done["series"]["verified_ok"] == 4
    talk_to(command[0], command[1:], env, begin)
    talk_to(command[0], command[1:], env, after)
