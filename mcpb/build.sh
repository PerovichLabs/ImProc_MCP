#!/usr/bin/env bash
# Build dist/improc-mcp-<version>.mcpb from mcpb/ and src/improc_mcp. Needs node (npx), uv, python3 (3.11 or later) and
# sha256sum. mcpb pack writes the time of the build into the archive, so every build has another SHA-256: publish the
# SHA-256 of the very file that is uploaded.
set -euo pipefail
cd "$(dirname "$0")/.."
uv lock --check --directory mcpb
python3 - <<'P'
import json, pathlib, re, sys, tomllib
version = re.search(r'__version__ = "([^"]+)"', pathlib.Path("src/improc_mcp/__init__.py").read_text("utf8")).group(1)
manifest = json.loads(pathlib.Path("mcpb/manifest.json").read_text("utf8"))
bundle = tomllib.loads(pathlib.Path("mcpb/pyproject.toml").read_text("utf8"))["project"]
server = tomllib.loads(pathlib.Path("pyproject.toml").read_text("utf8"))["project"]
tools = re.findall(r"async def (improc_\w+)\(", pathlib.Path("src/improc_mcp/server.py").read_text("utf8"))
wrong = []
if not manifest["version"] == bundle["version"] == version:
    wrong.append(f"versions differ: server {version}, manifest {manifest['version']}, bundle {bundle['version']}")
if sorted(bundle["dependencies"]) != sorted(server["dependencies"]):
    wrong.append("dependencies of mcpb/pyproject.toml and pyproject.toml differ")
if sorted(t["name"] for t in manifest["tools"]) != sorted(tools):
    wrong.append("the tools of the manifest are not the tools of server.py")
if wrong:
    sys.exit("\n".join(wrong))
P
version=$(python3 -c 'import json; print(json.load(open("mcpb/manifest.json"))["version"])')
stage=$(mktemp -d)
trap 'rm -rf "$stage"' EXIT
cp -R mcpb/. "$stage/"
rm "$stage/build.sh"
mkdir -p "$stage/server/improc_mcp" dist
cp src/improc_mcp/*.py "$stage/server/improc_mcp/"
cp LICENSE NOTICE "$stage/"
npx --yes @anthropic-ai/mcpb@2.1.2 pack "$stage" "dist/improc-mcp-$version.mcpb"
(cd dist && sha256sum "improc-mcp-$version.mcpb")
