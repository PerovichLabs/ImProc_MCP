# Privacy policy of the ImProc MCP server

This policy is for `improc-mcp`, the ImProc plugin and the ImProc extensions made from this repository. It was last changed
on 27 December 2026 and describes version 0.1.0. ImProc and this server are made by Reilly Perovich
([ORCID 0009-0002-2767-9060](https://orcid.org/0009-0002-2767-9060)).

## In short

The server runs on your own computer. Its maker receives nothing from it: there is no account, no telemetry, no
advertising and no server of ours that it could talk to. What a tool answers goes to the AI client that you connected, and
from there to the company that runs the model.

## What is used, and why

| Data | Why | Where it goes |
|---|---|---|
| Microscope files and results in the folders you name | to check, catalogue and convert them, and to check the results | read on your computer; results are written there. No tool returns an image or its pixels |
| File and folder names, full paths (often with your user name), metadata that the microscope wrote into the files (names of images, channels and objectives, sizes, dates), log lines and tables, which can hold measurements | they are the answers of the tools | to your AI client, only when a tool is called |
| Your settings: the folder of the ImProc environment and the folders that may be used | to find ImProc and to refuse every other path | kept by your client, or by you in `.improc-mcp/plugin.json` in your home folder |
| Job records: command, paths, console text, on Windows also the `PATH` that the command was given (a list of program folders) | to find a long conversion again after the client was closed | `.improc-mcp/jobs` in your home folder |
| A random installation number that ImProc makes once | it is written into ImProc's records, so that a result can be traced to the installation that made it | your user configuration folder and the records; it is not sent |

The server does not read your chat, your client's memory or files outside the folders you name, apart from what
[SECURITY.md](SECURITY.md) lists.

## Other companies

- **The AI client and model you use** (for example Claude, ChatGPT or Gemini) receive the answers of the tools under their
  own terms and privacy policy. If names alone are confidential, use a model that runs on your own computer, or run ImProc
  without this server.
- **Python's package index (pypi.org, files.pythonhosted.org).** The plugin and the extensions have `uv` download the
  packages of the server from there at the first start, and again when they are no longer stored. The index sees a normal
  download, with your internet address, and nothing about your images. The extension for Claude Desktop can also have `uv`
  download Python from github.com.
- **GitHub**, when you install from this repository or open an issue. Please leave image files, unpublished details and names
  out of an issue: it is public.

The server itself makes no network connection.

## How long it is kept, and how to delete it

Nothing is kept by the maker of the server. On your computer, job records stay until you delete the folder
`.improc-mcp/jobs`; settings stay until you remove the plugin or the settings file; results stay until you delete them.
`python -m improc provenance --reset` makes a new installation number. What your AI client keeps is set there.

## Children, health data

The server is made for research images and is not meant for people under 18. It is not a medical device. Do not use it with
images that can be traced to a patient unless your institution allows that for the AI client you use.

## Changes and questions

A change of this policy is a change of this file, and its history is public in this repository. Questions:
[issues](https://github.com/PerovichLabs/ImProc_MCP/issues). Security problems: see [SECURITY.md](SECURITY.md).
