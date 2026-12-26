# ImProc plugin

Convert microscope vendor files to verified OME-TIFF from a conversation, on your own computer. The plugin starts the
[ImProc MCP server](https://github.com/PerovichLabs/ImProc_MCP), which runs
[ImProc](https://github.com/reillyperovich/ImProc) through its documented command line and reads the records it writes.

ImProc reads `.vsi`, `.lif`, `.oif`, `.oib`, `.oir`, `.czi`, `.nd2`, `.lsm` and `.ims` files, writes OME-TIFF, reads every
written file back to check it, and records what was done. A series counts as converted only when its record says that the
check passed.

By [Reilly Perovich](https://orcid.org/0009-0002-2767-9060).

## What you need first

The plugin does not contain ImProc. On the computer with the images, install:

1. **ImProc 1.3.1 or 1.4.0 with its conda environment**, which holds Java and Bio-Formats, as the
   [install page](https://github.com/PerovichLabs/ImProc_MCP#install) says. `improc-mcp` itself need not be installed there.
2. **[uv](https://docs.astral.sh/uv/)**, and a Python from 3.11 to 3.14 that uv can find. `uv python install 3.12` gets one.

Windows and Linux are tested by the continuous integration of the repository. macOS is not tested.

## Settings

| Setting | Example on Windows | Example on Linux |
|---|---|---|
| ImProc environment folder | `C:\Users\you\miniforge3\envs\lmproc` | `/home/you/miniforge3/envs/lmproc` |
| Folders ImProc may read and write | `D:\microscopy;E:\archive` | `/data/microscopy:/data/archive` |

- **Claude Code:** `/plugin configure improc@<marketplace>`, or `/config`.
- **Gemini CLI:** asked for at the installation; later `gemini extensions config improc`.
- **Claude Cowork and Codex** have no settings for a plugin. Write them into the file `.improc-mcp/plugin.json` in your home
  folder (on Windows `C:\Users\you\.improc-mcp\plugin.json`), with every backslash twice:

```json
{
  "environment": "C:\\Users\\you\\miniforge3\\envs\\lmproc",
  "folders": ["D:\\microscopy", "E:\\archive"]
}
```

Restart the client, then ask: "Call improc_environment and tell me whether anything is missing." While something is missing,
this is the only tool, and it says what to set.

## Three things to ask

- "Check the files in `D:\microscopy\2026-12-01` for being complete, and name those that are cut short."
- "Make a configuration for `D:\microscopy\2026-12-01` with the results in `D:\microscopy\converted`, time zone
  America/Vancouver. Catalogue it and tell me what would be converted and what is left out."
- "Convert it, and tell me how many series were verified, which failed and why."

## What it runs, reads and sends

- It starts `uv`, which downloads the Python packages of the server from pypi.org at the first start (versions and checksums
  are fixed in `uv.lock`), then ImProc's Python, Java through ImProc, and on Windows `powershell.exe` and `taskkill` for jobs
  that go on after the client is closed or are cancelled.
- It reads and writes in the folders you name. ImProc opens source files for reading only. A new run can replace earlier
  outputs; ImProc moves those into folders `_superseded`.
- The server makes no network connection. No tool returns an image. The answers hold file names, full paths, metadata, log
  lines and tables, and go to your AI client:
  [privacy policy](https://github.com/PerovichLabs/ImProc_MCP/blob/HEAD/PRIVACY.md),
  [security](https://github.com/PerovichLabs/ImProc_MCP/blob/HEAD/SECURITY.md).

A chat in a web browser or on a phone cannot use it, because it cannot start a program on your computer.

## Help

[README of the server](https://github.com/PerovichLabs/ImProc_MCP#readme),
[issues](https://github.com/PerovichLabs/ImProc_MCP/issues). For publications, please cite ImProc:
[doi:10.5281/zenodo.24947971](https://doi.org/10.5281/zenodo.24947971).

Apache-2.0. Not connected with Anthropic, OpenAI or Google.
