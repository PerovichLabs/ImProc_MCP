# Security

## Report a problem

Please report a security problem privately: on GitHub, open the tab *Security* of this repository and choose
*Report a vulnerability*
([direct link](https://github.com/PerovichLabs/ImProc_MCP/security/advisories/new)). Do not open a public issue.
Leave out image files, names and unpublished details. The latest release is the one that gets fixes.

## What this server is

A program that you start on your own computer, with your own rights. A model that is connected to it can call its
tools, and the tools start ImProc. It is not a sandbox: it limits which folders the tools are pointed at, and it
does not protect you from other programs or from other tools that the same client offers.

## What it reads

- The folders you name with `--root`, and what is below them.
- The configuration file that a tool call names. It must lie in a root, and so must the folders it names. Three
  settings of ImProc name something that is only read and that the server does not check: the files `analysis_config` and
  `render.scale_bar.font_path`, and the folders of `analysis.flim.ptu.search_dirs` (FLIM exports in PTU format). A folder
  for outputs that is set in the `analysis_config` file is not used: the server accepts such a configuration only when it
  sets `analysis.output_root` itself.
- Links. A path that is given to a tool is checked after links are resolved, and refused if it leads out of the
  roots. A link **inside** a source folder is a different case: ImProc follows a link to a file when it lists the
  folder. Do not keep links to private files in a folder that you give as a source.

## What it writes

- A new configuration file, where a tool call says, inside a root. An existing file is never overwritten.
- What ImProc writes: the outputs in `output_root`, the records and tables in `work_dir`, `sessions.csv` in
  `config_dir`. A run can replace earlier outputs of the same series, also with `force`; ImProc moves the earlier
  ones into folders `_superseded` and does not delete them.
- The record of `improc_verify_series`, in the folder that the call names as `out`, inside a root.
- While a command runs, a small lock file in `work_dir` (`.improc_mcp_job.lock.tmp`), which is removed at its end.
- A random installation number, which ImProc makes once and keeps in your user configuration folder. ImProc writes it
  into its records (`python -m improc provenance --reset` makes a new one).
- Its own job records (the version of this server, command, paths, console text, on Windows also the `PATH` that the
  command was given) in `--state-dir`,
  by default `~/.improc-mcp/jobs`. This folder lies outside the roots. It is never emptied by the server; you can delete the folders of old jobs.

ImProc opens source files for reading only, and it refuses an `output_root` that lies inside a source folder. If the
source files are the only copy, make their folder read-only as well.

## What it starts

- ImProc, as `python -m lmproc ...` and `python -m improc ...`, with the Python named by `--python`. For vendor files
  ImProc starts Java with Bio-Formats inside its own process.
- The same Python with one of a few fixed questions: whether ImProc is there and in which version, whether it knows the time
  zone, whether its NumPy can calculate; and a small program of this server that watches each command and records its exit code.
- On Windows, `powershell.exe`, to start a job through Windows Management Instrumentation when the client would
  otherwise end it (see "Jobs" in the README), and `taskkill` to cancel a job.
- `git`, by ImProc, to write its own commit into the records.
- Nothing else. No tool takes a command line, a program name or Python code.

## Network

The server opens no port and makes no connection. It speaks with the client over standard input and output. Of
ImProc's commands, two use the network, and this server starts neither of them.

## What the model gets to see

This is the point to think about before you use it with unpublished work. The answers of the tools go to the client,
and from there to the company that runs the model, under the terms you have with it. The answers hold:

- full paths, with the names of folders and files, and often your user name;
- the text that microscopes write into their files, such as the names of images, channels and objectives, sizes and dates;
- the last lines of ImProc's console and log, and the tables you ask for.

No tool returns an image or its pixels; the tables can hold measurements made from them. If names alone are
confidential, use the server with a model that runs on your own computer, or run ImProc without it.

Text in a file name or in the metadata of an image can be written to look like an instruction to the model. Keep the
question of your client before each call of `improc_convert`, `improc_new_config`, `improc_verify_series` and
`improc_cancel_job` switched on for files that come from people you do not know. The other tools change no image and no
output.

By Reilly Perovich, https://orcid.org/0009-0002-2767-9060
