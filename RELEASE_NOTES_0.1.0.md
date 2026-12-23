# ImProc MCP server 0.1.0: release notes (draft)

Not yet released. This file says what version 0.1.0 holds, what has been
tested and what has not.

## What it is

A Model Context Protocol server (stdio) for ImProc 1.3.0. It runs ImProc
through its documented command line, so the outputs and records are those of
ImProc, and it passes ImProc's exit codes and failures on unchanged. A series
is reported as converted only when ImProc's own record says it was verified.
File access is confined to the roots given at the start.

Tools: `improc_environment`, `improc_new_config`, `improc_catalog`,
`improc_convert`, `improc_qa`, `improc_job_status`, `improc_job_result`,
`improc_list_jobs`, `improc_cancel_job`, `improc_verify_output`,
`improc_verify_series`, `improc_read_records`. See the README for each.

## ImProc version and how it is installed

The server is for ImProc 1.3.0 (tag `v1.3.0`, commit
`2d8ebdc4a05fea46ad7ebf7b9a03a46e53071dcd`; on PyPI as
`improc-microscopy==1.3.0`).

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
Windows; point 3 on a Windows workstation.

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

   Later commits were not run on the workstation. These are the start time
   of up to 300 s (below), and the handling of paths as given, of the prefix
   `\\?\` and of junctions (next section), which have run on the hosted
   runners only.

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

- On the Windows workstation: client applications other than the MCP Python
  SDK client and a plain stdio client; WMI forbidden by policy;
  `LongPathsEnabled` = 0; the install from PyPI. The corrections of the
  section above were made after that test.
- Long paths on Windows with `LongPathsEnabled` off: paths over 260
  characters may fail without a clear reason. The `\\?\` prefix is removed
  by the server, so it does not help there.
- Network drives and removable drives, as source, output or state folder.
- Windows systems where WMI process creation is restricted by policy. If
  neither the breakaway nor the WMI start works, the job is started as a
  child, `job.json` says so, and the job ends when the client is closed.
- Client applications. Only the MCP Python SDK client was used; Claude
  Desktop and the MCP Inspector were not run, and the configuration examples
  in the README follow their documentation.
- Vendor formats other than Leica LIF, large files, files with many series,
  and long conversions (hours).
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
