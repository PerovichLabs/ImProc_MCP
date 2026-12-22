# ImProc_MCP

A [Model Context Protocol](https://modelcontextprotocol.io) server for
[ImProc](https://github.com/reillyperovich/ImProc) 1.3.0. It lets an MCP client catalogue microscope vendor
files, convert them to verified OME-TIFF, check the outputs and read the records of a run.

The server does not convert anything itself. Each tool runs ImProc's documented command line in a subprocess
(`python -m lmproc ...`, `python -m improc verify ...`), so the outputs and records are exactly those of ImProc.
What the server reports comes from ImProc's exit code and from the records ImProc wrote:

- `ok` is true only when ImProc ended with exit code 0. The exit code is always returned as it was.
- A series counts as converted only when its `<base>.conversion.json` has status `ok`. A file on disk without
  that record is reported as `NO_RECORD`, not as converted.
- A job that was cancelled, or that ended without an exit code, is reported as `cancelled` or `lost`.

## Install

Vendor-file conversion needs Java and the Bio-Formats jar, which pip cannot install. Install ImProc 1.3.0 the
way its own `docs/INSTALL.md` describes (a clone at the tag `v1.3.0`, its conda environment, an editable
install), and put this server into the same environment:

```bat
git clone --branch v1.3.0 --depth 1 https://github.com/reillyperovich/ImProc.git
cd ImProc
conda env create -f environment-lmproc.yml
conda activate lmproc
python -m pip install --no-deps -e .
cd ..

git clone https://github.com/PerovichLabs/ImProc_MCP.git
cd ImProc_MCP
python -m pip install .
```

`--no-deps` keeps the package versions that conda pinned. Keep the ImProc folder: the environment runs ImProc
from it. Because that folder is a git clone, ImProc writes its commit into `run.log` and into every conversion
record.

With micromamba instead of conda, no environment needs to be activated:

```bat
git clone --branch v1.3.0 --depth 1 https://github.com/reillyperovich/ImProc.git
micromamba create -p <prefix> -f ImProc\environment-lmproc.yml
micromamba run -p <prefix> python -m pip install --no-deps -e ImProc
git clone https://github.com/PerovichLabs/ImProc_MCP.git
micromamba run -p <prefix> python -m pip install .\ImProc_MCP
```

`<prefix>` is the folder the environment is made in. The server is then `<prefix>\Scripts\improc-mcp.exe`
(`<prefix>/bin/improc-mcp` on Linux), and the commands below are run as `micromamba run -p <prefix> ...`.

Without a clone of ImProc: `python -m pip install --no-deps -r requirements-improc.txt` in the environment
installs the same tag from GitHub into the environment's packages. ImProc then cannot tell its commit:
`run.log` reads `lmproc 1.3.0 git None` and the conversion records hold no commit. Use this only where that is
acceptable. The ImProc version is named in two places, the `--branch v1.3.0` above and the one line of
`requirements-improc.txt`.

Check the installation:

```bat
improc-mcp --version
python -m lmproc --help
```

Without the conda environment (pip only) the server starts and the tools that need no Java work
(`improc_verify_output`, `improc_read_records`, the job tools); a catalogue or conversion then ends with ImProc's
exit code 2. `improc_environment` says which of Java and Bio-Formats is missing.

## Start

```bat
improc-mcp --root D:\microscopy --root E:\archive
```

| Option | Environment variable | Meaning |
|---|---|---|
| `--root FOLDER` (repeatable) | `IMPROC_MCP_ROOTS` (separated by `;` on Windows, `:` elsewhere) | Folders the server may use. At least one is required. |
| `--state-dir FOLDER` | `IMPROC_MCP_STATE_DIR` | Where the server keeps its job records. Default `~/.improc-mcp/jobs`. |
| `--python PATH` | `IMPROC_MCP_PYTHON` | The Python that has ImProc. Default: the Python that runs the server. |

Every path given to a tool must be absolute and lie inside a root, after links are resolved. The paths inside a
configuration file (`sources`, `output_root`, `work_dir`, `config_dir`) are checked the same way before ImProc is
started. One exception: the path of an `analysis_config` named in a configuration is not checked.

### Client configuration

For a client that reads a `mcpServers` block (path of the environment's `improc-mcp` as installed on your
computer):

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

On Linux the command is `<conda>/envs/lmproc/bin/improc-mcp`; for an environment made with `-p <prefix>` it is
`<prefix>\Scripts\improc-mcp.exe` or `<prefix>/bin/improc-mcp`. The server speaks MCP over standard input and
output; it opens no network port.

A client starts this program by its path. The environment is not activated, and a client built on the MCP SDK
passes on only a few environment variables (on Windows among them `PATH`, `TEMP`, `USERPROFILE`, `APPDATA` and
`SYSTEMROOT`), not the ones of the shell you work in. This is enough: ImProc looks for Java and the Bio-Formats
jar inside the environment its Python belongs to, not in the activated one. Whatever else must be set
(`IMPROC_MCP_ROOTS`, `IMPROC_MCP_STATE_DIR`, ImProc's `LMPROC_BF_JAR` and `LMPROC_JVM`) goes into the `env`
block of the client's configuration, next to `command` and `args`. Call `improc_environment` once from the
client: it reports what the server finds when started that way.

## Tools

| Tool | What it does | ImProc command |
|---|---|---|
| `improc_environment` | Versions, roots, and whether Java and Bio-Formats are found | (lookup, Java is not started) |
| `improc_new_config` | Writes a run configuration from ImProc's template; never overwrites | `python -m improc templates lmproc` |
| `improc_catalog` | Lists files and series and what a conversion would do; converts nothing | `python -m lmproc --config ... --steps catalog` |
| `improc_convert` | Starts a run of the given steps in the background, by default `catalog,convert` (`steps`, `jobs`, `match`, `match_base`, `limit`, `force`) | `python -m lmproc --config ... --steps ... [--jobs N]` |
| `improc_verify_output` | Hashes every file of an output folder against its manifests; no Java | `python -m improc verify <folder>` |
| `improc_verify_series` | Checks one OME-TIFF against one series of a vendor file | `python -m lmproc verify --source ... --series n --ome-tiff ... --out ...` |
| `improc_qa` | ImProc's check that every series in scope was converted and analysed, after a run of `catalog,convert,render,analyse` | `python -m lmproc.tools.qa_full_run` |
| `improc_job_status` | State of a job now, with the last lines of the console and of `run.log` | |
| `improc_job_result` | Waits a short time for a job to end, then returns state, exit code and series counts | |
| `improc_list_jobs` | Jobs known to the server, newest first | |
| `improc_cancel_job` | Stops a running job | |
| `improc_read_records` | Reads `summary.json`, `conversion_log.csv`, a `<base>.conversion.json`, `catalog_files.csv`, `catalog_series.csv`, `run.log`, `run_config.used.yaml`, report tables | |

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
  the client's Job Object. A job records how it was started under `start` (`method`: `breakaway`, `wmi` or
  `child`; `session` on Linux and macOS). `child` means that neither way worked: the job is then an ordinary
  child process, ends when the client closes, and says so under `start.warning`.
- Only one job at a time may use a `work_dir`. While a command runs, the process that runs it holds a lock on
  `.improc_mcp_job.lock.tmp` in the `work_dir`, so a second start is refused also when the first job is shown
  as `lost` but its command still runs. A run of ImProc started by hand, without this server, is not seen. On
  Windows the lock ends with the process that watches the command, on Linux and macOS with the command itself.
- States: `running`, `finished` (with ImProc's exit code), `cancelled`, `lost` (ended without an exit code, for
  example because the computer was shut down; treat it as failed).
- A run that is started again skips the series ImProc already verified, as ImProc does.

### Exit codes

Passed through from ImProc, with the meaning as text in `exit_code_meaning`.

| Command | 0 | 1 | 2 |
|---|---|---|---|
| catalogue, conversion | every requested step ran, no item failed | an item failed, nothing was selected, or the run stopped with an error | wrong command line or configuration, or the run could not start (for example no Java or Bio-Formats) |
| `improc_verify_output` | every listed file matches | a file differs or is missing | nothing was checked |
| `improc_verify_series` | verified | not verified | nothing was checked |
| `improc_qa` | every series in scope converted and analysed | at least one was not, or the scope is empty | nothing was checked |

### Limits

- `jobs` is the number of source files converted at the same time, each in its own process with its own Java
  virtual machine (ImProc's `--jobs`; the number of workers is the smaller of `jobs` and the number of files).
  It does not split the series of one file: one large file with many series uses one worker whatever `jobs` is.
  Memory use is that of one conversion times the number of workers, and `run.log` shows the lines of a later
  file only when the earlier files are done.
- `reports/summary.json` and `reports/conversion_log.csv` are written by ImProc's report step. The default steps
  of `improc_convert` (`catalog,convert`) do not write them; `improc_read_records` with `what=summary` or
  `conversion_log` then says so. `what=series_status` needs only the conversion records.
- Tables are returned at most 500 rows per call (`offset`, `limit`).
- `improc_read_records` with `what=series_record` leaves out the per-plane lists unless `full=true`.

## Tests

```bat
python -m pip install -e ".[test]"
python -m pytest
```

The tests need neither ImProc nor Java, and they also pass in the environment that has ImProc (one test, of a
Python without ImProc, is skipped there). They run the server against a stand-in for ImProc's command line
(`tests/fake_improc`) that writes records of the same names and layout and returns the same exit codes, on
made-up files. They test this server: the root check, the jobs, the reading of records and the pass-through of
exit codes. They do not test ImProc and they read no vendor file. Continuous integration runs them on Linux and
Windows.

## Licence

Apache-2.0, see [LICENSE](LICENSE). ImProc is a separate work under its own licence.
