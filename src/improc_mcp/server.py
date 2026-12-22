# SPDX-License-Identifier: Apache-2.0
"""
improc-mcp -- ImProc as a Model Context Protocol server (stdio).

    improc-mcp --root <folder> [--root <folder> ...] [--state-dir <folder>] [--python <python of ImProc>]

Exit code 2: no usable root folder, nothing was started.
"""
from __future__ import annotations

import argparse
import functools
import os
import sys

import anyio
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from . import IMPROC_VERSION, __version__
from .api import Api, Refused
from .jobs import JobError
from .records import RecordError
from .roots import OutsideRoots, Roots

INSTRUCTIONS = f"""\
This server runs ImProc {IMPROC_VERSION} (conversion of microscope vendor files to verified OME-TIFF) through \
ImProc's own command line, and reads the records ImProc writes.

Order of work: improc_environment (is Java and Bio-Formats there?) -> improc_new_config (or an existing \
configuration file) -> improc_catalog -> improc_convert -> improc_job_status / improc_job_result until the job has \
ended -> improc_read_records -> improc_verify_output.

Rules for reporting to a person:
- "ok" is true only when ImProc ended with exit code 0. Give the exit code and its meaning as returned; do not \
describe a run with another exit code, a cancelled run or a lost run as successful or partly successful.
- A series is converted and verified only if its record has status "ok" (verified: true). A file on disk without \
that record is not a converted series.
- A conversion takes minutes to hours. A tool call returns after wait_seconds at the latest with state "running"; \
ask again later. A running job goes on when this server or its client is closed (its record says under \"start\" if \
it could not be started that way).
- All paths are absolute and must lie inside the root folders this server was started with.
"""


def build(api: Api) -> MCPServer:
    mcp = MCPServer("improc", instructions=INSTRUCTIONS, version=__version__)

    async def call(fn, *args, **kwargs):
        try:
            return await anyio.to_thread.run_sync(functools.partial(fn, *args, **kwargs))
        except (Refused, OutsideRoots, JobError, RecordError) as err:
            raise ToolError(str(err)) from err

    @mcp.tool()
    async def improc_environment() -> dict:
        """Versions of this server and of ImProc, the root folders, and whether ImProc's environment has Java
        and Bio-Formats (looked up without starting Java). Call this first."""
        return await call(api.environment)

    @mcp.tool()
    async def improc_new_config(config_file: str, sources: list[str], output_root: str, timezone: str,
                                work_dir: str | None = None, config_dir: str | None = None) -> dict:
        """Write a new run configuration: ImProc's own template with the five required lines filled in
        (sources, output_root, work_dir, config_dir, timezone). Never overwrites a file. work_dir defaults to
        <output_root>/_pipeline, config_dir to the folder of config_file. timezone is an IANA name: the zone the
        microscope computers were set to. output_root must lie outside every source folder."""
        return await call(api.new_config, config_file, sources, output_root, timezone, work_dir, config_dir)

    @mcp.tool()
    async def improc_catalog(config_file: str, wait_seconds: float = 20) -> dict:
        """Catalogue the source folders of a configuration (python -m lmproc --steps catalog): which files and
        series there are and what a conversion would do with each. Converts nothing. Needs Java and Bio-Formats.
        Returns a job; read the tables with improc_read_records (catalog_files, catalog_series)."""
        return await call(api.catalog, config_file, wait_seconds)

    @mcp.tool()
    async def improc_convert(config_file: str, steps: str = "catalog,convert", jobs: int | None = None,
                             match: str | None = None, match_base: str | None = None, limit: int | None = None,
                             force: bool = False, wait_seconds: float = 20) -> dict:
        """Start a conversion (python -m lmproc --config ... --steps ...) in the background and return its job.
        steps: comma-separated from catalog, convert, render, analyse, report. The default writes no
        reports/summary.json and no reports/conversion_log.csv: the report step writes them.
        jobs: source files converted at the same time, each in its own process with its own Java virtual
        machine (ImProc's --jobs; workers = the smaller of jobs and the number of files). It does not split
        the series of one file: one file with many series uses one worker whatever jobs is. Memory use is that
        of one conversion times the number of workers. match / match_base / limit restrict the series, as
        ImProc's options --match, --match-base, --limit do. force converts again what is already converted.
        A run that is started again skips the series already verified. Exit code 1 means at least one series
        failed: read which with improc_read_records what=series_status."""
        return await call(api.convert, config_file, steps, jobs, match, match_base, limit, force, wait_seconds)

    @mcp.tool()
    async def improc_verify_output(target: str, include_superseded: bool = False,
                                   wait_seconds: float = 20) -> dict:
        """Check an output folder (or one improc_manifest.json) against its manifests
        (python -m improc verify): every listed file is hashed again. Exit code 0: all match; 1: a file differs
        or is missing (the console lines name them); 2: nothing was checked. Needs no Java. Returns a job."""
        return await call(api.verify_output, target, include_superseded, wait_seconds)

    @mcp.tool()
    async def improc_verify_series(source: str, series: int, ome_tiff: str, out: str,
                                   jvm_heap: str | None = None, wait_seconds: float = 20) -> dict:
        """Check one OME-TIFF against one series (0-based) of a vendor file, plane by plane
        (python -m lmproc verify). out: a folder for the verification record, outside the source folder.
        Exit code 0: verified; 1: not verified; 2: nothing was checked. Needs Java and Bio-Formats."""
        return await call(api.verify_series, source, series, ome_tiff, out, jvm_heap, wait_seconds)

    @mcp.tool()
    async def improc_qa(config_file: str, match: str | None = None, match_base: str | None = None,
                        limit: int | None = None, wait_seconds: float = 20) -> dict:
        """Run ImProc's check of a full run (python -m lmproc.tools.qa_full_run): was every series in scope
        converted and analysed. It is meant for a run of the steps catalog, convert, render, analyse; the report
        step is not needed. Returns a job."""
        return await call(api.qa, config_file, match, match_base, limit, wait_seconds)

    @mcp.tool()
    async def improc_job_status(job_id: str, tail_lines: int = 15) -> dict:
        """State of a job now, without waiting: running, finished (with ImProc's exit code), cancelled, or lost
        (ended without an exit code: failed). With the last lines of the console and of run.log. With more
        than one job at a time, run.log shows the lines of a later file only when the earlier files are done."""
        return await call(api.job_status, job_id, tail_lines)

    @mcp.tool()
    async def improc_job_result(job_id: str, wait_seconds: float = 20, tail_lines: int = 40) -> dict:
        """Wait up to wait_seconds (50 at most) for a job to end, then return its state, exit code, the meaning
        of the exit code, the last lines of its output and, for a conversion, the count of series by the status
        in their conversion records."""
        return await call(api.job_result, job_id, wait_seconds, tail_lines)

    @mcp.tool()
    async def improc_list_jobs(limit: int = 20) -> dict:
        """The jobs this server knows, newest first, including those started before it was last closed."""
        return await call(api.list_jobs, limit)

    @mcp.tool()
    async def improc_cancel_job(job_id: str) -> dict:
        """Stop a running job. The series in work count as failed and the next run converts them again."""
        return await call(api.cancel_job, job_id)

    @mcp.tool()
    async def improc_read_records(config_file: str, what: str = "overview", name: str | None = None,
                                  offset: int = 0, limit: int = 50, full: bool = False) -> dict:
        """Read the records ImProc wrote for the run of a configuration. what:
        overview (which records exist, series counted by record status);
        series_status (per series to convert: status of its conversion.json, verified true only for "ok";
          name = one status to list, for example FAILED_VERIFICATION or NO_RECORD);
        series_record (name = out_base: the <base>.conversion.json; full=true adds the per-plane lists);
        summary (reports/summary.json); conversion_log (reports/conversion_log.csv): both are written by the
          report step only, not by the default steps catalog,convert of improc_convert;
        catalog_files; catalog_series; run_log (last `limit` lines); run_config (run_config.used.yaml);
        reports (file list); report_table (name = a .csv in reports).
        Tables are returned as written, `limit` rows from `offset` (500 rows at most)."""
        return await call(api.read_records, config_file, what, name, offset, limit, full)

    return mcp


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="improc-mcp", description="ImProc as a Model Context Protocol server (stdio)")
    ap.add_argument("--root", action="append", default=[], metavar="FOLDER",
                    help="folder the server may read and write (repeat for more); also from IMPROC_MCP_ROOTS, "
                         f"separated by '{os.pathsep}'")
    ap.add_argument("--state-dir", default=os.environ.get("IMPROC_MCP_STATE_DIR")
                    or os.path.join(os.path.expanduser("~"), ".improc-mcp", "jobs"),
                    help="folder for the job records of this server (default ~/.improc-mcp/jobs)")
    ap.add_argument("--python", default=os.environ.get("IMPROC_MCP_PYTHON") or sys.executable,
                    help="the Python that has ImProc installed (default: the one running this server)")
    ap.add_argument("--version", action="version", version=f"improc-mcp {__version__} (for ImProc {IMPROC_VERSION})")
    args = ap.parse_args(argv)
    folders = args.root + [f for f in os.environ.get("IMPROC_MCP_ROOTS", "").split(os.pathsep) if f.strip()]
    try:
        roots = Roots(folders)
    except ValueError as err:
        print(f"improc-mcp: not started: {err}. Name at least one existing folder with --root.", file=sys.stderr)
        return 2
    build(Api(roots, args.state_dir, args.python)).run()
    return 0


if __name__ == "__main__":
    sys.exit(main())
