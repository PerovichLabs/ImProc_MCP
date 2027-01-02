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
from mcp.types import ToolAnnotations

from . import IMPROC_VERSIONS, __version__
from .api import Api, Refused
from .jobs import JobError
from .records import RecordError
from .roots import OutsideRoots, Roots

# Claude Code passes on the first 2,048 characters of this text and of the description of each tool, and no more.
INSTRUCTIONS = f"""\
This server runs ImProc {" or ".join(IMPROC_VERSIONS)} (microscope vendor files to verified OME-TIFF) through its \
command line and reads its records.

Order: improc_environment -> improc_check_sources (optional) -> improc_new_config (or an existing file) -> \
improc_catalog -> improc_convert -> improc_job_result until the job has ended -> improc_read_records -> \
improc_verify_output. A conversion can take hours: ask again later while "state" is "running". All paths are \
absolute, inside the roots.

Reporting to a person:
- Give exit_code and exit_code_meaning as returned. "ok" is true only for exit code 0; any other code, a cancelled or \
a lost run is no success, not even a partial one.
- A series is converted only if its record has status "ok" (verified: true). A file without it does not count.
- "plain_success": false with exit code 0: every NOT A PLAIN SUCCESS in exit_code_meaning is a reason; give all. \
source_check.to_look_at = planes can be missing or wrong despite status ok: name the files (also those in notes), to \
compare with the originals. "warnings": pass them on, with the advice; they can be about images of an earlier run.
- REFUSED_INCOMPLETE_SOURCE, source_check.incomplete = source file cut short, without a file of it or unusable (reason): \
copy it again, unless done since, or do what reason says.
- Name what the catalogue left out, for it is in no count: unreadable_source_files, folders_not_read, \
source_files_without_pixel_data, source_files_taken_for_thumbnails, series_without_a_date, series_with_too_long_paths, \
series_left_out; of files_left_out the images in formats ImProc does not take.
- NO_RECORD after exit code 1 can be an error only in run.log: improc_read_records what=run_log, name=ERROR.
- While a conversion runs, "series" counts the records written since its start; records_of_earlier_runs are not its \
results, waiting_output_moved_aside no failures. With "later_run" the counts are of now, not of that job.
- "This is not a result" = the check stopped before its end: say so, and nothing about files no console line names.
"""


def hints(title: str, read_only: bool, destructive: bool = False, idempotent: bool = False) -> dict:
    """Title and hints of a tool, for clients that ask a person before a tool runs; they enforce nothing.
    read_only: no image, output, table or configuration changes (the server's own job record does not count).
    destructive: something that exists is replaced or stopped, also where ImProc keeps the earlier file in
    _superseded. open_world is false everywhere: no tool reaches beyond this computer."""
    return {"title": title, "annotations": ToolAnnotations(
        title=title, read_only_hint=read_only, destructive_hint=destructive and not read_only,
        idempotent_hint=idempotent or read_only, open_world_hint=False)}


def build(api: Api) -> MCPServer:
    mcp = MCPServer("improc", instructions=INSTRUCTIONS, version=__version__)

    async def call(fn, *args, **kwargs):
        try:
            return await anyio.to_thread.run_sync(functools.partial(fn, *args, **kwargs))
        except (Refused, OutsideRoots, JobError, RecordError) as err:
            raise ToolError(str(err)) from err
        except Exception as err:                       # any other: without this the client is told no reason
            raise ToolError(f"{type(err).__name__}: {err}") from err

    @mcp.tool(**hints("Check the ImProc installation", read_only=True))
    async def improc_environment() -> dict:
        """Versions of this server and of ImProc, the root folders, whether ImProc's environment has Java and
        Bio-Formats (looked up without starting Java), whether its NumPy can calculate, and for which file types ImProc
        cannot confirm the pixels with a second reader here (second_readers_missing). Call this first, and again after a
        run that crashed."""
        return await call(api.environment)

    @mcp.tool(**hints("Write a new run configuration", read_only=False))
    async def improc_new_config(config_file: str, sources: list[str], output_root: str, timezone: str,
                                work_dir: str | None = None, config_dir: str | None = None) -> dict:
        """Write a new run configuration: ImProc's own template with the five required lines filled in
        (sources, output_root, work_dir, config_dir, timezone). Never overwrites a file. work_dir defaults to
        <output_root>/_pipeline, config_dir to the folder of config_file. timezone is an IANA name: the zone the
        microscope computers were set to. output_root, work_dir and config_dir must lie outside every source
        folder, or ImProc refuses each run: a config_file beside the images needs a config_dir elsewhere. No source
        folder may lie inside output_root: ImProc leaves out the subfolders of such a source folder. Give each
        configuration an output_root of its own. No tool changes a configuration later: a person edits the file."""
        return await call(api.new_config, config_file, sources, output_root, timezone, work_dir, config_dir)

    @mcp.tool(**hints("Catalogue the source folders", read_only=False, destructive=True))
    async def improc_catalog(config_file: str, wait_seconds: float = 20) -> dict:
        """Catalogue the source folders of a configuration (python -m lmproc --steps catalog): which files and
        series there are and what a conversion would do with each. Converts nothing. Needs Java and Bio-Formats.
        Returns a job; read the tables with improc_read_records (catalog_files, catalog_series)."""
        return await call(api.catalog, config_file, wait_seconds)

    @mcp.tool(**hints("Convert to verified OME-TIFF", read_only=False, destructive=True))
    async def improc_convert(config_file: str, steps: str = "catalog,convert", jobs: int | None = None,
                             match: str | None = None, match_base: str | None = None, limit: int | None = None,
                             force: bool = False, wait_seconds: float = 20) -> dict:
        """Start a conversion (python -m lmproc --config ... --steps ...) in the background and return its job.
        steps: comma-separated from catalog, convert, render, analyse, report. The default writes no
        reports/summary.json and no reports/conversion_log.csv: the report step writes them.
        jobs: source files converted at the same time, each in its own process with its own Java virtual
        machine; the series of one file are not split. Memory use: one conversion times the workers.
        match: a regular expression (no * or ? wildcard), searched anywhere in the path of the source file, upper and
        lower case alike; put \\ before . ( ) [ ] + and \\, for example im1\\.czi$. match_base: the same for out_base.
        limit: only the first N series of the selection, also those converted already: for a trial, not for batches.
        force converts again what is already converted; without it verified series are skipped. Exit code 1: a series
        failed, a source file or folder could not be read, an output path is too long, or nothing was selected (the answer
        says which; see improc_read_records what=series_status). A source file that is cut short, lacks a file that
        belongs to it or cannot be converted as it is (see reason) is refused as a whole, status
        REFUSED_INCOMPLETE_SOURCE: copy it again, with all that belongs to it, or do what reason says. A file marked "ends
        in zeros" or "not closed" is converted with status ok, and planes of it can be wrong: the answer then holds
        plain_success false and source_check.to_look_at. Images without an acquisition date are not converted, and the
        exit code does not count them, unless the configuration says undated.action: convert (see
        series_without_a_date)."""
        return await call(api.convert, config_file, steps, jobs, match, match_base, limit, force, wait_seconds)

    @mcp.tool(**hints("Check an output folder against its manifests", read_only=True))
    async def improc_verify_output(target: str, include_superseded: bool = False,
                                   wait_seconds: float = 20) -> dict:
        """Check an output folder (or one improc_manifest.json) against its manifests (python -m improc verify): every
        listed file is hashed again. Exit code 0: all data files match and none is missing (a changed log,
        run_config.used.yaml or source_hashes.csv is only named in the console lines, unless it is empty; before
        ImProc 1.4.1 so was every other run record); 1: a file differs or is missing, since ImProc 1.4.1 also a
        manifest of an earlier run (the console lines name them, and say where a later run moved a replaced file to);
        2: nothing was checked, or the check ended early at a file that cannot be read. Outputs that failed
        (tif/_failed/) are listed and hashed like all others: exit code 0 does not mean that they are good, and one
        that was removed counts as missing. A file that only a manifest of an earlier run (in folders _superseded)
        lists is checked against that one. include_superseded checks every earlier manifest in full: data files that a
        later run replaced are then reported as changed or missing, with exit code 1, and run records that a later run
        wrote again are named. ome_tiffs_not_checked in the answer = OME-TIFFs that no manifest in the folder lists: not
        checked. Needs no Java. Returns a job."""
        return await call(api.verify_output, target, include_superseded, wait_seconds)

    @mcp.tool(**hints("Check source files for being complete", read_only=True))
    async def improc_check_sources(paths: list[str], counts: bool = False, wait_seconds: float = 20) -> dict:
        """Check vendor files for being complete, before a conversion
        (python -m lmproc.tools.check_sources <folder or file> ... [--counts]). paths: folders (searched with
        their subfolders) or files. Reads only, writes nothing, needs no Java. The console lines name each file
        that is INCOMPLETE (cut short, or, since ImProc 1.4.1, without a file or folder that belongs to it, or a whole
        .vsi that ImProc refuses), not readable (ERROR) or marked (WARNING: ends in zeros, not closed, or a doubt about
        a file that is counted as complete), then the counts per file type; counts=true gives the counts only. Exit
        code 0: none found incomplete (marked files and files counted as 'not checked' do not change it: read the
        counts; .oib, before ImProc 1.4.1 also .oir and .oif, and with 1.3.1 also .ims, are checked for zeros at their
        end only); 1: at least one incomplete or not readable, a folder that could not be listed, or no vendor file
        found; 2: nothing was checked. Returns a job."""
        return await call(api.check_sources, paths, counts, wait_seconds)

    @mcp.tool(**hints("Check one OME-TIFF against its source", read_only=False, destructive=True))
    async def improc_verify_series(source: str, series: int, ome_tiff: str, out: str,
                                   jvm_heap: str | None = None, wait_seconds: float = 20) -> dict:
        """Check one OME-TIFF against one series (0-based) of a vendor file, plane by plane
        (python -m lmproc verify). out: a folder for the verification record, outside the source folder; use one of
        its own, not the output folder of a conversion: an earlier record there, and an improc_manifest.json, is
        moved to _superseded.
        Exit code 0: verified (read the lines WARNING, NOT CHECKED, NOT CONFIRMED and not compared beside it); 1: not
        verified (the pixels or only metadata such as channel names: the console lines that begin with FAIL say which; or
        the OME-TIFF could not be read to its end); 2: nothing was verified, for example because a file cannot be read.
        Needs Java and Bio-Formats."""
        return await call(api.verify_series, source, series, ome_tiff, out, jvm_heap, wait_seconds)

    @mcp.tool(**hints("Check that a full run is complete", read_only=False, destructive=True))
    async def improc_qa(config_file: str, match: str | None = None, match_base: str | None = None,
                        limit: int | None = None, wait_seconds: float = 20) -> dict:
        """Run ImProc's check of a full run (python -m lmproc.tools.qa_full_run): was every series in scope
        converted and analysed. It is meant for a run of the steps catalog, convert, render, analyse; the report
        step is not needed (without the tables of analyse it ends NOT VERIFIED with exit code 1). After a run with match,
        match_base or limit (see improc_convert) give the same here: without them every series is checked. Refused while a
        run is going on in the same work_dir. Returns a job."""
        return await call(api.qa, config_file, match, match_base, limit, wait_seconds)

    @mcp.tool(**hints("State of a job", read_only=True))
    async def improc_job_status(job_id: str, tail_lines: int = 15) -> dict:
        """State of a job now, without waiting: running, finished (with ImProc's exit code), cancelled, or lost
        (no report and no exit code: treat it as failed, unless command_still_runs is true). With the last lines of
        the console and of run.log. With more than one worker (jobs), run.log shows the lines of a later file only
        when the earlier files are done."""
        return await call(api.job_status, job_id, tail_lines)

    @mcp.tool(**hints("Wait for a job and read its result", read_only=True))
    async def improc_job_result(job_id: str, wait_seconds: float = 20, tail_lines: int = 40) -> dict:
        """Wait up to wait_seconds (50 at most) for a job to end, then return its state, exit code, the meaning
        of the exit code, the last lines of its output and, for a conversion, the count of series by the status
        in their conversion records, plain_success, source_check when a source file is incomplete or
        marked (status ok, planes can be missing), and the warnings of ImProc. While the job runs, the count leaves
        out the records of earlier runs. unreadable_source_files, folders_not_read, source_files_without_pixel_data,
        source_files_taken_for_thumbnails, photos_of_slides_left_out, series_without_a_date and series_with_too_long_paths
        name what the catalogue of this job left out."""
        return await call(api.job_result, job_id, wait_seconds, tail_lines)

    @mcp.tool(**hints("List jobs", read_only=True))
    async def improc_list_jobs(limit: int = 20) -> dict:
        """The jobs this server knows, newest first (50 at most), including those started before it was last closed."""
        return await call(api.list_jobs, limit)

    @mcp.tool(**hints("Stop a running job", read_only=False, destructive=True, idempotent=True))
    async def improc_cancel_job(job_id: str) -> dict:
        """Stop a running job. The series in work count as failed and the next run converts them again; after a run
        with force only another run with force does, for they still have their earlier output and record."""
        return await call(api.cancel_job, job_id)

    @mcp.tool(**hints("Read the records of a run", read_only=True))
    async def improc_read_records(config_file: str, what: str = "overview", name: str | None = None,
                                  offset: int = 0, limit: int = 50, full: bool = False) -> dict:
        """Read the records ImProc wrote for the run of a configuration. what:
        overview (which records exist, series counted by record status, files the catalogue left out);
        series_status (per series to convert: status of its conversion.json, verified true only for "ok";
          name = one status to list, for example FAILED_VERIFICATION, OUTPUT_MISSING or NO_RECORD, while
          the counts stay those of all series;
          look_at true = status ok, but the source file is marked and planes can be missing);
        overview, series_status and summary add source_check when a source file is incomplete or marked;
        source_checks (source_checks.csv of the convert step: the check of each source file);
        earlier_images (earlier_images.csv: images of an earlier run that have another folder or name now, and whether
          the new image is there);
        failed_outputs (files in tif/_failed/: outputs that did not pass; none is a converted series);
        superseded (files in folders _superseded: replaced or moved aside by a later run, not the current output);
        series_record (name = out_base, or out_folder/out_base when several folders have it: the
          <base>.conversion.json; full=true adds the per-plane lists, in parts with next_offset when they are long);
        summary (reports/summary.json); conversion_log (reports/conversion_log.csv): both are written by the
          report step only, not by the default steps catalog,convert of improc_convert;
        catalog_files; catalog_series; run_config (run_config.used.yaml);
        run_log (last `limit` lines; with name every line of all runs that holds this text, for example ERROR);
        reports (file list); report_table (name = a .csv in reports).
        Tables are returned as written, `limit` rows from `offset` (500 at most, and no more than fit into one
        answer): when the answer holds next_offset, rows are left; ask again with offset=next_offset."""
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
    ap.add_argument("--version", action="version",
                    version=f"improc-mcp {__version__} (for ImProc {' and '.join(IMPROC_VERSIONS)})")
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
