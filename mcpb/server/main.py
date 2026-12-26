# SPDX-License-Identifier: Apache-2.0
"""
Start of improc-mcp from the Claude Desktop bundle.

    main.py --improc-env <environment folder> <root folder> [<root folder> ...]

Claude Desktop expands the folders a user picks to separate arguments, so one "--root" cannot stand before all of
them: this file puts it there. It also finds the Python inside the environment folder, and takes the bundle's own
Python environment (set by uv) out of the environment variables, so that ImProc runs as it does without the bundle.
"""
from __future__ import annotations

import os
import sys


def improc_python(env: str) -> str:
    """The Python of the environment folder (or `env` itself if a Python program was picked)."""
    env = os.path.abspath(env)
    if os.path.isfile(env):
        return env
    places = (["python.exe", os.path.join("Scripts", "python.exe")] if os.name == "nt"
              else [os.path.join("bin", "python"), os.path.join("bin", "python3")])
    for place in places:
        if os.path.isfile(os.path.join(env, place)):
            return os.path.join(env, place)
    # not found: the server still starts, and improc_environment names this path as what could not be run
    print(f"improc-mcp: no Python in the environment folder {env}", file=sys.stderr)
    return os.path.join(env, places[0])


def without_bundle_environment() -> None:
    venv = os.environ.pop("VIRTUAL_ENV", None)
    if venv:
        own = os.path.normcase(os.path.join(os.path.abspath(venv), "Scripts" if os.name == "nt" else "bin"))
        parts = os.environ.get("PATH", "").split(os.pathsep)
        os.environ["PATH"] = os.pathsep.join(p for p in parts if os.path.normcase(os.path.abspath(p or ".")) != own)


def main() -> int:
    args = sys.argv[1:]
    if len(args) < 3 or args[0] != "--improc-env":
        print("usage: main.py --improc-env <environment folder> <root folder> [<root folder> ...]", file=sys.stderr)
        return 2
    if any(a.startswith("${user_config.") for a in args):
        print("improc-mcp: not started: a setting of the extension is not filled in", file=sys.stderr)
        return 2
    without_bundle_environment()
    from improc_mcp.server import main as serve
    argv = ["--python", improc_python(args[1])]
    for folder in args[2:]:
        argv += ["--root", folder]
    return serve(argv)


if __name__ == "__main__":
    sys.exit(main())
