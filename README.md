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

Vendor-file conversion needs Java and the Bio-Formats jar, which pip cannot install. Use ImProc's conda
environment and put this server into the same environment:

```bat
git clone https://github.com/reillyperovich/ImProc.git
cd ImProc
git checkout a7fa472077494968eeda88eb8bbc22c19e34fca3
conda env create -f environment-lmproc.yml
conda activate lmproc
cd ..

git clone https://github.com/PerovichLabs/ImProc_MCP.git
cd ImProc_MCP
python -m pip install --no-deps -r requirements-improc.txt
python -m pip install .
```

`requirements-improc.txt` holds the one line that fixes the ImProc version. `--no-deps` keeps the package
versions that conda pinned.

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

On Linux the command is `<conda>/envs/lmproc/bin/improc-mcp`. The server speaks MCP over standard input and
output; it opens no network port.

## Tools

| Tool | What it does | ImProc command |
|---|---|---|
| `improc_environment` | Versions, roots, and whether Java and Bio-Formats are found | (lookup, Java is not started) |
| `improc_new_config` | Writes a run configuration from ImProc's template; never overwrites | `python -m improc templates lmproc` |
| `improc_catalog` | Lists files and series and what a conversion would do; converts nothing | `python -m lmproc --config ... --steps catalog` |
| `improc_convert` | Starts a conversion in the background (`jobs`, `match`, `match_base`, `limit`, `force`) | `python -m lmproc --config ... --steps ... [--jobs N]` |
| `improc_verify_output` | Hashes every file of an output folder against its manifests; no Java | `python -m improc verify <folder>` |
| `improc_verify_series` | Checks one OME-TIFF against one series of a vendor file | `python -m lmproc verify --source ... --series n --ome-tiff ... --out ...` |
| `improc_qa` | ImProc's check that every series in scope was converted and analysed | `python -m lmproc.tools.qa_full_run` |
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
- Only one job at a time may use a `work_dir`.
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

- With `jobs` greater than 1, memory use is `jobs` times that of one conversion, and `run.log` shows the lines of
  a later file only when the earlier files are done.
- Tables are returned at most 500 rows per call (`offset`, `limit`).
- `improc_read_records` with `what=series_record` leaves out the per-plane lists unless `full=true`.

## Tests

```bat
python -m pip install -e ".[test]"
python -m pytest
```

The tests need neither ImProc nor Java. They run the server against a stand-in for ImProc's command line
(`tests/fake_improc`) that writes records of the same names and layout and returns the same exit codes, on
made-up files. They test this server: the root check, the jobs, the reading of records and the pass-through of
exit codes. They do not test ImProc and they read no vendor file. Continuous integration runs them on Linux and
Windows.

## Licence

Apache-2.0, see [LICENSE](LICENSE). ImProc is a separate work under its own licence.
