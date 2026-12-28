# SPDX-License-Identifier: Apache-2.0
"""
Start of improc-mcp from a plugin (Claude Code, Claude Cowork, Codex) or from the Gemini CLI extension.

Two settings are needed: the folder (or the Python) of the environment that has ImProc, and the folders the server
may use. They are taken from the first place that has them:

  1. IMPROC_PLUGIN_ENVIRONMENT and IMPROC_PLUGIN_FOLDERS, which the plugin fills from its own settings;
  2. IMPROC_MCP_PYTHON and IMPROC_MCP_ROOTS, the variables that the server itself reads (see the README);
  3. the file .improc-mcp/plugin.json in the home folder, for clients that neither ask for settings nor pass on
     variables:  {"environment": "C:\\miniforge3\\envs\\lmproc", "folders": ["D:\\microscopy"]}

In the variables, folders are separated by ";" on Windows and ":" elsewhere. While a setting is missing or wrong, none of
the person's images is touched: the client then gets one tool, improc_environment, which says what to set. Without that a
client shows only that the server did not start, and gives no reason.
"""
from __future__ import annotations

import json
import os
import sys

SETTINGS_FILE = os.path.join(os.path.expanduser("~"), ".improc-mcp", "plugin.json")
EXAMPLE = (("C:\\miniforge3\\envs\\lmproc", "D:\\microscopy") if os.name == "nt"
           else ("/home/you/miniforge3/envs/lmproc", "/data/microscopy"))


def setting(*names: str) -> str:
    """The first of these variables that is filled in. A client that does not know a setting leaves its ${...} there."""
    for name in names:
        value = os.environ.get(name, "").strip()
        if value and not value.startswith("${"):
            return value
    return ""


def settings_file() -> tuple[str, list[str], list[str]]:
    """environment, folders and problems of the settings file; empty when there is none."""
    try:
        with open(SETTINGS_FILE, encoding="utf-8-sig") as fh:      # -sig: Windows editors can put a mark at the start
            values = json.load(fh)
        environment, folders = values.get("environment", ""), values.get("folders", [])
        if not isinstance(environment, str) or not isinstance(folders, list) \
                or not all(isinstance(f, str) for f in folders):
            raise ValueError('"environment" must be a text and "folders" a list of texts')
    except FileNotFoundError:
        return "", [], []
    except (OSError, ValueError, AttributeError) as err:
        return "", [], [f"The settings file {SETTINGS_FILE} cannot be used: {err}"]
    return environment.strip(), [f.strip() for f in folders if f.strip()], []


def improc_python(place: str) -> str:
    """The Python of an environment folder, or `place` itself when it is a file; "" when there is none."""
    place = os.path.abspath(place)
    inside = (["python.exe", os.path.join("Scripts", "python.exe")] if os.name == "nt"
              else [os.path.join("bin", "python"), os.path.join("bin", "python3")])
    return next((p for p in [place, *(os.path.join(place, i) for i in inside)] if os.path.isfile(p)), "")


def problems(environment: str, folders: list[str]) -> list[str]:
    out = []
    if not environment:
        out.append("The folder of the environment that has ImProc is not set (plugin setting 'ImProc environment "
                   "folder', or \"environment\" in the settings file).")
    elif not improc_python(environment):
        out.append(f"There is no Python in the environment folder {environment}.")
    if not folders:
        out.append("No folder is set that the server may use (plugin setting 'Folders ImProc may read and write', or "
                   "\"folders\" in the settings file).")
    out += [f"{f} is not the absolute path of an existing folder." for f in folders
            if not (os.path.isabs(f) and os.path.isdir(f))]
    return out


def leave_own_environment() -> None:
    """Take the environment that uv made for this server out of the variables, so that ImProc runs as without it."""
    venv = os.environ.pop("VIRTUAL_ENV", None)
    if venv:
        own = os.path.normcase(os.path.join(os.path.abspath(venv), "Scripts" if os.name == "nt" else "bin"))
        parts = os.environ.get("PATH", "").split(os.pathsep)
        os.environ["PATH"] = os.pathsep.join(p for p in parts if os.path.normcase(os.path.abspath(p or ".")) != own)


def serve_setup_help(found: list[str]) -> int:
    """The server while it is not set up: the one tool that a client is told to call first, saying what is missing."""
    from mcp.server.mcpserver import MCPServer
    from mcp.types import ToolAnnotations

    from improc_mcp import IMPROC_VERSIONS, __version__

    mcp = MCPServer("improc", version=__version__, instructions="ImProc is not set up yet. Call improc_environment and "
                    "tell the person what it says is missing. Nothing can be converted or checked before.")

    title = "Check the ImProc installation"

    @mcp.tool(title=title, annotations=ToolAnnotations(title=title, read_only_hint=True, destructive_hint=False,
                                                       idempotent_hint=True, open_world_hint=False))
    async def improc_environment() -> dict:
        """Says what is missing before ImProc can be used from here. Reads and starts nothing."""
        return {"ok": False, "improc_mcp_version": __version__, "problems": found,
                "what_to_do": f"Ask the person to install ImProc {' or '.join(IMPROC_VERSIONS)} with its conda environment "
                              "(https://github.com/PerovichLabs/ImProc_MCP#install), to fill in the two settings of the "
                              "plugin and to restart the client. Which folders may be used is the person's choice.",
                "settings_file": SETTINGS_FILE,
                "settings_file_is_for": "a client that has no settings for a plugin (Cowork, Codex)",
                "settings_file_example": {"environment": EXAMPLE[0], "folders": [EXAMPLE[1]]}}

    mcp.run()
    return 0


def main() -> int:
    environment = setting("IMPROC_PLUGIN_ENVIRONMENT", "IMPROC_MCP_PYTHON")
    folders = [f.strip() for f in setting("IMPROC_PLUGIN_FOLDERS", "IMPROC_MCP_ROOTS").split(os.pathsep) if f.strip()]
    wrong = []
    if not environment or not folders:
        of_file = settings_file()
        environment, folders, wrong = environment or of_file[0], folders or of_file[1], of_file[2]
    leave_own_environment()
    found = wrong + problems(environment, folders)
    if found:
        print("improc-mcp: not set up: " + " ".join(found), file=sys.stderr)
        return serve_setup_help(found)
    os.environ.pop("IMPROC_MCP_ROOTS", None)      # the server would add these folders to the ones named here
    from improc_mcp.server import main as serve
    argv = ["--python", improc_python(environment)]
    for folder in folders:
        argv += ["--root", folder]
    return serve(argv)


if __name__ == "__main__":
    sys.exit(main())
