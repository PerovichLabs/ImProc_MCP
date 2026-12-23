# ImProc MCP server 0.1.0: what it holds and what was tested

This file was written before the release. The page of the release says what
was run at the tagged commit itself.

## What it is

A Model Context Protocol server (stdio) for ImProc 1.3.1. It runs ImProc
through its documented command line, so the outputs and records are those of
ImProc, and it passes ImProc's exit codes and failures on unchanged. A series
is reported as converted only when ImProc's own record says it was verified.
File access is confined to the roots given at the start.

Tools: `improc_environment`, `improc_new_config`, `improc_catalog`,
`improc_convert`, `improc_qa`, `improc_job_status`, `improc_job_result`,
`improc_list_jobs`, `improc_cancel_job`, `improc_verify_output`,
`improc_verify_series`, `improc_read_records`, `improc_check_sources`. See the README for each.

## ImProc version and how it is installed

The server is for ImProc 1.3.1 (tag `v1.3.1`; on PyPI as
`improc-microscopy==1.3.1`). Every test listed under "Tested" below that
names ImProc 1.3.0 ran with the server as it was for ImProc 1.3.0.

- The documented and tested install is a clone of ImProc at the tag with an
  editable install, into the environment made from ImProc's
  `environment-lmproc.yml`. Only this route puts the commit into ImProc's
  records (`run.log`, and `versions.git_commit` in each `conversion.json`).
  `git` must be on the `PATH` the server is started with.
- `requirements-improc.txt` installs the same version from PyPI without a
  clone. The records then hold the version but no commit (`git None`). This
  route is not run in the tests.

Java and Bio-Formats come from the environment file in both cases; pip alone
does not provide them.

## Tested

Points 1 and 2 ran on hosted continuous integration runners, Linux and
Windows; points 3 and 4 on a Windows workstation.

The tested commit of the server's code is
`ba0cb7facd7119b7b4bc461f795cbc8712ad4747b0608c985e2f1942395e7fd8`
(point 4), with ImProc 1.3.0. A later change to the code is listed here, so
that it can be tested before a release.

Changes to the server's code after that commit, all for ImProc 1.3.1. They were
tested at commit
`38e30f014b9afdef3630918b1f4dec4363571656d94831db2af6b810d223e800` on two
Windows workstations with the Python code of ImProc 1.3.1 (every step
passed), except the two under "After 38e30f01" below:

- `__init__.py`: the server is for ImProc 1.3.1. `improc_environment` reports
  another version as a problem; the server does not refuse it.
- `records.py`, `api.py`: the status `REFUSED_INCOMPLETE_SOURCE` is read and
  explained as an incomplete source file, not as a failed conversion. The
  answer of a catalogue or conversion job holds `source_check` and
  `plain_success`; `plain_success` is false when a series with status ok
  came from a source file marked "ends in zeros", "not closed" or
  "incomplete". `ok` and `exit_code` remain those of ImProc.
- `improc_read_records`: `source_check` in `overview`, `summary` and
  `series_status`; new values of `what`: `source_checks`, `failed_outputs`
  (the `_failed` folders), `superseded` (the `_superseded` folders).
- `improc_verify_output`: new argument `include_superseded`; the meaning of
  exit code 1 names a file that a later run moved.
- New tool `improc_check_sources`
  (`python -m lmproc.tools.check_sources <paths> [--counts]`, reads only).
- `server.py`: the tool descriptions and the instructions say the above.

After 38e30f01 (tested against the tests' stand-in for ImProc and, on Linux,
with the real ImProc 1.3.1 on one small Leica file; not on a workstation):

- `api.py`, `records.py`: while a catalogue or conversion job is running,
  `series.verified_ok`, `not_verified` and `by_status` count only the
  conversion records written since the job started; the records of earlier
  runs are counted apart in `series.records_of_earlier_runs`, and
  `series.note` says so. After the job has ended the counts are as before
  (every record), and the note says that they include earlier runs.
  The times are known to the whole second. A record of the second in which
  the job started counts as one of an earlier run: a running job may count
  a record of its own late, but never an earlier one as its own
  (`records.written_since`; changed after b96534d6, where such a record
  counted as the job's own).
- `api.py`, `records.py`: when `catalog_files.csv` lists files of
  `file_class` `unreadable`, the answer of the job and
  `improc_read_records` `what=overview` hold `unreadable_source_files`
  (paths and reasons) and suggest `improc_check_sources`; with exit code 1,
  `exit_code_meaning` names them.
- `server.py`: the tool descriptions and the instructions say this.
- `api.py`, `records.py`: an answer of `improc_read_records` holds no more
  rows than about 40,000 characters, and names the next row in `next_offset`.
  Before, 50 rows of `catalog_series` came to 170,000 characters, which
  Claude Code does not pass on to a model.
- `api.py`: when the Python that is to run ImProc has no ImProc, a tool that
  would run it refuses and says so. Before, `improc_verify_output` and
  `improc_check_sources` ended with exit code 1, which reads as a failed check.
- `server.py`: every tool has a title and hints (reads only, may replace,
  stays on this computer), which clients use to decide when to ask.

1. The server's own tests against a stand-in for ImProc (no Java needed),
   with Python 3.11 and 3.13, and the same tests in ImProc's environment.
   The tests with the real ImProc are skipped here, and the test of an
   environment without ImProc is skipped in ImProc's environment.
2. The real ImProc 1.3.0, in the environment built from
   `environment-lmproc.yml` at the tag (Python 3.11, Bio-Formats 8.0.0,
   OpenJDK 17), driven through the MCP Python SDK client over stdio, on one
   small public Leica LIF file with 3 series (2 MB): 10 tests passed on both
   systems. They cover
   - `improc_environment` (versions, Java and Bio-Formats found);
   - `improc_new_config`;
   - `improc_catalog`, `improc_convert`, `improc_job_status` and
     `improc_job_result`: 3 series converted, each verified by ImProc;
   - `improc_read_records`: run log, series list, the conversion record with
     the commit of the tag;
   - `improc_verify_output` and `improc_verify_series` (43 checks, 0 failed),
     and that an output file changed afterwards is reported as a failure;
   - `improc_cancel_job` on a running conversion, and that the next run on
     the same work folder is then not refused;
   - a job that goes on and finishes after the client is closed, with
     `start.method` in `job.json`. On the Windows runner the method was
     `wmi`; the breakaway start is refused there. On Linux it was `session`.

3. A Windows workstation, at commit
   `99063134448b68b5a1ecade4f225f6c31cb791fe790878e44af8a0eeb3a20380`,
   with the real ImProc 1.3.0 and real public vendor files: 5 files with 19
   series, through the MCP Python SDK client and a plain stdio client, 29
   jobs, all started through WMI. Every test that could run passed:
   - a job went on and finished after the client was closed
     (`start.method` `wmi`), 19 of 19 series verified;
   - a second server was refused a job on a work folder in use;
   - a work folder with a path of 287 characters converted, with
     `LongPathsEnabled` = 1.

4. The same workstation again, at commit
   `ba0cb7facd7119b7b4bc461f795cbc8712ad4747b0608c985e2f1942395e7fd8`,
   with ImProc 1.3.0 (tag `v1.3.0`) and the MCP Python SDK 2.4.1. Every step
   passed:
   - a mapped drive letter is kept in the answer, in the configuration and
     in ImProc's records; the conversion from it converted 2 of 2 series and
     the output verified;
   - paths in the forms `\\?\X:\...` and `\\?\UNC\...` are accepted and
     written without the prefix;
   - a junction that leads outside the roots is refused (exit code 3); a
     junction that stays inside is accepted and shown with its own path;
   - with a root given as a mapped drive letter, the root and the state
     folder are shown as given;
   - a job started through the SDK client went on after the client was
     closed: 19 of 19 series, exit code 0, `start.method` `wmi`, the first
     line of `run.log` 4 s after the call;
   - the server's tests: 39 passed, 12 skipped without the real ImProc; with
     it 49 passed, 2 skipped (no right to make symbolic links; the test of
     an environment without ImProc, because ImProc is installed there).

   The start time of up to 300 s (below) was part of this commit, but a
   start that slow did not occur on the workstation.

### Found by the run with the real ImProc and corrected

- On Windows the first start of a job took about 30 s. The server showed a
  job without a heartbeat as `lost` after 30 s, so a job that was running was
  shown as lost. A job that has not yet reported is now shown as `running`
  with a note for up to 300 s; after its first heartbeat the limit of 30 s
  applies as before.

### Found by the workstation test and corrected

- A path on a mapped drive letter was written into the configuration as its
  network path, and a path through a junction or link as its target. Paths
  are now written and shown as given (made absolute and normalised); the
  resolved path is used only for the check against the roots.
- A path in the `\\?\` form inside a root was refused as outside the roots.
  The prefix (also `\\?\UNC\`) is now removed before the check.
- A junction that leads out of a root is refused; this now has a test that
  runs on Windows without a special right.

## Not tested

- Desktop client applications. The MCP Python SDK client, a plain stdio client
  and, on Linux, Claude Code 2.1.357 and the MCP Inspector 2.20.0 were used;
  Claude Desktop, VS Code and Cursor were not run, and their configuration
  examples follow their documentation.
- Windows systems where WMI process creation is forbidden by policy. If
  neither the breakaway nor the WMI start works, the job is started as a
  child, `job.json` says so, and the job ends when the client is closed.
- Windows with `LongPathsEnabled` = 0: paths over 260 characters may fail
  without a clear reason. The `\\?\` prefix is removed by the server, so it
  does not help there.
- A drive that was mapped in another session than the one the server runs
  in.
- A conversion through a junction, or from a configuration that holds paths
  in the `\\?\` form.
- Removable drives, as source, output or state folder.
- Large files, files with many series, and long conversions (hours). The
  hosted runners read one Leica LIF file only.
- `jobs` above 1.
- `improc_convert` with the render, analyse and report steps, `improc_qa`
  and `improc_list_jobs`, against the real ImProc (only against the
  stand-in).
- The install from PyPI (`requirements-improc.txt`).
- macOS.

## Known limits

- One job at a time on a work folder; a second one is refused.
- A job that is `lost` may still be running; the lock file in the work
  folder tells.
- The server holds no state besides the job folders in its state folder.
