# ImProc_MCP

<!-- mcp-name: io.github.PerovichLabs/improc-mcp -->

> **Version 0.1.1 is not released yet.** It is not on PyPI, and the tag `v0.1.1` that links and commands on this page name does
> not exist yet. Until then install 0.1.0 as [its own page](https://pypi.org/project/improc-mcp/0.1.0/) says.

A [Model Context Protocol](https://modelcontextprotocol.io) server for
[ImProc](https://github.com/reillyperovich/ImProc) 1.4.2. It lets an MCP client catalogue microscope
vendor files, convert them to verified OME-TIFF, check the outputs and read the records of a run.

The server does not convert anything itself. It runs ImProc's documented command line in a subprocess
(`python -m lmproc ...`, `python -m improc verify ...`), so the outputs and records are exactly those of the ImProc version you use.
What the server reports comes from ImProc's exit code and from the records ImProc wrote:

- `ok` is true only when ImProc ended with exit code 0. The exit code is always returned as it was.
- A series counts as converted only when its `<base>.conversion.json` has status `ok`. A file on disk without
  that record is reported as `NO_RECORD`, not as converted.
- A job that was cancelled, or that ended without an exit code, is reported as `cancelled` or `lost`.

The server runs on the computer that holds the images, and its tools accept only paths inside the folders you name.
Their answers (file names, metadata, log lines and tables, which can hold measurements; no pixels) go to the client
and to the model behind it:
[SECURITY.md](https://github.com/PerovichLabs/ImProc_MCP/blob/v0.1.1/SECURITY.md) says what is read, written, started and
shown, and is worth reading before it is used with unpublished work.

By [Reilly Perovich](https://orcid.org/0009-0002-2767-9060). If you use it in published work, please cite ImProc: see
[Citation](#citation).

## Install

Vendor-file conversion needs Java and the Bio-Formats jar, which pip cannot install. Install ImProc 1.4.2 the
way its own `docs/INSTALL.md` describes (a clone at the tag `v1.4.2`, its conda environment, an editable
install), and put this server into the same environment:

```bat
git clone --branch v1.4.2 --depth 1 https://github.com/reillyperovich/ImProc.git
cd ImProc
conda env create -f environment-lmproc.yml
conda activate lmproc
python -m pip install --no-deps -e .
cd ..

python -m pip install improc-mcp==0.1.1
```

`--no-deps` keeps the package versions that conda pinned. Keep the ImProc folder: the environment runs ImProc
from it. Because that folder is a git clone, ImProc writes its commit into `run.log` and into every conversion
record.

With micromamba instead of conda, no environment needs to be activated:

```bat
git clone --branch v1.4.2 --depth 1 https://github.com/reillyperovich/ImProc.git
micromamba create -p <prefix> -f ImProc\environment-lmproc.yml
micromamba run -p <prefix> python -m pip install --no-deps -e ImProc
micromamba run -p <prefix> python -m pip install improc-mcp==0.1.1
```

On Linux write `ImProc/environment-lmproc.yml`, with a forward slash.

`<prefix>` is the folder the environment is made in. The server is then `<prefix>\Scripts\improc-mcp.exe`
(`<prefix>/bin/improc-mcp` on Linux), and the commands below are run as `micromamba run -p <prefix> ...`.

**Earlier versions of ImProc.** Do not convert images with a version before 1.4.1: it converts some images wrongly and still gives
them the status `ok`. They have a wrong pixel size and scale bar, for example PALM images in Zeiss `.czi` files, wrong pixels, for
example some tile scans in Leica `.lif` files, or a wrong time and sometimes a wrong date, as Zeiss `.lsm` images (the
`KNOWN_ISSUES.md` of ImProc 1.4.2 names the cases). The server was tested with ImProc 1.3.1 and 1.4.0 too and refuses neither, but
it names the fault each time: `improc_environment` answers `ok: false` with the reason under `problems`, and the answer about every
run that such a version made holds `improc_version_problem` and `plain_success: false`. The answers of the three checks
(`improc_verify_output`, `improc_verify_series`, `improc_qa`) do not name the version, and with such a version all three can end
with exit code 0 for such an image.

The server was also tested with ImProc 1.4.1. From undamaged files it gives images with the same pixels, pixel sizes and scale bars as
1.4.2, and a run with it can be a plain success. It misses one kind of damage that 1.4.2 finds: from a `.czi` or `.lsm` that lost some
bytes among its pixels it can make an image with shifted pixels and the status `ok`. `improc_environment` says so and answers
`ok: false`, because this server is for 1.4.2, and the answer about a run with 1.4.1 holds the same as `improc_version_note`. The environment of 1.4.1 fits 1.4.2 too; what changes for outputs of 1.4.1 is in the
entries 160 to 169, 210 and 211 of ImProc's [docs/UPGRADING.md](https://github.com/reillyperovich/ImProc/blob/v1.4.2/docs/UPGRADING.md).

To install ImProc 1.4.2 beside an earlier version that you keep, give the new clone a folder of its own and the new
environment another name:

```bat
git clone --branch v1.4.2 --depth 1 https://github.com/reillyperovich/ImProc.git ImProc-1.4.2
cd ImProc-1.4.2
conda env create -n lmproc-1.4.2 -f environment-lmproc.yml
conda activate lmproc-1.4.2
```

then the two `pip` lines as above (with micromamba: the `git clone` line of this block, another `<prefix>`, and `ImProc-1.4.2`
in place of `ImProc` in the two lines after it).
The paths in the configuration of the client change with it. `improc_environment` must then say `improc_version` 1.4.2. Before
you use it on outputs that an earlier version made, read [After an upgrade of ImProc](#after-an-upgrade-of-improc).

The clone at the tag is the route to use for work whose records must name the code that made them. ImProc 1.4.2 is also
on PyPI as `improc-microscopy==1.4.2`, the same code as the tag:
`python -m pip install --no-deps improc-microscopy==1.4.2` in the environment installs it without a clone (the file
`requirements-improc.txt` of this repository names the same version, for `pip install --no-deps -r`). ImProc then cannot
tell its commit: `run.log` reads `lmproc 1.4.2 git None` and the conversion records hold no commit (the version, 1.4.2,
is still recorded). Use this only where that is acceptable. The conda environment is needed either way, and its file
`environment-lmproc.yml` comes from the ImProc repository at the tag.

Each version needs an environment made from its own `environment-lmproc.yml`; that of ImProc 1.3.1 lacks the package `h5py`.

ImProc reads its commit with `git`, so `git` must be found on the `PATH` the server is started with.

Check the installation:

```bat
improc-mcp --version
python -m lmproc --help
```

With ImProc installed by pip only, without the conda environment, the server starts and the tools that need no
Java work (`improc_check_sources`, `improc_verify_output`, `improc_read_records`, the job tools); a catalogue or
conversion then ends with ImProc's exit code 2. `improc_environment` says which of Java and Bio-Formats is missing.

### The server in an environment of its own

The server may also run in another Python environment than ImProc, which is what a client does that installs it
from an MCP registry: it runs `uvx improc-mcp@0.1.1 --root FOLDER` (`uvx` comes with
[uv](https://docs.astral.sh/uv/)). This does not install ImProc, Java or Bio-Formats. Make ImProc's conda
environment first, as above, and give the full path of its Python in `IMPROC_MCP_PYTHON`:

```json
{
  "mcpServers": {
    "improc": {
      "command": "uvx",
      "args": ["improc-mcp@0.1.1", "--root", "D:\\microscopy"],
      "env": { "IMPROC_MCP_PYTHON": "C:\\miniforge3\\envs\\lmproc\\python.exe" }
    }
  }
}
```

Without ImProc every tool that would run it answers that it is not installed; no file is reported as checked. If a
check starts and stops before its end, by an error of Python or from outside, its exit code can be 1 too, the code of a
file that fails the check: when the line is missing with which ImProc gives the result, the answer says that this is not
a result. (`improc_verify_series` is different: ImProc can end it with such an error when the OME-TIFF is damaged or cut
short, so the answer then says "not verified" and why.) This arrangement was tested on Linux only.

### Claude Desktop extension (experimental)

`improc-mcp-<version>.mcpb` on the page of the [release](https://github.com/PerovichLabs/ImProc_MCP/releases) installs
this server in Claude Desktop without editing a configuration file. It is for Windows and Linux. It was tried in Claude
Desktop on one Windows workstation, with three runs; on Linux it was tested with the MCP Python SDK client only.

The extension does not contain ImProc: install ImProc with its conda environment first (see
[Install](#install)). `improc-mcp` itself need not be installed in that environment.

1. Download the `.mcpb` file.
2. In Claude Desktop open Settings, Desktop app, and select Manage next to Extensions (if your Settings menu has an
   Extensions row, select that row instead). Drag the file onto the page, or use Advanced settings, Install Extension.
   Select Install, then confirm.
3. Fill in two settings: the folder of the ImProc environment (for example `C:\Users\you\miniforge3\envs\lmproc`) and
   the folders the server may read and write: the one with your images, and a separate one for the results.
4. **Look whether the extension is switched on, and switch it on if it is not.** On the workstation where it was tested
   it was off after each of three installations. While it is off, Claude only says that it has no such tool.
5. Ask Claude to call `improc_environment`: the answer must hold `"ok": true`.

Installing it needs an internet connection, and a later start can need it too: the Python packages of the server come
from pypi.org and, if needed, Python from github.com. On a computer without internet use the configuration file below.

The extension is not signed and not reviewed by Anthropic. If your Team or Enterprise organization limits extensions to
a list, an Owner must add the file to that list first. It does not update itself: install the new file for a new version.

## Start

```bat
improc-mcp --root D:\microscopy --root E:\archive
```

Your client runs this line for you (see [Client configuration](#client-configuration)). Typed in a terminal, it prints nothing
and waits for a client.

Every folder must exist, otherwise the server does not start. ImProc writes no results into a folder of source images, so the
results need a folder that does not lie inside it: a second `--root`, or a subfolder each for the images and the results in
one root. No source folder may lie inside `output_root` either: ImProc leaves out the subfolders of such a source folder.

| Option | Environment variable | Meaning |
|---|---|---|
| `--root FOLDER` (repeatable) | `IMPROC_MCP_ROOTS` (separated by `;` on Windows, `:` elsewhere) | Folders the server may use. At least one is required. |
| `--state-dir FOLDER` | `IMPROC_MCP_STATE_DIR` | Where the server keeps its job records, best on a local disk. Default `~/.improc-mcp/jobs`. |
| `--python PATH` | `IMPROC_MCP_PYTHON` | The Python that has ImProc. Default: the Python that runs the server. |

Every path given to a tool must be absolute and lie inside a root. The check is made after links, junctions and
mapped drive letters are resolved, so a link that leads out of a root is refused. What the server writes into a
configuration and shows in its answers is the path as it was given (made absolute and normalized): a mapped drive
letter stays a drive letter. On Windows the prefix `\\?\` (and `\\?\UNC\`) is accepted and removed. The paths inside a
configuration file (`sources`, `output_root`, `work_dir`, `config_dir`) are checked the same way before ImProc is
started. Three settings name something that ImProc only reads and that is not checked: the files `analysis_config` and
`render.scale_bar.font_path`, and the folders of `analysis.flim.ptu.search_dirs` (FLIM exports in PTU format). The file
named by `analysis_config` can itself name a folder for the outputs of the analysis, so a configuration with
`analysis_config` is accepted only when it has a line `output_root` of its own under `analysis`, which ImProc then uses
(`output_root: null` stands for the session folders).

### Client configuration

The client starts the environment's `improc-mcp` by its full path; nothing is activated. In the examples,
replace the path of the program and the roots by those on your computer.
[docs/CLIENTS.md](https://github.com/PerovichLabs/ImProc_MCP/blob/v0.1.1/docs/CLIENTS.md) has the steps for Claude Desktop,
Claude Code, VS Code with GitHub Copilot, Copilot CLI, Cursor, Codex and Gemini CLI, and says which of them were tried.

**Claude Desktop.** Open Settings, Developer, Edit Config, or edit the file `claude_desktop_config.json`
(`%APPDATA%\Claude\` on Windows, `~/Library/Application Support/Claude/` on macOS), and close and start Claude
Desktop again:

```json
{
  "mcpServers": {
    "improc": {
      "command": "C:\\miniforge3\\envs\\lmproc\\Scripts\\improc-mcp.exe",
      "args": ["--root", "D:\\microscopy", "--root", "E:\\archive"]
    }
  }
}
```

Backslashes are doubled in JSON. On Linux and macOS the command is `<conda>/envs/lmproc/bin/improc-mcp`; for an
environment made with `-p <prefix>` it is `<prefix>\Scripts\improc-mcp.exe` or `<prefix>/bin/improc-mcp`.
Other clients that read a `mcpServers` block take the same entry.

**Any stdio client.** The server speaks MCP over standard input and output and opens no network port, so a
client needs only the command and its arguments. With the MCP Python SDK:

```python
import anyio
from mcp import ClientSession, StdioServerParameters, stdio_client

server = StdioServerParameters(
    command=r"C:\miniforge3\envs\lmproc\Scripts\improc-mcp.exe",
    args=["--root", r"D:\microscopy", "--state-dir", r"D:\microscopy\_improc_mcp_jobs"],
)

async def main():
    async with stdio_client(server) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            result = await session.call_tool("improc_environment", {})
            print(result.content[0].text)

anyio.run(main)
```

The same command line works in the MCP Inspector
(`npx @modelcontextprotocol/inspector C:\miniforge3\envs\lmproc\Scripts\improc-mcp.exe --root D:\microscopy`).
The continuous integration of this repository starts the server in this way, with the SDK client and without an
activated environment.

A client starts this program by its path. The environment is not activated, and a client built on the MCP SDK passes on only a few
environment variables (on Windows among them `PATH`, `TEMP`, `USERPROFILE`, `APPDATA` and `SYSTEMROOT`), not the ones of the shell
you work in. This is enough: ImProc looks for Java and the Bio-Formats jar inside the environment its Python belongs to, not in the
activated one. On Windows the calculations with matrices, which the step `analyse` needs for its fits and figures, need the folders
of the conda environment on the `PATH` too, and before all others; without them the process crashes. The server therefore starts
every command of ImProc with the `PATH` that the activation of its environment would give, and `improc_environment` tries a small
calculation in the same way. Whatever else must be set (`IMPROC_MCP_ROOTS`, `IMPROC_MCP_STATE_DIR`, ImProc's `LMPROC_BF_JAR` and
`LMPROC_JVM`) goes into the `env` block of the client's configuration, next to `command` and `args`. Call `improc_environment` once
from the client: it reports what the server finds when started that way.

## Tools

| Tool | What it does | ImProc command |
|---|---|---|
| `improc_environment` | Versions, roots, whether Java and Bio-Formats are found, whether NumPy can calculate, and which formats ImProc cannot decode a second time | (lookup and one small calculation, Java is not started) |
| `improc_new_config` | Writes a run configuration from ImProc's template; never overwrites | `python -m improc templates lmproc` |
| `improc_catalog` | Lists files and series and what a conversion would do; converts nothing | `python -m lmproc --config ... --steps catalog` |
| `improc_convert` | Starts a run of the given steps in the background, by default `catalog,convert` (`steps`, `jobs`, `match`, `match_base`, `limit`, `force`) | `python -m lmproc --config ... --steps ... [--jobs N]` |
| `improc_check_sources` | Checks vendor files for being complete (cut short, ends in zeros, not closed); reads only, no Java (`paths`, `counts`) | `python -m lmproc.tools.check_sources <folder> [--counts]` |
| `improc_verify_output` | Hashes every listed file of an output folder against its manifests; no Java (`include_superseded`) | `python -m improc verify <folder> [--include-superseded]` |
| `improc_verify_series` | Checks one OME-TIFF against one series of a vendor file | `python -m lmproc verify --source ... --series n --ome-tiff ... --out ...` |
| `improc_qa` | ImProc's check that every series in scope was converted and analysed, after a run of `catalog,convert,render,analyse` | `python -m lmproc.tools.qa_full_run` |
| `improc_job_status` | State of a job now, with the last lines of the console and of `run.log` | |
| `improc_job_result` | Waits a short time for a job to end, then returns state, exit code and series counts | |
| `improc_list_jobs` | Jobs known to the server, newest first, 50 at most | |
| `improc_cancel_job` | Stops a running job | |
| `improc_read_records` | Reads `summary.json`, `conversion_log.csv`, a `<base>.conversion.json`, `catalog_files.csv`, `catalog_series.csv`, `source_checks.csv`, `earlier_images.csv`, `run.log`, `run_config.used.yaml`, report tables; lists the failed outputs (`tif/_failed/`), the replaced files (`_superseded/`) and the lines of `run.log` that hold a text | |

### Jobs

A conversion takes minutes to hours, so no tool call waits for it. A tool that starts ImProc returns a job after
`wait_seconds` at the latest (default 20, at most 50) with state `running`, or earlier with the result. Ask again
with `improc_job_status` or `improc_job_result`.

- A job runs in its own process and goes on when the client or the server is closed. After a restart the server
  finds it again (`improc_list_jobs`).
- On Windows this takes a step of its own, because a client may put the server into a Job Object that ends
  every process in it when the client closes (clients built on the MCP Python SDK do). The server starts the job
  with a request to leave the Job Object and checks that it has left; if it has not, it starts the job through
  Windows Management Instrumentation (`Win32_Process.Create`, called with `powershell.exe`), which is outside
  the client's Job Object. A job records under `start` whether it `goes_on_without_the_client`, and the `method` of the
  start: `breakaway`, `wmi` or `child` (`session` on Linux and macOS). `child` means that neither way worked: the job is
  then an ordinary child process, ends when the client closes, and says so under `start.warning`. What failed before the
  `method` that was used stands in `start.tried_before_and_not_used`; it is no statement about the job. The answer about
  a job that has ended gives only the method, what was tried before it and, for a `lost` job, the warning.
- Only one job at a time may use a `work_dir`. While a command runs, the process that runs it holds a lock on
  `.improc_mcp_job.lock.tmp` in the `work_dir`, so a second start is refused also when the first job is shown
  as `lost` but its command still runs. `improc_qa` is refused in the same way while a run is going on. A run of ImProc
  started by hand, without this server, is not seen. On Windows the lock ends with the process that watches the
  command, on Linux and macOS with the command itself.
- States: `running`, `finished` (with ImProc's exit code), `cancelled`, `lost` (ended without an exit code, for
  example because the computer was shut down; treat it as failed). A job is `lost` when the process that
  watches its command has not reported for 30 s, or has not reported at all 300 s after the start (a first
  start on Windows can take a minute). Before its first report a job is shown as `running` with a `note` that says so: a
  job that ended in that time, for example one with `start.method` `child` whose client was closed at once, cannot be told
  from a slow start until the 300 s are over. If the lock shows that the command still runs, the answer (also of
  `improc_list_jobs`) has `command_still_runs: true`, and `improc_cancel_job` can still stop it.
- A run that is started again skips the series ImProc already verified, as ImProc does. After a run with `force` that
  was stopped, only another run with `force` replaces the series it did not reach: they still have their earlier,
  verified output.

### Counts of a run

The answer about a catalogue or conversion counts the series by the status of their records, under `series`:

- **While a conversion runs**, `verified_ok`, `not_verified` and `by_status` hold only the records written since it
  started. `records_of_earlier_runs` holds the older ones, `no_record_yet` the number of series without a record, and
  `waiting_output_moved_aside` the number of series whose earlier output ImProc has moved aside and not yet replaced
  (they are not failures). The times in the records are whole seconds; for a record begun in the second in which the
  job started, the time of its file decides. The answer about a job of `improc_catalog` counts every record.
- **When it has ended**, they hold every series of the catalogue, also those converted by an earlier run, and
  `records_written_by_this_job` says how many records are new.
- **After a later run on the same `work_dir`** the records of both are the same files. The answer about the earlier job
  then holds `later_run`, its counts are those of now, and the `plain_success` of a job with exit code 0 is `null` (not
  known any more). It is `false` when an ImProc before 1.4.1 made the run, when the job's own console output holds a warning
  that counts, or when its own catalogue left images out and no later run has made a new one. Its exit code and its lines of
  the console and of `run.log` stay its own; when no line of `run.log` is known to be of the job, because the file was removed
  or replaced since, `run_log_note` says so. A later job that ran nothing does not count.
- When the console output or `run.log` cannot be read, `console_note` or `run_log_note` says why; the state, the exit code and the
  counts stay as they are. What only the console output can say is then missing: `improc_version`, the `citation`, the
  `warnings`, the line behind `ImProc says:`, the words `SOURCE INCOMPLETE` or `SOURCE REFUSED` for a file of which this job
  wrote no record, and that a file was found incomplete by an earlier run only.
- `NO_RECORD` is the status of a series that no run has selected yet, that a run was stopped before, whose output folder (with
  `tif/` and `meta/`) was moved or deleted since or is on a drive that is not connected, or whose conversion ended with an error for
  which ImProc writes no record (1.3.1, for example a full disk; since 1.4.0 it writes `FAILED_NOT_CONVERTED` with the error). The
  error is in `run.log`: `what=run_log` with `name=ERROR`.
- `second_decode_of_verified_ok` counts the verified images by what ImProc recorded about a second reader: `identical` = a reader
  other than Bio-Formats gave the same pixels, `not compared` = only Bio-Formats read them, `not recorded` = the record does not say
  it. `series_status` gives it for each image as `second_decode`, with the reason of ImProc in `second_decode_reason`. ImProc has a
  second reader for some formats only, so `not compared` alone is no reason for `plain_success: false`; a fault of Bio-Formats in
  such an image is not found by this comparison.
- Planes whose data are damaged in the source file, as the second reader finds them, make an image fail with ImProc 1.5: status
  `FAILED_VERIFICATION`, exit code 1, and a `reason` that names the planes and says what to do. ImProc 1.4.2, and 1.5 with
  `convert.on_incomplete_source: convert`, converts it with a warning (`converted_with_a_warning`), and `plain_success` is false. A damaged
  plane that both readers decode without an error is not found.
- `OUTPUT_MISSING` is the status of a series whose record says `ok` and whose OME-TIFF is not there: it was moved, renamed or
  deleted since. `OUTPUT_CHANGED` is that of a series whose OME-TIFF has another number of bytes than its record says, for example
  because a copy of it was stopped. Neither is counted as verified, whatever the exit code of the run says: which steps of ImProc
  count them as failed differs between its versions. Whether the bytes themselves are the same, `improc_verify_output` says.
- `improc_read_records` always counts every record. While a job runs, its answer names it under `running_job`.
- `RECORD_UNREADABLE` is the status this server gives when the record of a series could not be read; the series is not
  counted as verified, and `record_error` says why. On Windows another program, for example a virus scanner, can have a
  file for itself for a while: the server asks again for 2 s before it says so; ask once more later. A damaged record
  stays so until a run selects the series again.
- `RECORD_OF_ANOTHER_SOURCE` is the status this server gives when the record under the name of an output belongs to
  another source file or series: this series is not converted, although a verified OME-TIFF has its name. It is also the status
  of a series whose source file was changed or replaced since the conversion, once the step `report` of ImProc 1.4.1 or later has found
  that. Until then the record says `ok`; a run of `render`, `analyse` or `report` names such images under `warnings`, and
  the answer says `SOURCE FILES CHANGED`.

Tables that the catalogue or the conversion has not written yet are those of an earlier run; the server does not
report their content as findings of the running job.

### Exit codes

Passed through from ImProc, with the meaning as text in `exit_code_meaning`.

| Command | 0 | 1 | 2 |
|---|---|---|---|
| catalogue, conversion | every requested step ran, no item failed | an item failed, the catalogue found no image series, no series was selected, or the run stopped with an error | wrong command line or configuration, or the run could not start (for example no Java or Bio-Formats) |
| `improc_check_sources` | no file was found incomplete (marked files, lines `WARNING`, and files counted as `not checked`, do not change the code) | a file is incomplete or not readable, a folder could not be listed, or no vendor file was found | nothing was checked |
| `improc_verify_output` | every listed data file matches and none is missing (a changed log, `run_config.used.yaml` or `source_hashes.csv` is only named in the console lines, unless it is empty; before ImProc 1.4.1 so was every other run record, such as a `conversion.json`, and so is now one that a later run wrote again, where the manifest of an earlier run is checked in full; an OME-TIFF that no manifest lists is named in the answer, see below) | a file differs or is missing (for a replaced file the line says where it was moved to); since 1.4.1 also when the manifest of an earlier run in a folder `_superseded` is gone and files are left that no other manifest lists | nothing was checked, or the check ended early at a manifest or file that cannot be read |
| `improc_verify_series` | verified; lines `WARNING`, `NOT CHECKED`, `NOT CONFIRMED` or `not compared` below it (since 1.4.1, about channel names since 1.4.0) can limit this: the answer holds them under `warnings` | not verified: the pixels, or only metadata such as channel names (the lines `FAIL` say which), or the OME-TIFF could not be read to its end | nothing was verified, for example because a file cannot be read (sometimes also an OME-TIFF that is cut very short), or because the source file is incomplete or a second reader finds other pixels in it (since 1.4.1) |
| `improc_qa` | every series in scope converted and analysed (what the catalogue holds back or leaves out is not in scope; it does not say that an image made by an earlier version is right; figures or tables that an earlier version can have made wrongly, or with another display range than `render` uses now, count as analysed when they cannot be made again, for example without the `.lif`: at most the column `reason` of `reports/qa_series_status.csv` says so; a source file that is gone or cut short, and a missing table beside a figure, are not noticed by 1.4.1 and earlier, see below) | at least one was not, or its OME-TIFF is gone (since 1.4.0) or, since 1.4.1, has another number of bytes than its record says or a pixel size that an earlier version got wrong, or its source file was changed since the conversion; or its analysis is not of the present image or has figures or tables that an earlier version can have made wrongly (since 1.4.0), or image panels of another display range or group than `render` uses now, or was refused by the last run of `analyse` (since 1.4.1); a PNG that `render` made is gone or empty, `render` failed for an image, or a `png` folder holds a PNG with the name of a series in scope that no table of `render` names (since 1.4.1); the scope is empty, a table of the steps `render` or `analyse` is not there, or the archive was copied or moved (since 1.4.1), and nothing was checked; or only the manifest of the check could not be written (since 1.4.0) | nothing was checked |

A run that is stopped with Ctrl+C ends with exit code 130 and is failed. One that the operating system ended is failed too, with
another number, and `exit_code_meaning` then begins with one of these words, followed by the number and what it means:

- `CRASHED`: on Windows for example 3228369023, which Windows writes 0xC06D007F; on Linux -11 or -6;
- `KILLED`: -9, on Linux for example when the memory ran out;
- `STOPPED FROM OUTSIDE`: on Linux for example 143 (ImProc 1.3.1) or -15 (since 1.4.0) after `kill`; on Windows for example
  3221225786 (0xC000013A: Ctrl+C, or its console was closed).

On Windows the number can also be 1, as in a run in which an item failed. ImProc then gives a reason in the console, which the
answer repeats behind `ImProc says:`. Without a reason, the answer says that Java ended the process (`CRASHED`), when the console
holds Java's words for an error in it or for too little memory, or else that the process was most likely stopped from outside, for
example with the Task Manager or `taskkill`. `improc_cancel_job` gives the state `cancelled`, whatever the number is.

After such an end of a run the answer says what to do, and says so when the run ended before it had written its manifests. That is
usual after a crash: no manifest lists what the run made, and `improc_verify_output` does not check it. After a check that the
operating system ended, the answer says that this is not a result.

`improc_qa` with ImProc 1.3.1 reads only the status in the records: exit code 0 does not say that every OME-TIFF and figure is
there, or that an analysis is of the present image. Since version 1.4.0 it looks at that too, but 1.4.0 does not see that an
OME-TIFF was cut short, that a source file was changed or that a PNG of `render` is gone or empty, and in an archive that was copied
after the step `catalog` it checks the original. No version compares the bytes of an OME-TIFF: `improc_verify_output` does.

With ImProc 1.4.2 and earlier versions, exit code 0 of `improc_qa` also does not say that every source file is still there and whole,
or that every table is there. Tried with 1.4.1, whose check is the same in 1.4.2: when a source file was taken away or cut short after the run, or a table or `.json` file
beside a figure (such as `<base>__ch00_intensity.csv`, `__t_profile.csv` or `__spectral_windows.csv`), the `original_metadata.json` of an image or a table of
the catalogue was deleted, the exit code stayed 0. `improc_verify_output` names a file of the output that is gone, and
`improc_check_sources` a source file that is cut short.
An ImProc that notes such things itself has lines `qa_full_run: note:`; the answer holds them under `console_notes`, and they do not
change the exit code.

With exit code 1 ImProc says in its last line which steps failed. `exit_code_meaning` repeats that line behind `ImProc says:`, and
before it the line `STOPPED:` when ImProc refused the run or a step of it. That line says why, and what to do. Examples:

- the archive was copied or moved, and the run has no catalogue step (since 1.4.0; for `report` alone since 1.4.1);
- `render`, `analyse` or `report` would draw scale bars by the catalogue of an earlier version (since 1.4.1);
- `sessions.csv` cannot be used, for example because a date can be two days (since 1.4.1);
- the table `earlier_images.csv` is open in a spreadsheet program on Windows, and the run has the step `convert` (since 1.4.1).
  Without `convert`, the steps are done, and a line `ERROR` says instead that this table is out of date and must not be used.

### Bio-Formats and the second readers

`improc_environment` says two more things about ImProc's environment.

- `second_readers_missing` is there when a package with which ImProc decodes a format a second time is missing, too old or damaged:
  it names the file types, the packages and why. ImProc converts such files all the same, so `ok` can be `true` beside it.
- An ImProc that names the Bio-Formats file it was tested with gets `bioformats_tested` (the release) and
  `bioformats_jar_is_the_tested_file`. When it is `false`, `ok` is `false`, and `problems` says how to get the tested file: ImProc
  converts with another one too, with a warning in every run. ImProc 1.4.2 and earlier versions name no file, and nothing is said then.

### Incomplete and marked source files

ImProc checks each source file before it opens it, and the server passes the result on in words of its own, so
that no case is read as something else:

- **Incomplete.** The file was cut short, or (since version 1.4.1) a file or folder that belongs to it is missing, for example a
  part of a divided `.czi` recording or a stack folder of a `.vsi`, or the file is whole and Bio-Formats would not give its images
  as they are, as with a `.vsi` that holds several pictures and has no `.ets` file; `reason` says which. ImProc refuses the file as
  a whole: every series of it gets the status `REFUSED_INCOMPLETE_SOURCE` and the run ends with exit code 1. The job answer then
  says `SOURCE INCOMPLETE` in `exit_code_meaning` and names the files under `source_check.incomplete`. This is not a crash of the
  conversion, and running it again changes nothing: the file must be copied again, with everything that belongs to it. When `reason`
  names another remedy that fits, for example other names for `.czi` tiles that were exported one by one, or to export each image of
  a `.vsi` as a file of its own, do that instead.
- **Marked: "ends in zeros" or "not closed".** ImProc converts the file, the series have status `ok` and the exit code is 0, but
  planes, mostly the last ones, can be missing or wrong. The job answer keeps `ok: true` and the exit code as ImProc gave them and
  adds `plain_success: false`, `NOT A PLAIN SUCCESS` in `exit_code_meaning`, and the series and files under
  `source_check.to_look_at`; each such series has `look_at: true` in `series_status`, and the counts have `verified_ok_to_look_at`.
  `improc_read_records` gives the same `source_check` with `what=overview`, `series_status` and `summary` (there with the counts of
  `summary.json`), and the table itself with `what=source_checks`. Since version 1.4.1 ImProc checks every file of a `.czi`
  recording that was divided into several (`Exp.czi`, `Exp (1).czi` and so on). `source` then still names one file for the
  recording, and `source_check_note`, `warning` or `reason` the damaged one: compare all of them. What is missing can be anywhere in
  the image. An earlier version looked at one file only, so an image that it made of such a recording can be black in part although
  its record says `complete` (`what=conversion_log` says `not checked` after a `report` of 1.4.1 or later), and these versions can leave it in
  its place: do not use it before the files are compared. After you have copied a file again, run `catalog,convert` with
  `force=true` and `match`, then the other steps: without `force` ImProc keeps the image when the new copy has the size and the time
  of the damaged one.
- **Marked, and refused on request.** With `convert.on_suspect_source: refuse` in the configuration (since ImProc 1.4.0) the
  same files are not converted. Their series get the status `REFUSED_SUSPECT_SOURCE`, the run ends with exit code 1, and
  the answer says `SOURCE REFUSED` and names the files under `source_check.refused_suspect`. ImProc keeps verified outputs of
  an earlier run and their status `ok`; the answer about the job then names the file under `refused_with_an_earlier_output`.
- **Converted with a warning in its record.** ImProc notes a doubt in the record of some series with status `ok`: when
  the second decoder began to read the image and could not, and since version 1.4.0 also, for example, when blocks of an
  `.ims` image are not in the file. `plain_success` is `false`, and `source_check.converted_with_a_warning` gives the series
  with the words of ImProc.

ImProc also gives warnings that belong to a run and not to one source file, for example that images made by an earlier
version can be wrong and must not be used. Its exit code counts only some of them, since ImProc 1.4.1 for example the images with
the status `WRONG_PIXEL_SIZE`, so read `warnings` also after exit code 0. The answer about the job holds these lines
under `warnings`, and `plain_success` is `false`. Two kinds of warning do not count: that series of a file may fail for want of Java
memory (when the run ends with exit code 0, none did), and that a table of hashes could not be used while the files were compared all
the same. These lines are still under `warnings`.

ImProc makes no image, figure or table of a series without a record of a verified conversion or, since version 1.4.1, of one whose
source file was replaced, and the steps `render` and `analyse` do not count it as a failure (except, since version 1.4.1, an image
with the status `WRONG_PIXEL_SIZE`). The step `report` does when the record says that the conversion failed or was refused; since
version 1.4.0 also when a verified OME-TIFF is not there any more, and since 1.4.1 when it has another number of bytes or when the
source file was replaced. A run of `render` or `analyse` without `convert` therefore ends with exit code 0 when such series were
left out; the answer says so, and `plain_success` is `false`.

When `plain_success` is `false` beside exit code 0, `exit_code_meaning` gives every reason that the answer holds, each behind
the words `NOT A PLAIN SUCCESS` and with the key that has the details.

`improc_version` in the answer is the version of ImProc that made this run, whatever is installed now. For a version before
1.4.1, `improc_version_problem` says what that version gets wrong without a warning of its own, and `improc_version_note` does the same for
1.4.1 and leaves `plain_success` as it is. They are missing when the run
ended before ImProc wrote its first line, as with exit code 2, and when the console output cannot be read.

They say nothing about images that an earlier run made: `verified_ok` counts these too, and they are no reason for `plain_success:
false`. When a run took only a part of the series (`match`, `match_base`, `limit`), the `note` under `series` says how many of the
others an ImProc before 1.4.1 converted. In the answers of `improc_read_records`, `series_status` gives the `improc_version` of each
record, and `converted_by_earlier_version` counts the images of the present catalogue with status `ok` that can be wrong because an
ImProc before 1.4.1 converted them; [After an upgrade of ImProc](#after-an-upgrade-of-improc) says what to do.

`other_pixel_sizes` names the source files that hold the same pixels as another file and state another pixel size: nothing in the records
tells which size is right. ImProc up to 1.4.2 converts one of the two and leaves the other one out as a copy; ImProc 1.5 converts both, each
with its own size (`both_converted` is then true), and the recording is counted twice until one file is named in `exclude_files`. It is there after every run on that
catalogue and in `what=overview`. `recordings_in_doubt` does the same for long `.oir` recordings that begin with the same file and go
on in different ones: one of them can be incomplete, and ImProc can have converted that one. ImProc 1.4.1 says neither, and the server
finds both in the tables of its catalogue; 1.4.2 says both and converts both recordings of such a pair. It compares the further files of an `.oir` by their number and size only.
`pixel_sizes_not_compared` names copies of the kinds with pixel files of their own (`.vsi`, `.oif`): ImProc takes them for copies because
the pixel files are equal, and ImProc up to 1.4.2 does not look whether both state the same pixel size. Compare them in the software of the microscope.

`other_channels` names copies whose channels have other names, dyes or colours than those of the converted file; ImProc 1.4.2 and earlier versions do not say it.

`pngs_without_scale_bar` names, after a run of `render`, the pictures that have no scale bar, with the reason; this is information and
no reason for `plain_success: false`. `what=overview` also names under `ome_tiffs_not_in_the_catalogue` the images in `output_root`
that the present catalogue does not list, for example of a source file that was moved away.

Give each configuration an `output_root` of its own. Two that share one can give their images the same name, and the later run then puts
its image in the place of the earlier one. The series of the first configuration then has the status `RECORD_OF_ANOTHER_SOURCE`,
and the answer about the later run names the images that it replaced under `replaced_images_of_other_sources`, with `plain_success: false`.

`plain_success` is true only for exit code 0 without all of the following: a copy that states another pixel size, or of which the pixel
size was not compared, or a recording in
doubt; a series that a run of `convert` selected and that has no verified OME-TIFF now (`OUTPUT NOT THERE NOW`: the folder was moved or
is not connected, or another configuration with the same `output_root` replaced the image); a version of ImProc before 1.4.1; a warning in the
console output of the job (but for the one about Java memory and those about a table of hashes that ImProc could not use while
it compared the files all the same); a source file that is incomplete or marked; a record with a warning;
a record of which the OME-TIFF is missing or has another number of bytes than the record says; a source file that the step `report`
found changed or replaced since the conversion (`RECORD_OF_ANOTHER_SOURCE`); a series without a verified OME-TIFF in a run of
`render` or `analyse` without `convert`; an image or folder that the catalogue step of this run left out and that the next section
marks with **0**; and a table of what that step left out which cannot be read (`not_taken_in_unknown`). It is `null` (not known)
after a later run on the same `work_dir`, when a conversion record could not be read (`RECORD_UNREADABLE`) or may not be
(`RECORD_OUTSIDE_ROOTS`), when the table of the series or that of the checked source files (`series.unknown`) could not be read, and
when the console output could not be read, unless something else shows already that the run was no plain success. A run without the
catalogue step (`steps="convert"`) does not repeat what an earlier catalogue left out, except `series_with_too_long_paths` and,
since ImProc 1.4.1, the number of series without a date (then `plain_success` is `false` too). When that catalogue lacks source files
or folders that could not be opened or searched, `exit_code_meaning` of a run without the step `catalog` says how many, and `plain_success` is
`false`; `improc_read_records` (`what=overview`) names all of it.

An ImProc whose check of an output folder also reads how the steps of SEmProc and vEmProc ended gives exit code 1 for a step that did
not end well, also when every file matches. The answer of `improc_verify_output` then says which of the two it is, and names the steps
under `steps_not_ok`.

An ImProc that ends `improc_check_sources` with exit code 1 for a link that it does not follow says so in a line `NOT CHECKED`: the
answer names these links under `console_notes`. With exit code 2 of a run, `exit_code_meaning` ends with ImProc's own reason.

`improc_check_sources` knows the structure of some formats only. In `.oib` files it looks only for zeros at the end; without them it
counts these files as `not checked`, which says nothing about them. Before version 1.4.1 it does the same with `.oir` and `.oif`
files, and ImProc 1.3.1 also with `.ims` files. A `.vsi` without `.ets` files is `incomplete` since version 1.4.1 when it names
images that are not there or holds several pictures behind its preview, and otherwise `not checked`. A line `WARNING` can also
belong to a file that is counted as `complete`; the answers of the three checks of files and runs (`improc_check_sources`,
`improc_verify_series`, `improc_qa`) hold such lines under `warnings`.

### Files and images that the catalogue leaves out

These are in no count of series, so the answer of the job and `improc_read_records` (`what=overview`) name them:

| Key | What it means | Exit code |
|---|---|---|
| `unreadable_source_files` | ImProc could not open the file, or refuses to. The `reason` of each file comes first: since version 1.4.0 it says what to do, for example about the names or the tiles of `.czi` files, or that the file is incomplete. When it holds only an error of Bio-Formats, a file that is cut short can be the cause, for example an `.oib`, or with version 1.3.1 a `.vsi` whose `.ets` file is incomplete: run `improc_check_sources` on it. These files do not get the status `REFUSED_INCOMPLETE_SOURCE`. | 1 |
| `folders_not_read` | A source folder is not there or cannot be read, for example on a drive that is not connected; or a link in a source folder leads to another folder, which ImProc does not follow, or to nothing (both here since version 1.4.1); or a source folder lies inside `output_root`: ImProc leaves out the subfolders of such a source folder. `error` says which. | 1 (inside `output_root` before 1.4.1: **0**) |
| `series_without_a_date` | Images for which ImProc read no acquisition date from the file, for example, before ImProc 1.5, Nikon `.nd2` files (also when the file holds one) and some `.ims` files. ImProc holds them back (action `hold:NODATE`) unless the configuration says `undated.action: convert`. | **0** |
| `series_with_too_long_paths` | Series with an output path of more than 250 characters. Since version 1.4.0 ImProc holds them back and converts the others; when that would be every series, and with ImProc 1.3.1 always, the catalogue step stops instead and nothing is converted. | 1; **0** for a run whose `match` does not select them |
| `source_files_without_pixel_data` | The file is there and its pixel files are not, for example a `.vsi` without its folder of `.ets` files, or (since ImProc 1.4.0) an `.oif` without its folder; ImProc 1.3.1 counts such an `.oif` as unreadable. `converted_copy` names a file of the same name elsewhere in the sources that the catalogue marks for conversion: a copy, or another image with that name. | **0** |
| `source_files_taken_for_thumbnails` | ImProc found nothing but 8-bit colour images of at most 1024 x 1024 pixels, which it takes for thumbnails: since version 1.4.1 only with a `.vsi`, and with a `.czi` that gives nothing but the photos of its slide and label; before, with every file. The image can be a real one; for a `.vsi` it can also mean that its `.ets` files hold no image that can be read, and with a version before 1.4.1 also that the `.vsi` itself was cut short. | **0** |
| `photos_of_slides_left_out` | Photos of the slide or of its label in a `.czi` of which ImProc makes no image since version 1.4.1, because Bio-Formats does not give them, or not shown to be whole. The scans of the file are not concerned. ImProc also has a `WARNING` for each such file. | **0**; 1 for a run with `convert` that selects such a photo as a series (status `REFUSED_CUT_PHOTO`) |
| `series_left_out` | How many single series a rule leaves out, by action: `skip:thumbnail`, `skip:lasx_derived`, `skip:duplicate-series` and `skip:class-not-in-include_classes`. Since version 1.4.1 ImProc converts small colour images that earlier versions left out as `skip:thumbnail`, except in a `.vsi` and the photos of the slide and label in a `.czi`. | 0 |
| `files_left_out` | How many files ImProc never converts, by class and ending: `other` (it takes only `.vsi`, `.lif`, `.oif`, `.oib`, `.oir`, `.czi`, `.nd2`, `.lsm` and `.ims`, and since version 1.4.1 no `.oif` when the configuration says `olympus_oif.enabled: false`), `derived_tif` (every `.tif`, taken for an export) and `duplicate` (another file with the same images stands for this one, and can itself be held back or fail). | 0 |
| `source_files_without_image_series` | The file holds no image, for example an empty LAS X project. | 0 |

The exit code is the one that these alone give beside other images. When the sources hold nothing else to convert,
`improc_convert` ends with exit code 1, because no series was selected. `improc_catalog` does so when no series
is left for its table: no file holds an image series that ImProc can read, or all were taken for thumbnails.

Outputs that did not pass are in `tif/_failed/` and files that a later run replaced are in folders
`_superseded`. `improc_read_records` lists them with `what=failed_outputs` and `what=superseded`; none of them
is counted as a converted series. For `improc_verify_output` this means:

- ImProc's manifests list the failed outputs like all others. Exit code 0 does not say that they are good, and one that
  you have removed counts as missing (exit code 1).
- An OME-TIFF that no manifest in the folder lists is not checked. The answer names them under `ome_tiffs_not_checked`. A
  run writes its manifest at its end, so the outputs of a run that was stopped can be in none. ImProc 1.3.1 says nothing
  about such files; since version 1.4.0 it has a line `NOT CHECKED:` (under `console_notes`) with the number of all files that no
  manifest lists, of any kind, and the first three names.
- While a run is at work on the same folder, a file that it replaces counts as changed or missing until its new manifest is written.
  The answer says so when a run of this server was at work during the check. After a run that was stopped, ImProc says so (since
  1.4.0) in a line `NOTE:`, which the answer holds under `console_notes`. ImProc 1.3.1 does not; the answer then names the job when
  it was the last run with `force` that this server started on the folder.
- A file that only the manifest of an earlier run lists (these manifests are in folders `_superseded`) is checked against that one.
  `include_superseded` checks every earlier manifest in full: data files that a later run replaced are then reported as changed or
  missing, with exit code 1, and run records that a later run wrote again are named.

### Limits

- ImProc writes no output paths of more than 250 characters, also on Windows with `LongPathsEnabled` = 1: exit code 1, and `run.log`
  says by how much `output_root` must be shortened. ImProc 1.3.1 then converts nothing; since version 1.4.0 it converts the other
  series (`series_with_too_long_paths`).
- `jobs` is the number of source files converted at the same time, each in its own process with its own Java
  virtual machine (ImProc's `--jobs`; the number of workers is the smaller of `jobs` and the number of files).
  It does not split the series of one file: one large file with many series uses one worker whatever `jobs` is.
  Memory use is that of one conversion times the number of workers, and `run.log` shows the lines of a later
  file only when the earlier files are done.
- `reports/summary.json` and `reports/conversion_log.csv` are written by ImProc's report step. The default steps
  of `improc_convert` (`catalog,convert`) do not write them; `improc_read_records` with `what=summary` or
  `conversion_log` then says so. `what=series_status` needs only the conversion records.
- Tables are returned at most 500 rows per call (`offset`, `limit`), and no more than about 40,000 characters, because
  a client does not pass a longer answer to the model. When rows are left, the answer holds `next_offset`: ask again
  with that `offset`. The answer about a job is kept to the same length: long lists are cut, their totals are not, and
  `note_shortened` says so. The console of a long check is then given from its last lines; all of it is in the file
  `console_file` of the answer, which you can open yourself.
- `improc_read_records` with `what=series_record` leaves out the per-plane lists unless `full=true`; a long record then
  comes in parts, with `next_offset`. When series in several folders have the same `out_base`, give the name as
  `out_folder/out_base`.

### After an upgrade of ImProc

ImProc 1.4.2 can go on with outputs of earlier versions. Those of 1.4.1 need nothing of what follows: run `catalog,convert` and then the
other steps, and read `warnings` and `failed_records`. An image that 1.4.1 made from a `.czi` or `.lsm` that had lost bytes among its
pixels is then set aside, and its file named as incomplete.

Some images of ImProc 1.3.1 and 1.4.0 are wrong although their record
says `ok`. Which ones, and what to do about each kind, is in ImProc's own guide,
[docs/UPGRADING.md](https://github.com/reillyperovich/ImProc/blob/v1.4.2/docs/UPGRADING.md): read it first. This section only says
how to follow it with this server.

The surest way is a conversion of the source files with ImProc 1.4.2 into a new output folder: then no image of an earlier version
is left.

To go on with the earlier output folder instead, follow the steps below. With Zeiss `.lsm` images there is one more step before
them, as long as no ImProc 1.4.1 or later has run its catalogue step over this output: with all source files in place and all disks
connected, run `steps="catalog"` once more with the earlier version. The date of these images was wrong, and ImProc 1.4.2 needs that
catalogue to give the names that you confirmed in `sessions.csv` to the right images (entry 100 of the guide). Leave this step out
when you do not have the source files, or when ImProc 1.4.1 or 1.4.2 has already run its catalogue step there, and do not run the earlier
version there after that.

1. Put the source files where `sources` names them. Without the source file ImProc cannot compare an image or convert it again. If
   you have none of them any more, do not run the catalogue step, which would leave an empty catalogue: entry 122 of the guide says
   what works then.
2. Run `steps="convert"` alone, before a new catalogue, and keep what it says: the lines under `warnings`, and in `run.log` the
   lines with `NOT ACCEPTED` and those with `ERROR` (`improc_read_records` with `what=run_log` and `name`). This run already
   converts some images again. A new catalogue leaves out source files that ImProc 1.4.2 refuses, and the images that an earlier
   version made from them are then no longer named as wrong. ImProc 1.4.0 refused some such files too: when it has made a catalogue
   over outputs of 1.3.1, entries 71 and 74 of the guide say how to find these images.
3. With Zeiss `.lsm` images, run `steps="catalog"` alone now, and look into `sessions.csv` before you go on. Some of these images
   stand under another day than before, and a row can have lost the names that you confirmed: a line under `warnings` names such
   rows, but only in the run that took the names out. So look in the table itself for rows with the `status` `TODO: organism not
   confirmed by owner`: their column `confirmed_up_to_1.4.0` says which names their images had, if you had confirmed any. Entry 100
   of the guide says how to write them again. Without names, the images get a folder with the proposed ones.
4. Run all the steps that you use, `catalog` and `convert` among them. ImProc converts many of the images that it now finds to be
   wrong again without `force`, for example most of those with a wrong pixel size, and moves their earlier files to `_superseded`.
   When an image has another folder or name now, for example because its date was wrong, its earlier files stay where they are, and
   their record can still say `ok`. A line under `warnings` says so, and the table `earlier_images.csv` lists these images
   (`improc_read_records` with `what=earlier_images`). Where `image_now_status` is `ok`, use the new image. Where it is not, there
   is no new one yet: keep the earlier one, and read entry 154 of the guide before you delete anything. Some others it only names
   under `warnings`, and their status stays `ok`: do what the line says. When it says to run steps with `--force`, run them with
   `force=true` and with its pattern, as `match` for `--match` and as `match_base` for `--match-base`, then all steps that you use,
   without `force`: a pattern for `--match-base` holds 20 images at most, and this run names the others. After you have renamed or
   moved `.czi` files, run `catalog,convert` with `force=true` and `match="[.]czi$"` in any case, then the other steps (entry 71 of
   the guide). Do not run `render`, `analyse` or `report` before `convert` here. By the catalogue of the earlier version they end
   with exit code 1 (`STOPPED:`), because they could draw wrong scale bars. After step 3 they are not refused any more, but then
   they take images that `convert` has yet to make again.
5. Read `warnings` and `failed_records` in the answer, and `unreadable_source_files` in `improc_read_records` (`what=overview`).
   After the step `report`, `what=conversion_log` has a row for every image of the catalogue (go on with `offset`). An image whose
   column `status` is not `ok` must not be used. `ok` alone is not enough: a line under `warnings`, also one of step 2, can name the
   image. `pixel_size_x_check` is `confirmed` when a second reading of the source file gave the same pixel size, and `NOT COMPARED`
   when nothing confirmed it (entry 78 of the guide has the other words). `source_check_note` also says which planes of an image
   hold nothing but zeros while others hold a picture: they were never recorded, or nothing was seen there.

**What these steps do not show.** ImProc cannot check an image whose source file is gone or is refused, and it does not name each of
these as wrong. Its record can still say `ok`, and after a new catalogue it is in no count. Do not use an image of an earlier
version that is not in the new catalogue. `converted_by_earlier_version` counts the images that the earlier version made and that
ImProc 1.4.2 has kept: a line under `warnings` can still concern them. ImProc also keeps images with some faults of an earlier
version, although the source file is there, until `convert` runs with `force` for them. Some it names in a `WARNING`, for example a
wrong time between the time points in the OME-TIFF of an `.oif` or `.oib` time series, which `improc_verify_series` finds too (entry
92 of the guide). Others it does not name, for example an `.nd2` stack whose OME-TIFF lacks the distance between the planes although
the file states it (entry 88). For such faults do what the entry of the guide says.

In the answer about a run, a long line of `warnings` is shortened in its middle (`[...]`), so names, or a part of what the line says
is to be done, can be missing there: `improc_read_records` with `what=run_log` and `name=WARNING` gives the whole lines, those of
the last run last, and `run.log` itself has them too. ImProc itself gives only the first names of a long list (`and 5 more`).

Also:

- A series can get another status, and a run another exit code, because the newer version finds more. The server passes
  this on; the texts under `meaning` name the version where it matters.
- In an archive that was copied or moved, or after `output_root` was changed to a folder that does not hold the images, begin
  with the catalogue step (the default steps have it), with the source files in the folders that `sources` names. Without the
  source files that step writes an empty catalogue, and the earlier one goes to `_superseded` in `work_dir`. The catalogue
  holds the full paths of the images: without the catalogue step ImProc 1.3.1 works in the folders of the original, and later
  versions refuse `convert`, `render` and `analyse` with exit code 1, and since version 1.4.1 also `report` alone. Before 1.4.1
  `report` alone is not refused: its tables then describe the images of the original or, when the archive was moved, give every
  image as not run (`NOT_RUN`).
- A configuration written with ImProc 1.4.0 or later holds the setting `convert.on_suspect_source`. ImProc 1.3.1 does not know it
  and refuses the configuration with exit code 2.

## Tests

In a clone of this repository, or in the unpacked source archive from PyPI:

```bat
python -m pip install -e ".[test]"
python -m pytest
```

The tests need neither ImProc nor Java, and they also pass in the environment that has ImProc (three tests, of a
Python without ImProc, are skipped there). They run the server against a stand-in for ImProc's command line
(`tests/fake_improc`), on made-up files: it writes records and tables with the names and columns that the server reads,
and simpler manifests, and it returns the same exit codes. They test this server: the root check, the jobs, the reading
of records and the pass-through of exit codes. They do not test ImProc and they read no vendor file. Continuous
integration runs them on Linux and Windows, with Python 3.11 and 3.13 and once more in ImProc's environment.

The test of a job whose heartbeat cannot be written does not depend on the speed of the computer: its command ends when
the process that watches it has tried three times, and not after a fixed time. Most tests that look at a run while it
goes on hold the stand-in at a chosen point in the same way.

pytest keeps the folders of its last three runs: each run leaves about 40 MB of small files (Linux) in the user's temporary
folder (`pytest-of-<user>`). To have them in a folder of your choice, which you can then delete, run
`python -m pytest --basetemp=<folder>` (pytest empties that folder at the start).

One more set of tests, `tests/test_real_improc.py`, runs the server against the real ImProc, 1.4.2, 1.4.1, 1.4.0 or 1.3.1, with Java and
Bio-Formats. It is skipped unless `IMPROC_MCP_REAL_SERVER` holds the path of the `improc-mcp` of an environment
installed as above:

```bat
set IMPROC_MCP_REAL_SERVER=C:\miniforge3\envs\lmproc\Scripts\improc-mcp.exe
python -m pytest -v tests\test_real_improc.py
```

It fetches one small public Leica file (2 MB, from the test files of the
[readlif](https://github.com/Arcadia-Science/readlif) project, checked by its SHA-256; set `IMPROC_MCP_REAL_SOURCE` to
a copy of the file to use that instead; `python tests/public_files.py <folder>` fetches this file and the next one)
and drives the server through the MCP SDK client: environment, new configuration, catalogue, conversion, job status
and result, the records, the check of the output folder and of one series, a changed output file, the cancelling of a
running job, and a job that goes on after the client is closed. Two more tests are about calculations: a public Leica
file with fluorescence lifetimes (36 MB, from the [test data](https://github.com/phasorpy/phasorpy-data) of the
PhasorPy project; `IMPROC_MCP_REAL_LIFETIME` names a copy) is converted, rendered and analysed, with few settings of
the fits. On Windows the server gets a `PATH` without the OpenMP library of LLVM for them, and with another library of
the same name. One test converts a made-up Zeiss file (`tests/made_up_czi.py`) and reads the pixel size from the
OME-TIFF: it is right with ImProc 1.4.1 and 1.4.2, and with an earlier version the answers must say that it can be wrong. The answers rest
on words that ImProc writes into its lines and tables; with 1.4.1 and 1.4.2, one test looks for each of them in the code of ImProc, so that a
change of one is found.

`IMPROC_MCP_REAL_PREPARED` names a version of ImProc that is being prepared, when the environment has one: the tests then run with it,
and `improc_environment` must still say that the server is not for it.

The last test goes through [After an upgrade of ImProc](#after-an-upgrade-of-improc) with outputs of a real earlier version. It is
skipped unless `IMPROC_MCP_REAL_EARLIER` holds a folder with that version, beside ImProc 1.4.2 or 1.4.1 in the environment:

```bat
python -m pip install --no-deps --target C:\improc-1.4.0 improc-microscopy==1.4.0
set IMPROC_MCP_REAL_EARLIER=C:\improc-1.4.0
```

When the environment holds another Bio-Formats than that version needs, `IMPROC_MCP_REAL_EARLIER_JAR` names its
`bioformats_package.jar`.

The records must name the ImProc that was tested. `IMPROC_MCP_REAL_COMMIT` says which commit that is: the full commit of
the clone, or `none` for an ImProc installed from a wheel or from PyPI, whose records name no commit. When it is not set,
the records may name any commit or none, and `run.log` must name the same.

Continuous integration runs these tests on Linux and Windows, in an environment built with micromamba from ImProc's
`environment-lmproc.yml`, with ImProc at each of the tags `v1.4.2`, `v1.4.1`, `v1.4.0` and `v1.3.1`. Each time they run twice:
first with ImProc installed from the clone, then with ImProc built from the clone as a wheel and installed in its
place, as an install from PyPI would do it. With 1.4.2 and 1.4.1 the upgrade is from 1.4.0. These are two files of one vendor format and
made-up ones on a hosted runner; they do not replace a test on a workstation with real data.

### Tested and not tested

The server's code was tested on Windows workstations, the last eight times at the commits below; every step passed at the
first two, at the fourth and at the last three. The eighth has the code of version 0.1.0, which is for ImProc 1.4.1: an earlier
version is now named as a problem, in `improc_environment`, in the answer about each run and in what is read from its records.
[RELEASE_NOTES_0.1.0.md](https://github.com/PerovichLabs/ImProc_MCP/blob/v0.1.1/RELEASE_NOTES_0.1.0.md) says what was
run, and lists every change to the server's code up to 0.1.0;
[RELEASE_NOTES_0.1.1.md](https://github.com/PerovichLabs/ImProc_MCP/blob/v0.1.1/RELEASE_NOTES_0.1.1.md) those since. The code of
0.1.1 has not been tested on a workstation yet. A version is tagged only after that; the page of the
[release](https://github.com/PerovichLabs/ImProc_MCP/releases) says what was run.

- `ba0cb7facd7119b7b4bc461f795cbc8712ad4747b0608c985e2f1942395e7fd8`, with ImProc 1.3.0 (tag `v1.3.0`), real
  public vendor files and the MCP Python SDK client.
- `38e30f014b9afdef3630918b1f4dec4363571656d94831db2af6b810d223e800`, with the Python code of ImProc 1.3.1, on
  two workstations: a job goes on after the client closes, a source file that is cut short is reported as
  incomplete and not as a crash, "ends in zeros" is not shown as a plain success, and replaced sources and
  superseded files are reported.
- `075df14d6c9f32554c2c1b9bb518492d9af72bb5820d12ee4e9a1414b37835c5`, with ImProc 1.3.1 from PyPI and real public
  vendor files: every step with them gave the values that were expected, also a conversion through a junction and a
  `.vsi` whose `.ets` file was cut short. The server's own tests found one fault: now and then a question in the instant
  in which a job ended was answered with an error instead of the result.
- `2e3d7437d892399af7d4894cf36bbf15d4231d449adcc18f99d3c7e376c499cb`, with ImProc 1.3.1 from PyPI: the fault did not come
  back in five runs of the server's tests nor in a test made for it, and the Claude Desktop extension was installed and
  used (Claude Desktop 19.56994.1.0). A conversion started there went on when Claude Desktop was closed, and was found
  again after the next start.
- `9aecd0b82e1853409413596b969caf6547cc10b7fcf901aabb33ce2a561e50f5`, with ImProc 1.3.1 from PyPI and with the code of 1.4.0
  before its release: conversions, the server's tests and a start that Windows Management Instrumentation refuses passed. A run
  of `catalog,convert,render,analyse,report` started in Claude Desktop (20.3155.1.0) went on when it was closed, and then crashed in
  `analyse`: the environment of ImProc was not activated, and its NumPy did not find a library (see "Client configuration").
- `beb92337adcf0621f4db23f2bbfdc2231e63e972a4b95a0d186dea33d27d55dd`, with ImProc 1.3.1 from PyPI and with the code of 1.4.0
  before its release: the crash did not come back, with nothing activated. The same steps ended with exit code 0 through the MCP
  Python SDK client and in Claude Desktop (20.3155.1.0), which was closed more than three minutes before the end.
- `bf016418c8342fa189e8df69df83e9005dcdfe8a617679826887f3a5682e0de3`, with ImProc 1.4.0 from PyPI and nothing activated: a run of
  `catalog,convert,render,analyse,report` through the MCP Python SDK client ended with exit code 0, and the tests with the real
  ImProc passed with 1.4.0 and with 1.3.1, both from PyPI. Claude Desktop was not used again.
- `0590e0e974a2ed0c6bde2926886d34581b42208d9ca11be9fba9e29b2544f86a`, with ImProc 1.4.1 from PyPI and nothing activated: the same
  steps ended with exit code 0 in a new folder and in the folder that ImProc 1.4.0 had made at the seventh commit, the pixel size of
  all 7 series was confirmed by a second reading of the file, and the tests with the real ImProc passed with 1.4.1 and with 1.3.1,
  both from PyPI. Claude Desktop was not used again.

What changed between the sixth and the seventh concerns what the answers say: the reasons for `plain_success` false, a source file
that an earlier run found incomplete, and a run that ImProc refuses in a copied archive. `plain_success` itself changed too: images
that the catalogue of a job left out keep it `false` after a later run that makes no new catalogue; and after a run of `render` or
`analyse` without `convert` it is no longer `true` in some cases in which a series had no verified OME-TIFF of its own. After any
run it is `null` when a conversion record lies outside the roots and nothing else is known.

With Claude Code 2.1.357 on Linux, conversions, a cut source file, a file that ends in zeros and a folder outside the
roots were tried with two models; each time the model reported what the server had answered.

Not tested, unless the page of the release says otherwise:

- VS Code, Cursor and other desktop clients; Claude Desktop with the configuration file, and on Linux and macOS;
- a drive letter that was mapped in another logon session than the one the server runs in;
- a symbolic link that leads out of the root, on Windows (the test is skipped where the user has no right to
  make symbolic links; a junction that leads out is tested and refused);
- Windows where WMI process creation is forbidden by policy (it was simulated on a workstation: the job then ends with the
  client, and its answer says so);
- Windows with `LongPathsEnabled` = 0 and paths over 260 characters;
- macOS;
- real `.oif` files at all, and real `.ims` files beyond two public ones on Linux;
- the steps `render` and `analyse`, beyond one lifetime file on Linux and Windows, six runs of 7 series on a workstation
  (one started with the `PATH` of the activated environment, five with nothing activated), and the same series, one small file and
  made-up ones on Linux, and 12 series of public files in five formats on Linux; `improc_qa` after them, beyond the lifetime
  file, the small file, the made-up ones and these 12 series;
- a conversion from a configuration that holds paths in the `\\?\` form.

## Citation

The conversion and its checks are ImProc's work. If you use this server in published work, please cite ImProc, with the version
that you used (it is in `run.log` and in each conversion record):

> Perovich, R. J. (2026). *ImProc: checked, repeatable processing of light- and electron-microscopy image data*
> (Version 1.4.2) [Computer software]. Zenodo. https://doi.org/10.5281/zenodo.24947971

This DOI covers all versions of ImProc. Please also name this server and its version as the way ImProc was run.
`improc_environment` and the answer about a conversion that has ended hold the same reference under `citation`, with the version
of ImProc that is installed or that made the run.
[CITATION.cff](https://github.com/PerovichLabs/ImProc_MCP/blob/v0.1.1/CITATION.cff) holds both.

A preprint that describes ImProc is in preparation. Once it is public, please cite it as well as the software.

If ImProc is the only analysis of your microscopy images, or the only way you made figures from them, please consider
inviting Reilly Perovich as a co-author on your paper or other output, in addition to citing ImProc.

These are requests, not conditions of the Apache License, Version 2.0
([LICENSE](https://github.com/PerovichLabs/ImProc_MCP/blob/v0.1.1/LICENSE),
[NOTICE](https://github.com/PerovichLabs/ImProc_MCP/blob/v0.1.1/NOTICE)).

ImProc and this server are by Reilly Perovich, [ORCID 0009-0002-2767-9060](https://orcid.org/0009-0002-2767-9060).

## Versions

A version is a tag `vX.Y.Z` with a release page and the same version on PyPI. Each one names the versions of ImProc it was
tested with; this one is for ImProc 1.4.2 (the page of the release says what was run with it) and was also tested with 1.4.1,
1.4.0 and 1.3.1. While the first number is 0, a new second number can change the names or the answers of the tools; the release page
says so.

## Help and security

Questions and faults: [issues](https://github.com/PerovichLabs/ImProc_MCP/issues). Leave out image files, unpublished
details and names. Security problems: please report them privately, see
[SECURITY.md](https://github.com/PerovichLabs/ImProc_MCP/blob/v0.1.1/SECURITY.md).

## Licence

Apache-2.0, see [LICENSE](https://github.com/PerovichLabs/ImProc_MCP/blob/v0.1.1/LICENSE). ImProc is a separate work under its
own licence, also Apache-2.0. Claude, GitHub Copilot, Cursor and the other clients named here belong to their owners; this
project is not connected with them.
