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

1. **ImProc 1.4.1 with its conda environment**, which holds Java and Bio-Formats, as the
   [install page](https://github.com/PerovichLabs/ImProc_MCP#install) says. `improc-mcp` itself need not be installed there.
   Do not convert images with an earlier version: it converts some images wrongly and still gives them the status `ok`. With
   one, `improc_environment` answers `"ok": false` and says why.
2. **[uv](https://docs.astral.sh/uv/)**, and a Python from 3.11 to 3.14 that uv can find. `uv python install 3.12` gets one.

Windows and Linux are tested by the continuous integration of the repository. macOS is not tested.

## Install from this repository

| Client | Command |
|---|---|
| Claude Code | `/plugin install improc --marketplace PerovichLabs/ImProc_MCP` |
| Codex | `codex plugin marketplace add PerovichLabs/ImProc_MCP`, then `codex plugin add improc@perovichlabs` |
| Gemini CLI | `gemini extensions install https://github.com/PerovichLabs/ImProc_MCP` |

## Settings

| Setting | Example on Windows | Example on Linux |
|---|---|---|
| ImProc environment folder | `C:\Users\you\miniforge3\envs\lmproc` | `/home/you/miniforge3/envs/lmproc` |
| Folders ImProc may read and write | `D:\microscopy;E:\archive` | `/data/microscopy:/data/archive` |

The results need a folder that does not lie inside the folder with the source images: name a second folder for them, or give
images and results a subfolder each in one folder.

- **Claude Code:** `/plugin configure improc@perovichlabs`, or `/config`.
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
  are fixed in `uv.lock`), then ImProc's Python, Java and `git` through ImProc, and on Windows `powershell.exe`
  and `taskkill` for jobs that go on after the client is closed or are cancelled.
- It reads and writes in the folders you name. ImProc opens source files for reading only. A new run can replace earlier
  outputs; ImProc moves those into folders `_superseded`.
- The server makes no network connection. No tool returns an image. The answers hold file names, full paths, metadata, log
  lines and tables, and go to your AI client:
  [privacy policy](https://github.com/PerovichLabs/ImProc_MCP/blob/HEAD/PRIVACY.md),
  [security](https://github.com/PerovichLabs/ImProc_MCP/blob/HEAD/SECURITY.md).

A chat in a web browser or on a phone cannot use it, because it cannot start a program on your computer.

## Help

[README of the server](https://github.com/PerovichLabs/ImProc_MCP#readme),
[issues](https://github.com/PerovichLabs/ImProc_MCP/issues).

## Citation

If you use the plugin in published work, please cite ImProc, with the version that you used, and name this server and its version
as the way ImProc was run:

> Perovich, R. J. (2026). *ImProc: checked, repeatable processing of light- and electron-microscopy image data* (Version 1.4.1)
> [Computer software]. Zenodo. https://doi.org/10.5281/zenodo.24947971

[NOTICE](NOTICE) has the author's requests in full. They are requests, not conditions of the licence.

Apache-2.0. Not connected with Anthropic, OpenAI or Google.
