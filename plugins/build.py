#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""
Bring plugins/improc up to the server in src/improc_mcp, or check that it is.

    python plugins/build.py            copy the server, LICENSE and NOTICE into the plugin, then check
    python plugins/build.py --check    check only; exit code 1 and one line per difference

Why there is a copy: people who install a plugin from a directory get only the folder of the plugin, so all that it runs
must be inside it and committed. Run this after every change of the server, and commit what it changes. The same check is
a test (tests/test_plugin.py). It needs Python 3.11 or later and nothing else. After a change of the dependencies run
`uv lock` in plugins/improc as well; `uv lock --check` there says whether that is needed.
"""
from __future__ import annotations

import json
import pathlib
import re
import shutil
import sys
import tomllib

TOP = pathlib.Path(__file__).resolve().parent.parent
PLUGIN = TOP / "plugins" / "improc"
SERVER = TOP / "src" / "improc_mcp"


def pairs():
    """(original, copy) of every file that is copied."""
    for name in ("LICENSE", "NOTICE"):
        yield TOP / name, PLUGIN / name
    for source in sorted(SERVER.glob("*.py")):
        yield source, PLUGIN / "improc_mcp" / source.name


def differences() -> list[str]:
    out = [f"{copy.relative_to(TOP).as_posix()} is not the copy of {source.relative_to(TOP).as_posix()}"
           for source, copy in pairs() if not copy.is_file() or copy.read_bytes() != source.read_bytes()]
    known = {copy.name for _, copy in pairs()}
    out += [f"plugins/improc/improc_mcp/{f.name} is not a file of the server"
            for f in (PLUGIN / "improc_mcp").glob("*.py") if f.name not in known]
    version = re.search(r'__version__ = "([^"]+)"', (SERVER / "__init__.py").read_text("utf8")).group(1)
    bundle = tomllib.loads((PLUGIN / "pyproject.toml").read_text("utf8"))["project"]
    server = tomllib.loads((TOP / "pyproject.toml").read_text("utf8"))["project"]
    versions = {name: json.loads((TOP / name).read_text("utf8"))["version"] for name in (
        "plugins/improc/.claude-plugin/plugin.json", "plugins/improc/plugin.json", "gemini-extension.json")}
    versions["plugins/improc/pyproject.toml"] = bundle["version"]
    out += [f"{name} has version {v}, the server {version}" for name, v in versions.items() if v != version]
    if sorted(bundle["dependencies"]) != sorted(server["dependencies"]):
        out.append("the dependencies of plugins/improc/pyproject.toml and pyproject.toml differ")
    return out


def main(argv: list[str]) -> int:
    if argv not in ([], ["--check"]):
        print(__doc__, file=sys.stderr)
        return 2
    if not argv:
        shutil.rmtree(PLUGIN / "improc_mcp", ignore_errors=True)
        (PLUGIN / "improc_mcp").mkdir()
        for source, copy in pairs():
            shutil.copyfile(source, copy)
    found = differences()
    print("\n".join(found) or "plugins/improc is the server of src/improc_mcp")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
