# SPDX-License-Identifier: Apache-2.0
"""
What the server does, as plain functions (server.py puts them behind the Model Context Protocol).

Rules kept here:
  * ImProc is run through its documented command line, in a process of its own. Its outputs and records are
    therefore exactly those of ImProc, and its exit code is given back unchanged.
  * "ok" is true only for exit code 0.
  * A series is called verified only when its own <base>.conversion.json holds status "ok".
  * Every path a tool is given, and every path in a configuration it is given, must lie inside the configured
    root folders.
"""
from __future__ import annotations

import copy
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import time

import yaml

from . import EARLIER_VERSIONS, IMPROC_VERSIONS, __version__, records
from ._runjob import (LOCK_NAME, close_lock, lock_text, log_mark, open_to_read, patiently, table_stamps,
                      take_lock)
from .jobs import CANCELLED, FINISHED, LOST, RUNNING, JobError, JobStore, activated_path, read_tail
from .roots import OutsideRoots, Roots

MAX_WAIT = 50.0            # seconds one tool call waits for a job at most; clients time a call out near one minute
MAX_ROWS = 500
MAX_JOBS = 50                # jobs in one list: each has several paths
REPORT_STEP = ("summary.json and conversion_log.csv are written by the report step, which has not run for this "
               "configuration (the default steps are catalog,convert). Run improc_convert with "
               "steps that include report, or read what=series_status, which needs only the conversion records")

PIPELINE_CODES = {
    0: "every requested step ran and no item failed",
    1: "at least one item failed, or nothing was selected, or the run was stopped by an error; see console and "
       "run.log. A source file that is incomplete is refused as a whole and its series count as failed here. A "
       "catalogue that finds no image series ends with this code too, and so does a run of which only a manifest could "
       "not be written (console: 'manifest for ... not written': its new files are then in no manifest)",
    2: "wrong command line or configuration, or the run could not start (for example no Java or Bio-Formats in "
       "ImProc's environment, or work_dir not writable); nothing was run",
    130: "the run was stopped from outside (Ctrl+C or a signal); failed. What the step at work then had not finished was not done, and no "
         "record says so (series counts what is converted, run_log_tail shows how far the run came): start the same steps again, "
         "with force if this run had it",
}
VERIFY_OUTPUT_CODES = {
    0: "every data file listed in the manifests (images, tables, metadata) has the recorded SHA-256, and no listed "
       "file is missing. A changed run record does not change this code: the console names it in a line that begins with "
       "'changed'. Since ImProc 1.4.1 these are only a log, run_config.used.yaml and source_hashes.csv, which later commands "
       "write again, unless one of them is empty, and, where the manifest of an earlier run is checked in full, every run "
       "record that a later run wrote again; before, also every other run record, such as a conversion.json or "
       "reports/conversion_log.csv",
    1: "at least one listed file differs or is missing. For a missing file that a later run replaced, the "
       "console line says where it was moved to (a folder _superseded). Since ImProc 1.4.1 every other run record that is not as "
       "the last run left it counts too, such as a conversion.json or reports/conversion_log.csv, and so does an emptied log, "
       "run_config.used.yaml or source_hashes.csv, and a manifest of an earlier run that is gone while files are left that no "
       "other manifest lists",
    2: "nothing was checked (wrong command line, no manifest found, or the target does not exist), or not everything: "
       "a manifest lists no file, or a manifest or a listed file could not be read (the console says which) and the check "
       "ended there. A file named CHANGED or MISSING above that line is a result; nothing is known about the others",
}
VERIFY_SERIES_CODES = {
    0: "the OME-TIFF holds the pixel planes and the compared metadata of the source series: verified. Lines below VERIFIED can "
       "limit this (since ImProc 1.4.1, about channel names since 1.4.0; see warnings): WARNING the source = planes of the "
       "source file itself can be missing or wrong; NOT CONFIRMED or NOT CHECKED = only one reading of the source file, or "
       "none, shows that this pixel size, this time between the time points or these pixels are right; not compared = nothing "
       "confirms this value of the OME-TIFF, for example a channel name, or it differs from the source and ImProc does not "
       "judge that, for example the time of a plane; the line says which and why. An ImProc before 1.4.1 can confirm an image "
       "with a wrong pixel size or wrong pixels, and prints no line about it (improc_environment says which version is "
       "installed)",
    1: "not verified: the console names each check that failed in a line that begins with FAIL. That can be the pixels "
       "or only metadata, for example channel names or the pixel size; without such a line the manifest of the check "
       "could not be written",
    2: "nothing was verified; the console says why. For example a file cannot be read (sometimes also an OME-TIFF that is cut very short), "
       "the source file is incomplete, or it cannot be converted as it is or a second reader finds other pixels in it (both since "
       "ImProc 1.4.1), the series is not there, "
       "ImProc refuses the output folder, the layout of the OME-TIFF or, since 1.4.1, a photo of the slide or its label that "
       "Bio-Formats does not give whole, the memory or the Java heap ran out (jvm_heap), or ImProc's environment has no Java or "
       "Bio-Formats",
}
QA_CODES = {
    0: "every series in scope was converted and analysed. A series that the catalogue holds back or leaves out is not in scope "
       "(improc_read_records what=overview counts them, and names the series held back for want of an acquisition date). This code does not say that an image made by an earlier version of "
       "ImProc is right: what=overview counts these as converted_by_earlier_version. Figures or tables that an earlier version "
       "can have made wrongly, or with another display range than render uses now, count as analysed when they cannot be made "
       "again, for example because the .lif is not there: at most the column reason of reports/qa_series_status.csv says so "
       "(improc_read_records what=report_table). No version compares the bytes of an OME-TIFF here: improc_verify_output does. "
       "ImProc 1.4.0 does not see that an OME-TIFF was cut short (what=series_status names it with every version: "
       "OUTPUT_CHANGED), that a source file was changed or that a PNG of render is gone or empty, and in an archive that was "
       "copied after the step catalog it checks the original. ImProc 1.3.1 reads only the status in the records: it does not "
       "see either that an OME-TIFF or a figure is gone, or that the analysis is of an earlier image. ImProc 1.4.2 and "
       "earlier versions do not notice, and say nothing, when one of these is gone: a source file (or it is cut short now), a table "
       "or .json file beside a figure (<base>__..._intensity.csv, ..._t_profile.csv, ..._spectral_windows.csv), a file in meta/ "
       "other than the conversion.json, or most of the tables in work_dir. improc_verify_output names such a file of the output, and "
       "improc_check_sources a source file that is cut short",
    1: "not shown to be complete. (1) At least one series in scope was not converted or not analysed, or its OME-TIFF is gone "
       "(since ImProc 1.4.0) or, since 1.4.1, has another number of bytes than its record says or a pixel size that an earlier "
       "version got wrong, or its source file was changed since the conversion, or its analysis is not complete or (since "
       "1.4.0) not of the present image or with figures or tables that an earlier version can have made wrongly, or (since "
       "1.4.1) with image panels of another display range or group than render uses now, or the last run of analyse refused "
       "it. reports/qa_series_status.csv, columns conversion, analysis and reason, says which (improc_read_records "
       "what=report_table). Where conversion is ok, run the step analyse again, else the steps catalog,convert,render,analyse, "
       "with the source files in place. (2) Since 1.4.1: a PNG that the step render made is gone or empty, or render failed "
       "for an image (run the step render again), or a png folder holds a PNG with the name of a series in scope that no table "
       "of render names, which must not be used. The console names these (warnings), that table does not. (3) The scope is "
       "empty, a table of the run is not there, or (since 1.4.1) the archive was copied or moved after the step catalog: the "
       "console then says NOT VERIFIED, and that nothing was checked. The check needs the steps render and analyse, which are "
       "not among the default steps of improc_convert; a copy of an archive is compared with its manifests by "
       "improc_verify_output. (4) Since 1.4.0: only the manifest of this check could not be written (console: 'manifest for "
       "... not written'). When an earlier version of ImProc made the outputs, ImProc 1.4.1 or later refuses the step render or analyse "
       "alone: run the steps catalog,convert,render,analyse then, with the source files in place",
    2: "wrong command line, or work_dir inside the code folder; nothing was checked",
}
CHECK_SOURCES_CODES = {
    0: "no vendor file was found to be incomplete. Files counted as 'not checked', 'ends in zeros' or 'not closed' "
       "do not change this code, and neither does a line that begins with WARNING: read both. A file with a WARNING can be "
       "counted as 'complete', for example a .czi that holds only some of the time points that it states (since ImProc 1.4.1); "
       "with counts=true no line names it. 'not checked' says nothing about a file: ImProc does not know the structure of .oib "
       "files (before 1.4.1 also of .oir and .oif files, 1.3.1 also of .ims files), or not that of this file, and looks for "
       "zeros at the end only",
    1: "at least one vendor file is incomplete (or a whole .vsi that ImProc 1.4.1 refuses; its line says why) or could not be "
       "read, or a folder could not be listed (a line 'ERROR a "
       "folder could not be listed': the files below it were not looked at), or no vendor file was found",
    2: "wrong command line, or a path that was not found; nothing was checked",
}
CODES = {"check_sources": CHECK_SOURCES_CODES, "catalog": PIPELINE_CODES, "convert": PIPELINE_CODES,
         "verify_output": VERIFY_OUTPUT_CODES, "verify_series": VERIFY_SERIES_CODES, "qa": QA_CODES}
PIPELINE_KINDS = ("catalog", "convert")
# How the line begins with which a check of ImProc gives its result (1.3.1 to 1.4.2). Without it exit code 1 is not the code of the
# check: it is also that of Python and Java for an error, and on Windows that of a process stopped from outside
RESULT_LINES = {"verify_output": "verify: ", "check_sources": "check_sources: ", "qa": ("qa_full_run: ", '{"scope"'),
                "verify_series": ("VERIFIED: ", "NOT VERIFIED: ", "VERIFIED AGAINST BIO-FORMATS ALONE: ")}
QA_NOTES = ". ImProc notes {n} thing(s) that do not change this code, such as a source file that is not there (see console_notes)"
ALONE = (". Verified against the reading of Bio-Formats alone: no second reader has seen the pixels of the source file (the line NOT "
         "CONFIRMED says why)")
# a line of improc_check_sources about a link (after ImProc 1.4.2): it counts as exit code 1 beside files that are all complete
LINK_LINE = re.compile(r"NOT CHECKED.*: a link (to |that is not followed )")
LINKS = (". LINKS NOT FOLLOWED: {n} link(s) lead to another folder, which this check does not follow, or to nothing (see console_notes): the "
         "files there were not looked at. This alone gives exit code 1")
NO_RESULT = ("the command stopped before its end, with an error of Python or Java or from outside (see console_tail): "
             "this is not a result, and nothing is known about a file that no line before names. improc_environment "
             "says which version of ImProc is installed")
READ_ERROR = ("not verified: the check stopped before its end (the last lines of console_tail say why, if there was an "
              "error), so the OME-TIFF was not shown to be equal to its source. The cause can be an output folder that cannot be "
              "written, or an OME-TIFF that is damaged or cut short (mostly with ImProc 1.3.1: later versions nearly always give a "
              "verdict for such a file). improc_verify_output compares the OME-TIFF with its manifest")
SUPERSEDED_TOO = (". With include_superseded every earlier manifest is checked in full, so a file that a later run replaced counts as CHANGED "
                  "or MISSING too, which is no damage. The check without it tells whether the present files are as they were made")
NOT_LISTED = (". NOT CHECKED: {n} OME-TIFF(s) that no manifest in this folder lists (see ome_tiffs_not_checked), for example of a "
              "run that was stopped before it wrote its manifest, of another program, or listed in the manifest of a folder above "
              "this one. This check says nothing about them; improc_verify_series compares one of them with its source")
# lines of `improc verify` after ImProc 1.4.2: a step of SEmProc or vEmProc that did not end well counts as exit code 1
STEP_LINE = re.compile(r"\s*STEP +[A-Z]")
FILES_MATCH = "the files match their manifests, but NOT EVERY STEP ENDED WELL"
STEPS_ONLY = ("every data file listed in the manifests has the recorded SHA-256 and no listed file is missing (a line that begins with 'changed' "
              "names a changed run record, which does not count): exit code 1 has another reason")
STEPS = (". STEPS THAT DID NOT END WELL: {n} (see steps_not_ok): what such a step left can be missing, incomplete or of an earlier run, also "
         "where the files match their manifest")
LOOSE_FILES = (". NOT CHECKED: {n} file(s) of any kind that no manifest in this folder lists (see console_notes): this check says "
               "nothing about them")
CUT_LINE = "the source file is incomplete"        # in the line of the log about such a file, refused or converted all the same
WHOLE_LINE = "the source file cannot be converted as it is"       # the same, of a whole .vsi that Bio-Formats would not give right
SUSPECT_LINE = "the source file may be incomplete"   # refused: convert.on_suspect_source: refuse (since ImProc 1.4.0)
NOT_READ = "{name} could not be read just now: {err}. Another program can have it for itself for a while: ask again"
NO_CONSOLE = ("exit code 1 is the code of a check that found something, and also of one that stopped before its end. The console "
              "output, which tells the two apart, could not be read (see console_note): ask again before anything is said "
              "about the files")
NOT_LOOKED_FOR = (". It is not known whether this folder holds OME-TIFFs that no manifest lists: a manifest could not be read "
                  "(see ome_tiffs_not_checked)")
NO_LOG_LINES = ("no line of run.log is known to be of this job: the file cannot be read, it was removed or replaced since, or "
                "the job wrote none")
MEANWHILE = (". Job {job} was at work on this folder during the check: a file that it replaced counts as CHANGED or MISSING "
             "until it has ended and has written its manifests, and its new files are in no manifest yet. That is no "
             "damage: check again when the job has ended")
STOPPED_THERE = (". A run in this folder was stopped before its end, or goes on (see console_notes): files that it made again "
                 "count as CHANGED or MISSING, and that is no damage. Run the same steps to their end, with force if that run "
                 "had it, then check again")
STOPPED_JOB = (". Job {job}, a run with force on this folder, did not come to its end: with ImProc 1.3.1 a file that it had "
               "made again can count as CHANGED here, or as MISSING. That is no damage, but this check cannot tell it from "
               "damage. Run the same steps with force to their end, then check again")
# Exit codes with which Windows ends a process for a fault, those to be expected of Python, Java and their libraries
WINDOWS_FAULTS = {
    0xC0000005: "access violation",
    0xC0000017: "out of memory",
    0xC00000FD: "stack overflow",
    0xC0000135: "a library was not found at the start",
    0xC0000139: "a function was not found in a library at the start",
    0xC0000142: "a library could not be started",
    0xC0000374: "damaged heap",
    0xC0000409: "a library stopped the process for an error in it",
    0xC06D007E: "a library was not found when it was needed first",
    0xC06D007F: "a function was not found in a library when it was needed first",
    0xE06D7363: "an error in a C++ library that nothing caught",
}
# What Java says before it ends the process; on Windows that is then exit code 1, which is also ImProc's for a failed item
JAVA_CRASHED = ("A fatal error has been detected by the Java Runtime Environment",
                "There is insufficient memory for the Java Runtime Environment to continue")
JPEG_XR = "jxrjava"                # the library in which Java can end for a damaged .czi file (known issue 257 of ImProc 1.4.2)
JPEG_XR_TEXT = (". The console names the library jxrjava, which reads .czi files that were stored with JPEG XR: a damaged file "
                "of this kind can end Java. Known issue 257 of ImProc 1.4.2 says how to find the file")
JAVA_ENDED = ("CRASHED: Java ended the process, for an error in it or because the memory ran out, not ImProc (exit code 1; see "
              "console_tail)")
NO_REASON = ("the process ended with exit code 1, and ImProc gave no reason for it: most likely it was stopped from outside, on "
             "Windows for example with the Task Manager or taskkill")
# ImProc stopped itself, and then writes its manifests without a line about them
OWN_ERROR = "FATAL: run stopped by an exception"
OWN_STOP = "catalog stopped: "
# ImProc refuses some runs, or a step of them (since 1.4.0): why, and what to do, stands in this line and not in its last one. So
# it is with a table that it could not replace (since 1.4.1)
STOP_LINE = re.compile(r"(\[[^]]*\] )?(STOPPED: .*|ERROR earlier_images\.csv in .*)")
RUN_LOG_NOTE = ("lines of every run in this log, the oldest first, with the times of this computer: an ERROR of an earlier run can have been "
                "put right since. A run begins with a line 'lmproc <version> git'. series_status gives the present state")
# with this table, for ImProc says that one is out of date only in the run in which it could not replace it
EARLIER_IMAGES_NOTE = (
    "as the last run with the step catalog, convert or report left it. Before anything is deleted by it, look into run.log "
    "(what=run_log, name='earlier_images.csv in'): a line 'STOPPED: earlier_images.csv in ...' or 'ERROR earlier_images.csv "
    "in ...' of that run says that it could not replace the table. Then the table is of an earlier run: delete nothing by it, "
    "close it in the other program and run again")
WINDOWS_STOPS = {0xC000013A: "Ctrl+C, or its console was closed", 0x40010004: "for example at the end of the Windows session"}
RUN_ENDED = (". The run counts as failed{manifest}. A series whose record says ok is converted and verified all "
             "the same. What to do: the last lines of console_tail and run_log_tail say how far the run came; call "
             "improc_environment, which tries a calculation in the same way; when the cause is gone, start the same steps "
             "again{force}")
NO_END = ". It ended before it had written its manifests"
NO_MANIFEST = (": no manifest lists what it made, so improc_verify_output does not check it (exit code 2 when it finds no other "
               "manifest in the output folder)")
OLD_MANIFEST = (": those in the output folder are of earlier runs and do not list what this run made, so improc_verify_output "
                "can give a file that it replaced as CHANGED or MISSING")
EARLIER_RUN = "(of a run that was stopped"              # in a line about a manifest: see _wrote_manifests
CHECK_ENDED = (". This is not a result: run the check again. Nothing is known about a file that no line of console_tail names, "
               "unless the last line gives the counts or the verdict of the whole check. improc_environment tries a calculation "
               "in the same way as a check runs")
# A line of ImProc's console that warns: "WARNING ...", behind the time and the number of the file (and blanks, in the catalogue of
# ImProc 1.4.1), or behind another sentence
WARNS = re.compile(r"(\[[^]]*\] )* *(improc: )?WARNING\b|.*\. WARNING: ")
STEP_WARNS = re.compile(r"(\[[^]]*\] )* *WARNING( [a-z]+)?: ")                # of a whole step, not of one file or series
# What a check says beside its result, whatever its exit code is (most of it since ImProc 1.4.1)
CHECK_WARNS = re.compile(r"WARNING[ :]|(qa_full_run|lmproc verify): WARNING: |  WARNING the source: |  pixels of the source: NOT CONFIRMED|"
                         r"  pixel size [XYZ].*(: NOT C|; the checked file has none)|  time between time points: NOT C|"
                         r"  [^:]+: (channels .*)?not compared: ")
CHECK_WARNED = (". {n} line(s) of ImProc limit this result (see warnings): pass them on, with what they say is to be done")
HEAP_MAY_FAIL = "Series of this file may fail with java.lang.OutOfMemoryError"      # none did, if the exit code is 0
# a table of hashes that is locked or closed to the user: it only saves the reading of the source files. The first is said when it
# cannot be written (since ImProc 1.4.1), the second when it cannot be read (1.4.1 ends there with an error)
TABLE_NOT_USED = ("This run compares the source files all the same; a later run reads them again",
                  "This run reads the source files again to compare them")
# lines about a source file; not said again in exit_code_meaning when source_check names the file
IN_THE_RECORDS = ("Compare the file with the one that the microscope saved", "It is converted all the same")
# Each reason for which plain_success is false beside exit code 0 stands in exit_code_meaning behind this mark, with its key.
# What stands there without the mark is read as if it were no reason
NOT_PLAIN = ". NOT A PLAIN SUCCESS: "
WARNED = (NOT_PLAIN + "ImProc gave {n} warning(s), which the exit code does not count (see warnings{others}): images, "
          "figures or tables of this run or of an earlier one can be wrong or not there. Pass on what the lines say, and "
          "what to do about it")
OTHER_LINES = ("; of its {total} lines the others are told under source_check, or say that the Java heap can run out, which did "
               "not happen, or that a table of hashes could not be used, which changes no image")
# ImProc 1.4.1 says it in every run, also in one without the step catalog
UNDATED = re.compile(r"(\[[^]]*\] )?NOT CONVERTED: (\d+) series .*\bstatus NODATE\b")
HELD_UNDATED = ("ImProc held back {n} series and did not convert them, because it read no acquisition date from their files "
                "(improc_read_records what=overview names those of the present catalogue under series_without_a_date)")
CUT_MARK = " [...] "
CUT_LINES = ("a line with [...] is shortened: names are missing in it, or a part of what it says is to be done. Read the whole "
             "line before you act on it: improc_read_records what=run_log, name=WARNING gives the whole lines")
# render and analyse make nothing of a series without a verified OME-TIFF, and their exit code does not count it. How
# ImProc 1.3.1 to 1.4.2 say so:
LEFT_OUT = ("NOT rendered because their conversion is not verified", "render: no projection for ", "render: no PNG of ",
            ": not-verified (conversion status ")
NOTHING_MADE = (NOT_PLAIN + "{which}: there is no current PNG, figure or table of them, and the exit code does not "
                "say so")
OF_ANOTHER_FILE = (". A PNG, figure or table under the name of a series with status RECORD_OF_ANOTHER_SOURCE can show "
                   "the other source file, or an earlier state of this one, and is not to be taken for this series (see "
                   "record_source in improc_read_records what=series_status)")
# What the catalogue shows against images that are converted all the same. ImProc 1.4.1 does not say it, 1.4.2 in the step catalog only
DOUBTS = {"other_pixel_sizes": "ANOTHER PIXEL SIZE IN A COPY: for {n} series the catalogue names another source file with the same pixels and "
                               "another pixel size (see other_pixel_sizes)",
          "recordings_in_doubt": "RECORDINGS THAT CAN BE INCOMPLETE: {n} .oir files begin with the same file as another one and go on in "
                                 "other files (see recordings_in_doubt)"}
DOUBTS["pixel_sizes_not_compared"] = ("PIXEL SIZE OF A COPY NOT COMPARED: ImProc left out {n} source file(s) as copies of another one and did not "
                                      "look whether they state the same pixel size (see pixel_sizes_not_compared)")
DOUBTS["other_channels"] = ("OTHER CHANNELS IN A COPY: for {n} series the catalogue names another source file with the same pixels and other names, "
                            "dyes or colours of the channels (see other_channels)")
NOT_THERE_NOW = NOT_PLAIN + ("OUTPUT NOT THERE NOW: {n} series of this run have no verified OME-TIFF now (see series), although the run ended with "
                             "exit code 0. The output folder can be moved, renamed or not connected, or a run with another "
                             "configuration and the same output_root put other images in their place")
OTHERS_TEXT = ("images of other source files with the same output name, which lay in this output_root and are in folders _superseded now. As a "
               "rule they belong to another configuration that has the same output_root. When both are wanted, put both source folders into "
               "the sources of one configuration, or give each configuration an output_root of its own, and convert the replaced ones again")
OTHERS = NOT_PLAIN + "IMAGES OF OTHER SOURCE FILES REPLACED: {n} (see replaced_images_of_other_sources)"
PICTURES_ASIDE = (". PICTURES MOVED ASIDE: pictures and tables of images that were converted again lie in _superseded now. The steps "
                  "render and analyse make new ones, and report writes the tables again")
NO_BAR_TEXT = ("PNGs that render made without a scale bar; reason says why, for example that no pixel size is known. The exit code does not count "
               "them (scale_bar_missing.csv in work_dir)")
BESIDE_TEXT = ("OME-TIFFs in the folders of output_root that the present catalogue does not name: of a source file that is no longer in the "
               "sources, left out now or named otherwise (see earlier_images), or of another configuration. They stay as they are and are in "
               "no count; this does not say whether they are good")
NO_BAR = ". WITHOUT A SCALE BAR: {n} PNG(s) (see pngs_without_scale_bar)"
EARLIER_IMPROC = NOT_PLAIN + ("ImProc {version} ran, an earlier version that converts some images wrongly without a word (see "
                              "improc_version_problem)")
# a run without the step catalog: files that the catalogue lacks are not converted, and no count shows it
EARLIER_CATALOGUE = NOT_PLAIN + ("THE EARLIER CATALOGUE THAT THIS RUN USED LACKS PART OF THE SOURCES: {what}. This run did not look at them "
                                 "again; improc_read_records with what=overview names them")
NOT_IN_CATALOGUE = (("unreadable_source_files", "{n} source file(s) that could not be opened"),
                    ("source_files_without_pixel_data", "{n} source file(s) without their pixel files"),
                    ("source_files_taken_for_thumbnails", "{n} source file(s) taken for thumbnails"),
                    ("folders_not_read", "{n} folder(s) that were not searched"))
LEFT_OUT_UNKNOWN = NOT_PLAIN + "what the catalogue left out is not known: a table cannot be read (see not_taken_in_unknown)"
# what source_check names beside exit code 0 when no run converted it, for example of an earlier run
CHECK_REASONS = {"incomplete": "{n} source file(s) were incomplete, or not convertible as they are, when a run with convert "
                               "checked them",
                 "refused_suspect": "{n} source file(s) were refused because they may be incomplete",
                 "unknown": "the result of ImProc's check of the source files cannot be read"}
# the command did not come to its files: Python or Java did not start, or a part of ImProc is missing
NOT_STARTED = re.compile(r"Fatal Python error|Error occurred during initialization of VM|.*: No module named |"
                         r"(ImportError|ModuleNotFoundError|SyntaxError)\b")
FORCED_TEXT = (" This was a run with force: a series it had not finished keeps the output and record that it had before. "
               "If that record says ok, a run without force takes the series as done: start it again with force to replace "
               "it. Series without such a record are converted by any next run")

PLACEHOLDERS = (            # (key, pattern of the line in ImProc's template, group 1 = text before the value)
    ("sources", re.compile(r"^(\s+-\s+)'<data-root>'\s*$", re.M)),
    ("output_root", re.compile(r"^(output_root:\s+)'<output-root>'\s*$", re.M)),
    ("work_dir", re.compile(r"^(work_dir:\s+)'<output-root>/_pipeline'\s*$", re.M)),
    ("config_dir", re.compile(r"^(config_dir:\s+)'<folder for sessions\.csv>'\s*$", re.M)),
    ("timezone", re.compile(r"^(timezone:\s+)'<iana-time-zone>'\s*$", re.M)),
)

PROBE = r"""
import json, sys
out = {"python": sys.version.split()[0], "executable": sys.executable, "prefix": sys.prefix}
try:
    import improc
    out["improc_version"] = str(improc.__version__)
except Exception as err:
    out["improc_version"] = None
    out["improc_error"] = repr(err)
for key, name in (("bioformats_jar", "find_bioformats_jar"), ("jvm", "find_jvm")):
    try:
        from lmproc import bf
        out[key] = str(getattr(bf, name)())
    except Exception as err:
        out[key] = None
        out[key + "_error"] = str(err) or repr(err)
tested = getattr(sys.modules.get("lmproc.bf"), "BIOFORMATS", None)        # an ImProc after 1.4.2 names the file that it was tested with
if out["bioformats_jar"] and tested:
    out["bioformats_tested"] = tested["version"]
    try:
        out["bioformats_jar_is_the_tested_file"] = bf.jar_sha256(out["bioformats_jar"]) == tested["sha256"]
    except Exception as err:
        out["bioformats_jar_unread"] = str(err) or repr(err)
print("IMPROC_MCP_PROBE " + json.dumps(out))
"""
# Which formats ImProc cannot decode a second time in its environment, and why. In a process of its own, as CALCULATION: the packages
# load NumPy, which can crash
READERS = """
import importlib, importlib.util, json
from lmproc.verify import SECOND_DECODERS
missing = {}
# ImProc 1.4.1 and 1.4.2 name hdf5plugin as optional: its Bio-Formats does not open the files (LZ4) that need it
plugin = ("hdf5plugin",) if importlib.util.find_spec("lmproc.second_decode") else ()
for ext, name in SECOND_DECODERS.items():
    for package in (name, *plugin) if ext == ".ims" else (name,):
        why = ""
        try:
            importlib.import_module(package)
            if ext == ".czi":                      # too old a czifile can be imported
                from lmproc.second_decode import how_to_install
                why = how_to_install(package)
        except Exception as err:
            why = str(err) or repr(err)
        if why:
            missing.setdefault(ext, []).append(package + ": " + why[:300])
print("IMPROC_MCP_READERS " + json.dumps(missing))
"""
NOT_THE_TESTED_JAR = (
    "the Bio-Formats file that ImProc uses ({jar}) is not the one that this version of ImProc was tested with (Bio-Formats "
    "{tested}): another release can decode a file, or give its pixel size, differently, and some give zeros for a part of an .ims. "
    "ImProc converts with it all the same and says so in a WARNING of every run. `python -m lmproc.tools.get_bioformats`, run "
    "with improc_python, fetches the tested file; when the variable LMPROC_BF_JAR names another one, that one is used until the "
    "variable is removed from the configuration of the client or of the system")
JAR_UNREAD = "whether Bio-Formats is the file that ImProc was tested with is not known: {jar} could not be read ({err})"
NO_SECOND_READER = (
    "ImProc decodes files of these types with Bio-Formats alone here, or not all of them a second time, because a package is missing, "
    "too old or damaged in its environment (ims: hdf5plugin, where it is named, is needed for LZ4 only). An image can then be converted with status ok "
    "although no second reader confirmed its pixels, and a fault of Bio-Formats is not found (second_decode in improc_read_records "
    "what=series_status says it of each image). The packages belong to ImProc's own instructions for its installation")

# a solution of equations and a product of matrices: what the fits of ImProc and every figure of matplotlib need. Ends with 97
# for a wrong result (OpenMP ends a process with 3); the process crashes when NumPy does not find the libraries that it
# calculates with
CALCULATION = """
import sys
import numpy
matrix = numpy.arange(4096.0).reshape(64, 64) + 4096 * numpy.eye(64)
ones = numpy.linalg.solve(matrix, matrix @ numpy.ones(64))
sys.exit(0 if abs(ones - 1).max() < 1e-6 else 97)
"""

# ends with 3 when this Python does not know the time zone; without any time zone data (Windows without the package
# tzdata) nothing can be said about the name, and it is left to ImProc
HAS_ZONE = """
import sys, zoneinfo
try:
    zoneinfo.ZoneInfo(sys.argv[1])
except Exception:
    sys.exit(3 if zoneinfo.available_timezones() else 0)
"""

# What every ImProc before this version gets wrong without saying so
RIGHT_IMAGES_SINCE = (1, 4, 1)
FAULT_OF_EARLIER_VERSIONS = (
    "ImProc before 1.4.1 converts some images wrongly with the status ok: with a wrong pixel size and scale bar, for example "
    "PALM images in Zeiss .czi files, with wrong pixels, for example some tile scans in Leica .lif files, or with a wrong time "
    "and sometimes a wrong date, as Zeiss .lsm images (the KNOWN_ISSUES.md of ImProc 1.4.2 names the cases). Install ImProc "
    "1.4.2 before you convert. When an earlier version has converted images already, read docs/UPGRADING.md of ImProc 1.4.2 "
    "first: it says what to do with them, and with Zeiss .lsm images also what to do before ImProc 1.4.2 runs")
# What 1.4.1 gets wrong without saying so and 1.4.2 does not. It needs a damaged source file, so a run of 1.4.1 can be a plain success
FAULT_OF_141 = (
    "From undamaged files both give images with the same pixels, pixel sizes and scale bars. From a .czi or .lsm that lost some "
    "bytes among its pixels, ImProc 1.4.1 can make an image with shifted pixels and the status ok; 1.4.2 refuses such a file and, in "
    "its next run with the step convert, sets that image aside. Install ImProc 1.4.2 (docs/UPGRADING.md there, entries 160 to 169, 210 and 211)")
# of series whose record says ok: a record of such a version cannot say whether its image is right
EARLIER_RECORDS = (
    "status ok, converted by an ImProc before 1.4.1, which gives some images a wrong pixel size and scale bar, wrong pixels or "
    "a wrong time or date, without a word: these records do not say whether theirs is right (where one holds "
    "pixel_size_compared_later, it says what a later ImProc has found for the pixel size in X since, and nothing about the "
    "distance between the planes or the pixels). The docs/UPGRADING.md of ImProc 1.4.2 says what to do with such images; "
    "follow it. In short: put the source files in place (without them do not run the catalogue step); with Zeiss .lsm images, "
    "and only if no ImProc 1.4.1 or later has run its catalogue step here yet, run steps=catalog once more with the earlier version "
    "(entry 100 there; never after it); run ImProc 1.4.2 with steps=convert alone, and keep the names in its warnings and in "
    "the lines NOT ACCEPTED and ERROR of run.log (improc_read_records what=run_log), because after a new catalogue it no "
    "longer says of every image made from a file that it refuses that it is wrong; with Zeiss .lsm images, run steps=catalog "
    "alone next and look into sessions.csv, where a row can have lost its confirmed names; then run the steps that you use, "
    "catalog and convert among them. An image that was right keeps its record, and is counted here also after that. Only "
    "series of the present catalogue are counted: an image whose source file is gone or refused is not in a new one, although "
    "its record can still say ok. Where the time allows it, a conversion with ImProc 1.4.2 into a new output folder leaves no "
    "such doubt")
OLD_NOT_SELECTED = (". Verified series that an ImProc before 1.4.1 converted and this run did not select: {n}. A line under "
                    "warnings can name some of them as wrong. That the others are right, this answer does not say: such a version "
                    "converts some images wrongly without a word (see "
                    "improc_read_records what=overview, converted_by_earlier_version). The step report takes every series of the "
                    "catalogue: when ImProc says 'report' in its line of exit code 1, one of them can be the reason, and "
                    "improc_read_records what=conversion_log shows it (column status, for example WRONG_PIXEL_SIZE)")
# In a line of ImProc 1.4.1 and later on images that an earlier version converted. Their records say it only when a run with the step
# convert found that the source file is gone
WRONG_SIZE_LINE = f"status {records.WRONG_PIXEL_SIZE}"
WRONG_SIZES = (". WRONG PIXEL SIZES: ImProc names images to which an earlier version gave a wrong pixel size (status "
               f"{records.WRONG_PIXEL_SIZE}, see warnings); where X is wrong, the scale bar is, too. The record of such an image "
               "can still say ok, and it is then counted as verified under series: do not use these images, or a picture of "
               "them, until ImProc has converted them again")
# In a line of ImProc 1.4.1 and later before render, analyse and report. Until the step report has run, only this line says it
REPLACED_LINE = "is not the file that was converted: it was changed or replaced since"
REPLACED_SOURCES = (". SOURCE FILES CHANGED: ImProc names images whose source file was changed or replaced after they were "
                    "converted (see warnings). It counts them as not converted and makes no picture, figure or table of them. "
                    "Their records can still say ok, and until the step report has found this they are counted as verified "
                    "under series: run the steps catalog,convert, then the others")


# The first line of every run in ImProc's console output and run.log: "[2026-01-31 12:00:00] lmproc 1.4.1 git ... Bio-Formats ..."
VERSION_LINE = re.compile(r"(\[[^]]*\] )?lmproc (\d\S*) git ")


# How to cite ImProc, as NOTICE, CITATION.cff and README.md say it (tests/test_citation.py compares them). The DOI covers all versions
CITATION = ("Perovich, R. J. (2026). ImProc: checked, repeatable processing of light- and electron-microscopy image data (Version "
            "{version}) [Computer software]. Zenodo. https://doi.org/10.5281/zenodo.24947971")
CITATION_NOTE = ("the author asks that published work cite ImProc, with the version that made the images, and name {server} as the "
                 "way ImProc was run. {which}This is a request, not a condition of the licence")
KEPT_IMAGES = ("Images that this run kept from an earlier one can be of another version: the record of each names it "
               "(improc_version in improc_read_records what=series_status). ")


def citation(version: str, server: str | None, which: str = "") -> dict:
    """The reference to ImProc of this version. `server`: the version of this server that started the run, None: not recorded."""
    name = "this server (improc-mcp" + (f" {server})" if server else ")")
    return {"reference": CITATION.format(version=version), "note": CITATION_NOTE.format(server=name, which=which)}


def has_the_fault(version: str) -> bool:
    """Whether this version of ImProc is known to convert some images wrongly with the status ok."""
    number = re.match(r"(\d+)(?:\.(\d+))?(?:\.(\d+))?", version)       # "1.4" is 1.4.0, "1.4.1rc1" counts as 1.4.1
    return bool(number) and tuple(int(n or 0) for n in number.groups()) < RIGHT_IMAGES_SINCE


def doubts_of_the_catalogue(work: str) -> dict:
    """What the present catalogue says against images that are converted all the same: the keys of DOUBTS that there are."""
    found = {"other_pixel_sizes": records.other_pixel_sizes(work), "pixel_sizes_not_compared": records.sizes_not_compared(work),
             "other_channels": records.other_channels(work),
             "recordings_in_doubt": records.recordings_in_doubt(work)}
    return {key: part for key, part in found.items() if part}


def other_version(version: str) -> str:
    """What to say of an installed ImProc that is not the version this server is for."""
    text = f"ImProc {version} is installed; this server is for ImProc {' and '.join(IMPROC_VERSIONS)}"
    if version in EARLIER_VERSIONS:
        text += f" (it was tested with {version} too)"
    if has_the_fault(version):
        text += ". " + FAULT_OF_EARLIER_VERSIONS
    elif version == "1.4.1":
        text += ". " + FAULT_OF_141
    return text


def by_earlier_version(entries: list) -> dict:
    """What to say of the verified series that an ImProc with this fault converted; {} when there is none."""
    n = sum(e["verified"] and has_the_fault(e.get("improc_version") or "") for e in entries)
    return {"converted_by_earlier_version": {"series_total": n, "note": EARLIER_RECORDS}} if n else {}


# ends with 3 when this Python has no ImProc; imports nothing of it
HAS_IMPROC = ("import importlib.util as u, sys; "
              "sys.exit(3 if None in (u.find_spec('improc'), u.find_spec('lmproc')) else 0)")


def not_yet(job: dict, err: OSError) -> bool:
    """Whether the console output is not there because the job has not written any: it has not reported (its `note` says so), or its
    command was never started."""
    return isinstance(err, FileNotFoundError) and (job["state"] == RUNNING and bool(job.get("note"))
                                                   or job["state"] == FINISHED and job.get("exit_code") is None)


def pngs_without_a_bar(work: str) -> dict:
    """The rows of scale_bar_missing.csv, {} when there is none."""
    rows = records.table_rows(os.path.join(work, "scale_bar_missing.csv"))
    return {"meaning": NO_BAR_TEXT, "pngs_total": len(rows),
            "pngs": [{"png": r.get("png"), "reason": r.get("reason")} for r in rows[:20]]} if rows else {}


class Refused(Exception):
    """The server does not do what was asked (the reason is the message)."""


def size(path: str):
    """Bytes of a file, None when it is gone or cannot be looked at."""
    try:
        return os.path.getsize(path)
    except OSError:
        return None


def lies_in(one, other) -> bool:
    """Whether a folder is the other one or lies inside it."""
    if not one or not other:
        return False
    keys = [os.path.normcase(os.path.realpath(p)) for p in (one, other)]
    try:
        return os.path.commonpath(keys) == keys[1]
    except ValueError:                           # on different drives
        return False


def named_in(one, other) -> bool:
    """Whether a folder lies below the other one by its name: ImProc does not look where a link leads for this
    (lmproc/dedupe.py, is_under)."""
    return os.path.normcase(one).startswith(os.path.join(os.path.normcase(other), ""))


def overlap(one, other) -> bool:
    """Whether one of two folders is the other one or lies inside it."""
    return lies_in(one, other) or lies_in(other, one)


def ran_nothing(job: dict) -> bool:
    """Whether a job that has ended had changed nothing: ImProc refused to start, or its command was never started."""
    return job["state"] == FINISHED and (job["exit_code"] == 2 or any(
        text in job.get("error", "") for text in ("nothing was run", "could not be started")))


def selected(entries: list, command: list) -> list:
    """The series that a run took by --match, --match-base and --limit, chosen as ImProc does (select_todo in lmproc/cli.py)."""
    value = {name: command[command.index(name) + 1] for name in ("--match", "--match-base", "--limit") if name in command}
    for name, key in (("--match", "source"), ("--match-base", "out_base")):
        if name in value:
            entries = [e for e in entries if re.search(value[name], e[key] or "", re.I)]
    return entries[:int(value.get("--limit", 0)) or None]                    # 0 = no limit


def middle_out(text: str, most: int = 1500) -> str:
    """A long line without its middle: the names stand there, and what to do about them at the end."""
    return text if len(text) <= most else text[:most // 2] + CUT_MARK + text[-(most // 2):]


def meaning(kind: str, code) -> str:
    if code is None:
        return "no exit code was recorded"
    return CODES.get(kind, {}).get(code) or (
        f"{code} is not an exit code that ImProc documents for this command: the process ended in another way (stopped from "
        "outside, or an error outside ImProc); failed")


def how_it_ended(code) -> str | None:
    """How a process ended that the operating system ended, by its exit code; None for a code that a program gives itself.
    A negative code is a signal (Linux, macOS); Java ends the process of ImProc 1.3.1 with 129 or 143 for SIGHUP or SIGTERM."""
    if not isinstance(code, int):
        return None
    if code < 0 or code in (129, 143) and os.name != "nt":
        number = -code if code < 0 else code - 128
        try:
            name = signal.Signals(number).name
        except ValueError:
            name = f"signal {number}"
        if name in ("SIGHUP", "SIGINT", "SIGQUIT", "SIGTERM"):
            return f"STOPPED FROM OUTSIDE: the process was ended by {name} (exit code {code})"
        if name == "SIGKILL":
            return (f"KILLED: the process was ended by SIGKILL (exit code {code}), by hand or by the system, for example because "
                    "the memory ran out")
        return f"CRASHED: the process was ended by {name} (exit code {code}), not by ImProc"
    if code in WINDOWS_STOPS:
        return f"STOPPED FROM OUTSIDE: Windows ended the process ({WINDOWS_STOPS[code]}; exit code {code} = 0x{code:08X})"
    if 0x80000000 <= code < 0xF0000000:                # above: small negative numbers that a program can give itself
        fault = WINDOWS_FAULTS.get(code)
        return (f"CRASHED: Windows ended the process, not ImProc (exit code {code} = 0x{code:08X}"
                + (f": {fault})" if fault else ")"))
    return None


def manifest_stamps(*folders) -> dict:
    """Time and size of the manifest that ImProc writes into each of these folders at the end of a run; see table_stamps."""
    out = {}
    for folder in folders:
        try:
            st = os.stat(os.path.join(folder, "improc_manifest.json"))
            out[folder] = f"{st.st_mtime_ns} {st.st_size}"
        except OSError:
            out[folder] = None
    return out


class Api:
    def __init__(self, roots: Roots, state_dir: str, python: str | None = None):
        self.roots = roots
        self.jobs = JobStore(state_dir)
        self.python = python or sys.executable
        if os.path.dirname(self.python):         # jobs run in a folder of their own: a relative path would not do
            self.python = os.path.abspath(self.python)
        else:                                    # a bare name: Windows would look beside this server's Python first
            beside = os.path.dirname(sys.executable) if os.name == "nt" else ""       # and would find it there
            self.python = shutil.which(self.python) or beside and shutil.which(self.python, path=beside) or self.python

    # ------------------------------------------------------------------ helpers
    def _config(self, config_file: str) -> tuple:
        """(path, configuration) of a run configuration; refuses one that reaches outside the roots."""
        path = self.roots.inside(config_file, "config_file")
        if not os.path.isfile(path):
            raise Refused(f"config_file {path} does not exist")
        cfg = records.load_config(path)
        for what, value in records.config_paths(cfg, path):
            if not isinstance(value, str) or not value.strip():
                raise Refused(f"{what} in {path} is not set")
            if value.lstrip().startswith("<"):
                raise Refused(f"{what} in {path} is still the placeholder {value!r}")
            self.roots.inside(value, f"{what} in {path}")
        return path, cfg

    def _work_dir(self, config_file: str) -> str:
        return os.path.abspath(self._config(config_file)[1]["work_dir"])

    def _ask_python(self, *args, timeout: float) -> subprocess.CompletedProcess:
        """Run the chosen Python for a question. Not in the folder this server was started in: that can hold an
        `improc` folder (a clone of ImProc) which Python would then find here and not in the jobs."""
        return subprocess.run([self.python, *args], capture_output=True, text=True, timeout=timeout,
                              stdin=subprocess.DEVNULL, encoding="utf8", errors="replace", cwd=self.jobs.state_dir,
                              # as the jobs: a path can hold any letter
                              env=dict(os.environ, PYTHONUTF8="1", **activated_path(self.python)))

    def _needs_improc(self) -> None:
        """Refuse a run when the chosen Python has no ImProc. Python itself then ends `-m improc verify` with exit
        code 1, which is also ImProc's code for a file that differs: it must not be read as a result. Asked before
        every start, for ImProc can be removed while this server runs."""
        try:
            run = self._ask_python("-c", HAS_IMPROC, timeout=20)
        except (OSError, subprocess.TimeoutExpired):
            return                   # not started, or slow: the job then says what happened
        if run.returncode == 3:
            raise Refused(f"ImProc is not installed for {self.python}; nothing was run or checked. Install ImProc "
                          f"{' or '.join(IMPROC_VERSIONS)} with its conda environment, and name the Python of that environment in "
                          "IMPROC_MCP_PYTHON (or --python) if the server runs in another one")
        if run.returncode != 0:
            raise Refused(f"{self.python} does not work (exit code {run.returncode}); nothing was run or checked: "
                          f"{(run.stderr or run.stdout).strip()[-1000:]}")

    def _jobs_on(self, work_dir: str) -> list:
        """The jobs of this server that catalogue or convert into a work_dir, or check it; newest first."""
        key = os.path.normcase(os.path.realpath(work_dir))
        return [j for j in self.jobs.list()
                if j.get("work_dir") and os.path.normcase(os.path.realpath(j["work_dir"])) == key]

    def _later_run(self, job: dict) -> str | None:
        """The newest run on the same work_dir that was started after this one and was not refused."""
        return next((j["job_id"] for j in self._jobs_on(job["work_dir"])
                     if j["job_id"] > job["job_id"] and j["kind"] in PIPELINE_KINDS and not ran_nothing(j)), None)

    def _beside(self, job: dict) -> str | None:
        """Another run of this server that wrote into the same output_root while this one ran, with a work_dir of its own."""
        def key(j, name):
            return os.path.normcase(os.path.realpath(j.get(name) or ""))
        begin, end = records.started(job.get("started_utc")), records.started(job.get("ended_utc"))
        for j in self.jobs.list():
            if (j["kind"] == "convert" and j["job_id"] != job["job_id"] and key(j, "output_root") == key(job, "output_root")
                    and key(j, "work_dir") != key(job, "work_dir") and not ran_nothing(j) and records.started(j.get("started_utc")) < end
                    and (j["state"] == RUNNING or records.started(j.get("ended_utc")) > begin)):
                return j["job_id"]
        return None

    def _start(self, kind: str, command: list, wait_seconds: float, work_dir: str | None = None, **details):
        begun = time.monotonic()
        self._needs_improc()
        if work_dir:
            for job in self._jobs_on(work_dir):
                if job["state"] == RUNNING:
                    raise Refused(f"job {job['job_id']} ({job['kind']}) is still running on work_dir {work_dir}; "
                                  "wait for it, or cancel it")
            # the process that runs a command holds this lock for as long as the command runs; it also covers
            # a job this server shows as lost while its command goes on
            lock_file = os.path.join(work_dir, LOCK_NAME)
            if os.path.isfile(lock_file):
                lock = take_lock(lock_file)
                if lock is None:
                    raise Refused(f"a run is still going on in work_dir {work_dir} "
                                  f"({lock_text(lock_file) or 'no details'}); wait for it, or cancel it")
                close_lock(lock)
            details.update(work_dir=work_dir, lock_file=lock_file)
            if kind in PIPELINE_KINDS:
                log = os.path.join(work_dir, "run.log")
                details.update(run_log=log, run_log_offset=os.path.getsize(log) if os.path.isfile(log) else 0,
                               tables_before=table_stamps(work_dir),
                               manifests_before=manifest_stamps(work_dir, details["output_root"]))
        # the server that answers later can be another version than the one that starts the job
        job = self.jobs.start(kind, command, {"improc_mcp_version": __version__, **details})
        # the checks above are part of the time that the client waits
        return self.job_result(job["job_id"], wait_seconds=float(wait_seconds) - (time.monotonic() - begun))

    def _describe(self, job: dict, tail_lines: int) -> dict:
        """What a client is told about a job: its state and exit code as they are, what the code means, the last
        lines of its output and, for a run, what the records and tables of ImProc say about it."""
        out = {k: v for k, v in job.items() if k not in ("tables_before", "tables_after", "manifests_before", "run_log_end",
                                                         "run_log_mark")}
        kind, state, code = job["kind"], job["state"], job.get("exit_code")
        forced = "--force" in (job.get("command") or [])
        out["ok"] = state == FINISHED and code == 0
        if state != RUNNING and not job.get("command_still_runs") and isinstance(job.get("start"), dict):
            # nothing goes on any more: only how the job was started, and why a lost one can have ended with the client
            out["start"] = {k: v for k, v in job["start"].items()
                            if k in ("method", "tried_before_and_not_used") or k == "warning" and state == LOST}
        if state == RUNNING:
            out["exit_code_meaning"] = ("no result yet: the job has not reported (see note)" if job.get("note") else
                                        "still running: no result yet")
        elif state == FINISHED:
            how = how_it_ended(code)
            out["exit_code_meaning"] = (job.get("error", "") if code is None else meaning(kind, code) if not how else
                                        how + (self._after_a_crash(job, forced) if kind in PIPELINE_KINDS else CHECK_ENDED))
        elif state == CANCELLED:
            out["exit_code_meaning"] = "cancelled on request; failed." + (
                " This is not a result: nothing is known from it" if kind != "convert" else FORCED_TEXT if forced else
                " Series that were in work count as failed and are converted again by the next run" + (
                    ". A stop during render or analyse leaves the converted images as they are; pictures, figures and tables that were "
                    "not finished then are made by the next run with these steps (improc_qa names the series without them)"
                    if {"render", "analyse", "analyze"} & {step.strip() for step in str(job.get("steps", "")).split(",")} else ""))
        else:
            out["exit_code_meaning"] = job.get("error", "") + (
                FORCED_TEXT if forced and not job.get("command_still_runs") else "")
        # a file of lines that stays closed must not take away what is known of the job
        try:
            console = self.jobs.console_tail(job["job_id"], 400)
        except OSError as err:
            console = None
            if not not_yet(job, err):
                out["console_note"] = NOT_READ.format(name="console.txt", err=err)
        if state == FINISHED and code == 1 and kind in RESULT_LINES:       # a run logs its errors itself and goes on
            if console is None:
                out["exit_code_meaning"] = NO_CONSOLE
            elif not any(line.startswith(RESULT_LINES[kind]) for line in console):
                out["exit_code_meaning"] = (READ_ERROR if kind == "verify_series" and not any(
                    NOT_STARTED.match(line) for line in console) else NO_RESULT)
        if kind in ("check_sources", "verify_series", "qa") and state == FINISHED and code in (0, 1):
            said = [middle_out(line.strip()) for line in self._said(job, "") or () if CHECK_WARNS.match(line)]
            if said:
                out["warnings"] = {"lines_total": len(said), "lines": said[:20]}
                out["exit_code_meaning"] += CHECK_WARNED.format(n=len(said))
            if code == 0 and any(line.startswith("VERIFIED AGAINST BIO-FORMATS ALONE: ") for line in console or ()):
                out["exit_code_meaning"] += ALONE
        if kind == "check_sources" and state == FINISHED and code == 1:
            links = [middle_out(line.strip()) for line in self._said(job, "NOT CHECKED") or () if LINK_LINE.match(line)]
            if links:
                out["console_notes"] = links[:20]
                out["exit_code_meaning"] += LINKS.format(n=len(links))
        if kind == "qa" and state == FINISHED:             # after ImProc 1.4.2: what is not there and does not change the exit code
            notes = [middle_out(line) for line in console or () if line.startswith("qa_full_run: note: ")]
            if notes:
                out["console_notes"] = notes[:20]
                out["exit_code_meaning"] += QA_NOTES.format(n=len(notes))
        if kind == "verify_output" and state == FINISHED:
            steps = [middle_out(line.strip()) for line in self._said(job, "STEP ") or () if STEP_LINE.match(line)]
            if steps and code == 1:
                if any(line.startswith("verify: ") and line.rstrip().endswith(FILES_MATCH) for line in console or ()):
                    out["exit_code_meaning"] = STEPS_ONLY
                out["steps_not_ok"] = {"steps_total": len(steps), "steps": steps[:20]}
                out["exit_code_meaning"] += STEPS.format(n=len(steps))
            if code == 1 and "--include-superseded" in (job.get("command") or []):
                out["exit_code_meaning"] += SUPERSEDED_TOO
            busy = code in (0, 1) and self._what_was_not_checked(job, out)
            notes = [middle_out(line) for line in console or () if line.startswith(("NOTE: ", "NOT CHECKED: "))]
            if notes:                                      # since ImProc 1.4.0
                out["console_notes"] = notes[:20]
            loose = next((line for line in notes if line.startswith("NOT CHECKED: ")), None)
            if loose and code in (0, 1) and not busy:
                out["exit_code_meaning"] += LOOSE_FILES.format(n=loose.split()[2])
            if code in (0, 1) and not busy:
                stopped = self._stopped_run(job) if code == 1 else None          # ImProc 1.3.1 does not say so
                if any(line.startswith("NOTE: a run in") for line in notes):
                    out["exit_code_meaning"] += STOPPED_THERE
                elif stopped:
                    out["exit_code_meaning"] += STOPPED_JOB.format(job=stopped)
        out["console_tail"] = (console or [])[-tail_lines:] if tail_lines else []
        if job.get("run_log"):
            begin, end = self._place_in_log(job)
            try:
                out["run_log_tail"] = read_tail(job["run_log"], tail_lines, start=begin or 0, end=end)
            except OSError as err:
                out.update(run_log_tail=[], run_log_note=NOT_READ.format(name="run.log", err=err))
            else:
                if begin is None or (state != RUNNING and tail_lines > 0 and not out["run_log_tail"]
                                     and not ran_nothing(job)):
                    out["run_log_note"] = NO_LOG_LINES + (". console_tail has the lines that the job printed"
                                                          if out["console_tail"] else "")
        if kind in PIPELINE_KINDS and state == FINISHED and code == 1:
            why = [line[line.index("exit code 1: "):] for line in self._said(job, "exit code 1: ") or ()]
            if why:
                stop = [found[2] for text in ("STOPPED: ", "ERROR earlier_images.csv in ")
                        for found in map(STOP_LINE.match, self._said(job, text) or ()) if found]
                inside = [line[line.index("catalog FAILED: "):]
                          for line in self._said(job, "catalog FAILED: the source folder ") or ()]
                out["exit_code_meaning"] += ". ImProc says: " + "; ".join(middle_out(s) for s in inside[:3] + stop[-1:] + why[-2:])
            elif self._no_reason(job):
                out["exit_code_meaning"] = self._no_reason(job) + self._after_a_crash(job, forced)
        if kind in PIPELINE_KINDS and state == FINISHED and code == 2:         # why, for example that another run uses the work_dir
            why = [line for line in console or () if line.startswith("lmproc: ")]
            if why:
                out["exit_code_meaning"] += ". ImProc says: " + middle_out(why[-1])
        if kind in PIPELINE_KINDS and job.get("work_dir"):
            # a later run can start, or write its tables, while the records and tables are read: once more then, which finds
            # that run. None writes them so often that five times are not enough
            for _ in range(5):
                found, now, later = copy.deepcopy(out), table_stamps(job["work_dir"]), self._later_run(job)
                self._describe_run(job, found, forced, now, later)
                if table_stamps(job["work_dir"]) == now and self._later_run(job) == later:
                    break
            out = found
        if kind in PIPELINE_KINDS:
            self._which_improc_ran(job, out)
            self._what_improc_warned_of(job, out)
        return records.shorten(out)

    def _no_reason(self, job: dict) -> str | None:
        """What to say of a run that ended with exit code 1 although ImProc does not say why, as it does for each end of its
        own ("exit code 1: ...", or that an exception stopped it): Java ended the process, or somebody did. The words of Java
        alone do not tell: they can be of a worker process of --jobs, and the run went on."""
        said = self._said(job, "") if job.get("exit_code") == 1 else None
        if not said or any("exit code 1: " in line or OWN_ERROR in line for line in said):
            return None
        if any(text in line for line in said for text in JAVA_CRASHED):
            return JAVA_ENDED
        # an error of Python, or Java or a part of ImProc that did not start: the last lines say so
        return None if any(line.startswith("Traceback (") or NOT_STARTED.match(line) for line in said) else NO_REASON

    def _wrote_manifests(self, job: dict) -> bool | None:
        """Whether a run wrote its manifests, by its own console lines: a process can also crash after its last file. At its
        start ImProc 1.4.0 writes those of an earlier run that was stopped, which are not meant. None: not known."""
        said = self._said(job, "provenance manifest: ")
        if said is None:
            return None
        return any(line.startswith("provenance manifest: ") and EARLIER_RUN not in line for line in said
                   ) or bool(self._said(job, OWN_ERROR) or self._said(job, OWN_STOP))

    def _after_a_crash(self, job: dict, forced: bool) -> str:
        """What is to be said of a run that the operating system ended."""
        manifest, before = "", job.get("manifests_before")
        if self._wrote_manifests(job) is False:
            manifest = NO_END
            if before and before == manifest_stamps(*before):      # the folders are as they were: the check finds what it did
                manifest += OLD_MANIFEST if any(stamp and lies_in(folder, job.get("output_root"))
                                                for folder, stamp in before.items()) else NO_MANIFEST
        return RUN_ENDED.format(manifest=manifest, force=", with force as this run" if forced else "") + (
            "." + FORCED_TEXT if forced else "") + (JPEG_XR_TEXT if self._said(job, JPEG_XR) else "")

    def _said(self, job: dict, text: str) -> list | None:
        """The lines with a text in the console output of a job; None when it cannot be read just now, or is not there."""
        try:
            return self.jobs.console_lines(job["job_id"], text)
        except OSError:
            return None

    def _said_of_run(self, job: dict, text: str, out: dict) -> list:
        """As _said, for the answer `out` about a run. When the console cannot be read, the answer says so, and plain_success
        is not true: what would make it false can stand in the lines."""
        try:
            return self.jobs.console_lines(job["job_id"], text)
        except OSError as err:
            if not not_yet(job, err):
                out.setdefault("console_note", NOT_READ.format(name="console.txt", err=err))
            if out.get("plain_success"):
                out["plain_success"] = None
            return []

    def _which_improc_ran(self, job: dict, out: dict) -> None:
        """Add the version of ImProc that made this run, and what an earlier one gets wrong without a word: an answer about its
        images must not depend on whether improc_environment was called before. Both are of this job and stay true."""
        found = [line[2] for line in map(VERSION_LINE.match, self._said_of_run(job, "lmproc ", out)) if line]
        if not found:                                   # it ended before it said so, or its console cannot be read just now
            return
        out["improc_version"] = found[0]
        if job["kind"] == "convert" and job["state"] == FINISHED and job.get("exit_code") in (0, 1):
            out["citation"] = citation(found[0], job.get("improc_mcp_version"), KEPT_IMAGES)
        if found[0] == "1.4.1" and job["kind"] == "convert":        # a note only: plain_success stays as it is
            out["improc_version_note"] = f"this run was made with ImProc 1.4.1. {FAULT_OF_141}"
        if not has_the_fault(found[0]):
            return
        out["improc_version_problem"] = f"this run was made with ImProc {found[0]}. {FAULT_OF_EARLIER_VERSIONS}"
        if out["ok"]:
            self._no_plain_success(out)
            out["exit_code_meaning"] += EARLIER_IMPROC.format(version=found[0])

    @staticmethod
    def _no_plain_success(out: dict) -> None:
        """Set plain_success to false beside exit code 0; the caller adds the reason."""
        if out["plain_success"] is None and "not_taken_in_unknown" in out:       # no reason as long as the value was null
            out["exit_code_meaning"] += LEFT_OUT_UNKNOWN
        out["plain_success"] = False

    def _what_improc_warned_of(self, job: dict, out: dict) -> None:
        """Add the WARNING lines of a run. ImProc's exit code does not count them, also not one that says that images of an
        earlier version are wrong. The lines are of this job and stay true after a later one."""
        held = [found[2] for found in map(UNDATED.match, self._said_of_run(job, "NOT CONVERTED: ", out)) if found]
        if held and job["state"] == FINISHED and job.get("exit_code") in (0, 1) and "series_without_a_date" not in out:
            if out["ok"]:
                self._no_plain_success(out)
            out["exit_code_meaning"] += (NOT_PLAIN if out["ok"] else ". ") + HELD_UNDATED.format(n=held[-1])
        said = [line for line in self._said_of_run(job, "WARNING", out) if WARNS.match(line)]
        if not said:
            return
        said.sort(key=lambda line: not STEP_WARNS.match(line))          # those of a whole step first
        out["warnings"] = {"lines_total": len(said), "lines": [middle_out(line.strip()) for line in said[:20]]}
        if any(CUT_MARK in line for line in out["warnings"]["lines"]):
            out["warnings"]["note"] = CUT_LINES
        if any(WRONG_SIZE_LINE in line for line in said):                # also beside exit code 1, which such an image gives
            out["exit_code_meaning"] += WRONG_SIZES
        if any(REPLACED_LINE in line for line in said):
            out["exit_code_meaning"] += REPLACED_SOURCES
        total, said = len(said), [line for line in said if not any(text in line for text in (HEAP_MAY_FAIL, *TABLE_NOT_USED))]
        if not out["ok"] or not said:
            return
        self._no_plain_success(out)
        if "later_run" not in out:           # what source_check says already of a file or series is not said again
            check = out.get("source_check", {})
            parts = [(check.get(part, {}), key) for part in ("to_look_at", "converted_with_a_warning")
                     for key in ("series_ok", "source_files")]
            named = [e.get("source") or e.get("path") for part, key in parts for e in part.get(key, ())]
            more = any(part.get(key + "_total", 0) > len(part.get(key, ())) for part, key in parts)       # not all are named
            told = [e["record_warning"] for e in parts[2][0].get("series_ok", ())]
            said = [line for line in said if not any(text in line for text in told)
                    and not (any(text in line for text in IN_THE_RECORDS)
                             and (more or any(f"WARNING {path}: " in line for path in named)))]
        if said:
            others = OTHER_LINES.format(total=total) if len(said) < total else ""
            out["exit_code_meaning"] += WARNED.format(n=len(said), others=others)

    def _place_in_log(self, job: dict) -> tuple:
        """Where the lines of a job in run.log begin and end (None: at the end of the file); (None, 0) when the file is
        not the one that the job wrote to."""
        begin, end = job.get("run_log_offset", 0), job.get("run_log_end")
        if end is None and job["state"] != RUNNING:        # it did not report its end: the lines up to the next run
            end = min((j["run_log_offset"] for j in self._jobs_on(job["work_dir"])
                       if j["job_id"] > job["job_id"] and "run_log_offset" in j), default=None)
            if end is not None and end < begin:
                return None, 0
        elif end and job.get("run_log_mark"):
            try:
                same = os.path.getsize(job["run_log"]) >= end and log_mark(job["run_log"], end) == job["run_log_mark"]
            except OSError:
                same = False
            if not same:
                return None, 0
        return begin, end

    def _what_was_not_checked(self, job: dict, out: dict) -> bool:
        """Add to the answer about `improc verify` what its exit code does not say: that a run was at work on the folder
        meanwhile (True), or that OME-TIFFs lie there which no manifest lists."""
        target, begun, ended = job.get("target") or "", job.get("started_utc") or "", job.get("ended_utc") or ""
        for j in self.jobs.list():
            if j["kind"] in PIPELINE_KINDS and not ran_nothing(j) and (
                    overlap(target, j.get("output_root")) or overlap(target, j.get("work_dir"))):
                # whole seconds: a run that ended in the second in which the check began was over by then, and one that
                # was started in the second in which the check ended had replaced nothing yet
                if (j.get("started_utc") or "") < ended and (
                        self._at_work(j) or (j.get("ended_utc") or "") > begun):
                    out["exit_code_meaning"] += MEANWHILE.format(job=j["job_id"])
                    return True
        if os.path.isdir(target):
            try:
                loose = records.in_no_manifest(target, self.roots)
            except (records.RecordError, OSError, AttributeError, KeyError, TypeError, ValueError) as err:
                # refused, damaged, or not as ImProc writes it
                out["ome_tiffs_not_checked"] = {"unknown": f"{type(err).__name__}: {err}"}
                out["exit_code_meaning"] += NOT_LOOKED_FOR
                return False
            if loose:
                out["ome_tiffs_not_checked"] = {"files_total": len(loose), "files": loose[:20]}
                out["exit_code_meaning"] += NOT_LISTED.format(n=len(loose))
        return False

    def _stopped_run(self, check: dict) -> str | None:
        """The last run with force before a check, if it was stopped or crashed before it wrote its manifests. It may have
        replaced files of the checked folder which the manifests still list as they were: a later run without force keeps
        those files and does not list them again. ImProc 1.4.0 lists them at the start of the next run, whatever becomes of
        that run, and says so: then None, because a file that differs is explained by nothing."""
        target = check.get("target")
        for j in self.jobs.list():                                 # the newest first
            if j["job_id"] >= check["job_id"] or j["kind"] not in PIPELINE_KINDS or not (
                    overlap(target, j.get("output_root")) or overlap(target, j.get("work_dir"))):
                continue
            if j["kind"] == "convert" and "--force" in j["command"] and not ran_nothing(j):
                stopped = j["state"] != RUNNING and (
                    j["state"] in (CANCELLED, LOST) or j.get("exit_code") not in (0, 1, 2) or self._no_reason(j))
                return j["job_id"] if stopped and not self._wrote_manifests(j) else None
            if any(EARLIER_RUN in line for line in self._said(j, "provenance manifest: ") or ()):
                return None
        return None

    def _describe_run(self, job: dict, out: dict, forced: bool, now: dict, later: str | None) -> None:
        """Add to `out` what ImProc's records and tables say about a catalogue or conversion. now, later: the stamps of the
        tables and the newest later run, before anything is read."""
        work, state, code = job["work_dir"], job["state"], job.get("exit_code")
        steps = [step.strip() for step in str(job.get("steps", "")).split(",")]
        converts = "convert" in steps

        # Which tables did this job write? ImProc leaves those of an earlier run in place until it writes its own,
        # and a later run replaces those of this job. A later job that ran nothing changed nothing.
        before, after = job.get("tables_before") or {}, job.get("tables_after")
        busy = next((records.start_of(j) for j in self._jobs_on(work)       # this job or a later one
                     if j["kind"] == "convert" and self._at_work(j)), None)
        replaced = bool(later) if after is None else after != now
        own = [n for n in now if now[n] != before.get(n) and (now[n] == after.get(n) if after else not later)]
        stale = bool(later or replaced)
        if stale:
            out["later_run"] = {"job_id": later, "note": (
                ("a later run used the same work_dir" if later else
                 "the tables in work_dir are not those that this job left: they were replaced, changed or moved since, for "
                 "example by a run that this server did not start")
                + ": series and source_check describe the records as they are now, not what this job left. The files that "
                  "only this job could not open are in the catalog_files.csv that the later run kept in _superseded in "
                  "work_dir (improc_read_records what=superseded lists it)")}

        try:
            entries = records.series_status(work, self.roots)
        except (records.RecordError, OSError) as err:
            out["series"] = {"unknown": str(err)}
            out["plain_success"] = None if out["ok"] else False                 # the records cannot say it (any more)
        else:
            since = records.start_of(job)
            ended = records.started(job.get("ended_utc")) if state != RUNNING else 0          # later records are of another run
            mine, older, waiting, outside, none = [], [], 0, 0, 0
            for e in entries:
                if e["status"] == records.NO_RECORD:
                    none += 1
                elif e["status"] == records.OUTSIDE:
                    outside += 1
                elif not records.written_since(e, *since):
                    older.append(e)
                elif (busy is not None and e["status"] == records.NOT_CONVERTED and not e.get("error")
                      and records.written_since(e, *busy)):
                    waiting += 1          # written for every series of a file before the first one is converted
                    e["waits"] = True
                elif ended and records.written_since(e, ended):
                    older.append(e)       # not of this job either: a later run wrote it
                else:
                    mine.append(e)
            if state == RUNNING and converts:
                # records of earlier runs are not results of this job: they are counted apart until it ends
                series, counted = records.count_status(mine), mine
                series["to_convert"] = len(entries)
                series["records_of_earlier_runs"] = records.count_status(older)["by_status"]
                series["no_record_yet"] = none
                if waiting:
                    series["waiting_output_moved_aside"] = waiting
                if outside:
                    series["records_outside_roots"] = outside
                series["note"] = (
                    "the job is still running: verified_ok, not_verified and by_status count only the conversion "
                    "records written since this job started. records_of_earlier_runs counts the older ones: "
                    + ("this job replaces those of the series it selected" if forced else
                       "ImProc keeps the verified ones whose files are unchanged, except some of an earlier version that can be "
                       "wrong, and converts the others again")
                    + " (the times in the records are whole seconds; for a record begun in the second in which the job "
                      "started, the time of its file decides). no_record_yet = not converted yet, in work now, or failed "
                      "without a record (ERROR lines in run.log)."
                    + (" waiting_output_moved_aside = series whose earlier output was moved aside and whose new "
                       "conversion has not ended: not failures." if waiting else "")
                    + (" records_outside_roots = records this server may not read." if outside else "")
                    + " to_convert = every series the catalogue marks to convert, not only those this run selected")
            else:
                series, counted = records.count_status(entries), entries
                series["note"] = ("counted now from the conversion records of every series the catalogue marks to "
                                  "convert (not only those this run selected, and including records of earlier runs); "
                                  "verified_ok = records with status \"ok\", without those whose OME-TIFF is gone "
                                  "(OUTPUT_MISSING) or has another number of bytes than the record says "
                                  "(OUTPUT_CHANGED), and those of another source file or, as the step report found, of "
                                  "an earlier state of it (RECORD_OF_ANOTHER_SOURCE)")
                beside = self._beside(job) if converts and state != RUNNING and not stale else None
                if beside:
                    series["note"] += (f". Which records this job wrote is not known: job {beside}, with another work_dir, wrote into the same "
                                       "output_root at the same time. Use one output_root for each configuration")
                elif converts and state != RUNNING and not stale:
                    series["records_written_by_this_job"] = records.count_status(mine)["by_status"]
                    series["note"] += (". records_written_by_this_job is the part of them that is new since the job "
                                       "started: a series that ImProc took as already done gets no new record, and one whose new "
                                       "conversion ended with an error can still have its earlier record with status "
                                       "ok (ERROR lines in run.log)")
                command = job.get("command") or ()
                if {"--match", "--match-base", "--limit"} & set(command) and not stale and not ran_nothing(job):
                    try:
                        taken = {id(e) for e in selected(entries, command)}
                    except re.error:              # ImProc refuses such an expression (exit code 2), and has not ended yet
                        taken = {id(e) for e in entries}
                    old = by_earlier_version([e for e in entries if id(e) not in taken])
                    if old:
                        series["note"] += OLD_NOT_SELECTED.format(n=old["converted_by_earlier_version"]["series_total"])
                if none:
                    series["note"] += (". NO_RECORD = selected by no run yet, or its output folder is no longer there, or "
                                       "failed with an error that is only in run.log (improc_read_records what=run_log, "
                                       "name=ERROR): not in failed_records")
                if waiting:
                    series["waiting_output_moved_aside"] = waiting
                    series["note"] += (". waiting_output_moved_aside = series (FAILED_NOT_CONVERTED) whose earlier output "
                                       "was moved aside by the run that is at work now and whose new conversion has not "
                                       "ended: not in failed_records")
            if "catalog" in steps and "catalog_series.csv" not in own and not stale:
                series["catalogue_note"] = ("the catalogue step of this job has written no table"
                                            + (" yet" if state == RUNNING else "")
                                            + ": these are the series of an earlier catalogue")
            bad = [e for e in counted if (e["status"] not in records.NOT_A_FAILURE or e.get("source_replaced"))
                   and not e.pop("waits", None)]
            series["failed_records"] = bad[:20]
            series["failed_records_total"] = len(bad)
            out["series"] = series

            looked = "source_checks.csv" in own              # this job checked source files, and wrote the table
            try:
                check = records.source_check(work, counted, table=looked or not (state == RUNNING and converts),
                                             catalogued=entries)
            except records.RecordError as err:
                check = {"unknown": str(err)}
            if check:
                out["source_check"] = check
                if converts and state != RUNNING and not looked and not stale:
                    check["note"] = ("this job wrote no source_checks.csv (it did not come to the end of the convert step): "
                                     "what is said here of a file that none of its records names is of an earlier run, and "
                                     "out of date if the file was copied again since")
            # ImProc's exit code is not changed; these two say what it does not
            if "incomplete" in check and state == FINISHED and looked and not stale:
                # ImProc keeps the rows of files that a run did not select. A refused file whose series have a verified
                # output gets no new record, and so does a file that is converted all the same: only the log tells. The
                # console has the same lines and stays with the job
                try:
                    said = [line for text in (CUT_LINE, WHOLE_LINE) for line in self.jobs.console_lines(job["job_id"], text)]
                except OSError:
                    said = None                              # console_note says so
                if code == 1 and (any(e["status"] == records.SOURCE_REFUSED for e in mine)
                                  or any("series not converted" in line for line in said or ())):
                    out["exit_code_meaning"] += (". SOURCE INCOMPLETE: " + check["incomplete"]["meaning"]
                                                 + " (see source_check.incomplete)")
                here = {e["source"] for e in mine if records.INCOMPLETE == e.get("source_check")
                        or e["status"] == records.SOURCE_REFUSED}
                earlier = [f["path"] for f in check["incomplete"]["source_files"] if said is not None
                           and f["path"] not in here and not any(f["path"] in line for line in said)]
                if earlier:
                    check["note"] = (f"no line and no record of this job says that {len(earlier)} of the files shown under "
                                     f"incomplete is incomplete (the first: {earlier[0]}): an earlier run found them so, and "
                                     "ImProc keeps its rows and records")
            if state == FINISHED and code == 1 and not stale:
                # ImProc writes no record of the refusal over that of an output it had verified before: only its line names the
                # file then. A record of the second in which the job started is not in `mine`: the line counts too
                said = [line for line in self._said(job, SUSPECT_LINE) or () if "series not converted" in line]
                kept = sorted({e["source"] for e in entries if e["verified"]
                               and any(f"ERROR {e['source']}: {SUSPECT_LINE}" in line for line in said)})
                refused = records.with_other_part(records.MEANINGS[records.SUSPECT_REFUSED], *said)
                if kept:
                    part = check.setdefault("refused_suspect", {"meaning": refused})
                    part["refused_with_an_earlier_output"] = {
                        "meaning": records.KEPT_TEXT, "source_files_total": len(kept), "source_files": kept[:20]}
                    out["source_check"] = check
                if said or any(e["status"] == records.SUSPECT_REFUSED for e in mine):
                    out["exit_code_meaning"] += f". SOURCE REFUSED: {refused} (see source_check and warnings)"
            for key in ("to_look_at", "converted_with_a_warning", "incomplete", "refused_suspect", "unknown"):
                if key in check and out["ok"] and not stale:
                    n = check[key].get("source_files_total") if key != "unknown" else None
                    why = CHECK_REASONS[key].format(n=n) if key in CHECK_REASONS else check[key]["meaning"]
                    out["exit_code_meaning"] += f"{NOT_PLAIN}{why} (see source_check.{key})"
            faults = [e["status"] for e in entries if e["status"] in records.OUTPUT_FAULTS]
            for fault in sorted(set(faults), reverse=True) if state == FINISHED and code in (0, 1) and not stale else ():
                out["exit_code_meaning"] += (NOT_PLAIN if code == 0 else ". ") + (
                    f"{fault.replace('_', ' ')}: of {faults.count(fault)} series the record says ok and the OME-TIFF "
                    f"{records.OUTPUT_FAULTS[fault]} (see series.failed_records, status {fault})")
            replaced = sum(bool(e.get("source_replaced")) for e in entries)
            if replaced and out["ok"] and not stale:
                out["exit_code_meaning"] += NOT_PLAIN + (
                    f"SOURCE FILES CHANGED: when the step report last ran, the source file of {replaced} series was not the file "
                    f"that was converted (see series.failed_records, status {records.OTHER_SOURCE})")
            # of the job, not of a later one: null = not known any more, or not known while a record cannot be read (it can
            # hold any status, also a mark of the source file)
            unread = any(e["status"] in (records.UNREADABLE, records.OUTSIDE) for e in counted)
            left, unseen = 0, False
            if {"render", "analyse", "analyze"} & set(steps) and not converts and out["ok"] and not stale:
                # by its lines, and by the records: analyse of ImProc 1.3.1 has no line about a series that was never converted,
                # and neither step has one when the record is of another file. Only the lines know of a record outside the roots and
                # of a source file that was replaced: when it is gone now, ImProc leaves nothing out
                lines = 0
                for text in LEFT_OUT:
                    try:
                        lines += len(self.jobs.console_lines(job["job_id"], text))
                    except OSError as err:
                        unseen = True
                        out.setdefault("console_note", NOT_READ.format(name="console.txt", err=err))
                part = {"--match", "--match-base", "--limit"} & set(job["command"])
                if part:
                    left = 0 if lines else sum(1 for e in selected(entries, job["command"])
                                               if e["status"] in (records.NO_RECORD, records.OTHER_SOURCE)
                                               and not e.get("source_replaced"))
                else:
                    left = sum(1 for e in entries if not e.get("source_replaced") and e["status"] not in (
                        records.VERIFIED, *records.OUTPUT_FAULTS, records.UNREADABLE, records.OUTSIDE))
                # a record that cannot be read, or may not be, can be one more of them
                which = (f"{'at least ' if unread else ''}{left} series{' that this run selected' if part else ''} have no "
                         "verified OME-TIFF (see series)" if left else
                         "ImProc left out series of this run, because it counts them as not converted or not verified (see "
                         "console_tail)")
                left = left or lines
                if left:
                    other = any(e["status"] == records.OTHER_SOURCE for e in selected(entries, job["command"]))
                    out["exit_code_meaning"] += NOTHING_MADE.format(which=which) + (OF_ANOTHER_FILE if other else "")
            gone = 0
            if converts and out["ok"] and not stale:
                try:
                    gone = sum(1 for e in selected(entries, job.get("command") or []) if not e.get("source_replaced") and e["status"] not in (
                        records.VERIFIED, *records.OUTPUT_FAULTS, records.UNREADABLE, records.OUTSIDE))
                except re.error:                       # ImProc refuses such an expression
                    pass
                if gone:
                    out["exit_code_meaning"] += NOT_THERE_NOW.format(n=gone)
            others = []
            if converts and state == FINISHED and out["ok"] and not stale and ended:
                others = records.replaced_other_sources(mine, since[0], ended, self.roots)
                if others:
                    out["replaced_images_of_other_sources"] = {"meaning": OTHERS_TEXT, "series_total": len(others), "series": others[:20]}
                    out["exit_code_meaning"] += OTHERS.format(n=len(others))
            wrong = bool(check or faults or left or replaced or gone or others)
            if converts and state == FINISHED and self._said(job, "of the earlier conversion of "):
                out["exit_code_meaning"] += PICTURES_ASIDE
            if "render" in steps and state == FINISHED and code in (0, 1) and not stale:
                try:
                    bare = pngs_without_a_bar(work)
                except records.RecordError:
                    bare = {}
                if bare:
                    out["pngs_without_scale_bar"] = bare
                    out["exit_code_meaning"] += NO_BAR.format(n=bare["pngs_total"])
            out["plain_success"] = (None if out["ok"] and (stale or (unread or unseen) and not wrong)
                                    else out["ok"] and not wrong)

        try:
            found = records.not_taken_in(work, own, too_long=not stale and state != RUNNING)
        except records.RecordError as err:
            found = {"not_taken_in_unknown": str(err)}
        out.update(found)
        # an image is no better after a run without the step catalog
        try:
            doubts = doubts_of_the_catalogue(work)
        except records.RecordError as err:
            doubts = {}
            if out["ok"] and not stale:
                found.setdefault("not_taken_in_unknown", str(err))
                out["not_taken_in_unknown"] = found["not_taken_in_unknown"]
        out.update(doubts)
        # also after a later run, as long as the catalogue is the one of this job
        if doubts and out["ok"] and (not stale or after and all(after.get(n) == now[n] for n in ("catalog_files.csv", "catalog_series.csv"))):
            out["plain_success"] = False
            for key, part in doubts.items() if state == FINISHED else ():
                out["exit_code_meaning"] += NOT_PLAIN + DOUBTS[key].format(n=part.get("series_total") or part.get("source_files_total"))
        # images that are not converted although exit code 0 can stand beside them
        missed = [(n, what, key) for n, what, key in (
            (found.get("series_without_a_date", {}).get("series_total", 0),
             "series without an acquisition date", "series_without_a_date"),
            (found.get("source_files_without_pixel_data", {}).get("source_files_total", 0),
             "source file(s) without their pixel files", "source_files_without_pixel_data"),
            (found.get("source_files_taken_for_thumbnails", {}).get("source_files_total", 0),
             "source file(s) taken for thumbnails", "source_files_taken_for_thumbnails"),
            (found.get("folders_not_read", {}).get("folders_total", 0) if code == 0 else 0,     # in output_root, before 1.4.1
             "folder(s) in the sources that were not searched", "folders_not_read"),
            (found.get("series_with_too_long_paths", {}).get("series_total", 0) if code == 0 else 0,     # not selected
             "series with too long output paths", "series_with_too_long_paths")) if n]
        if missed and out["ok"]:      # known from the tables of this job, whatever a record holds and also after a later run
            out["plain_success"] = False
        if "not_taken_in_unknown" in found and out["ok"] and out["plain_success"] is not None:
            out["plain_success"] = False
            out["exit_code_meaning"] += LEFT_OUT_UNKNOWN
        if out["ok"] and not stale and "catalog" not in steps and "not_taken_in_unknown" not in out:
            try:
                earlier = records.not_taken_in(work, ("catalog_files.csv", "access_denied.csv"))
            except records.RecordError as err:
                earlier = {}
                out["exit_code_meaning"] += LEFT_OUT_UNKNOWN
                out.update(not_taken_in_unknown=str(err), plain_success=False)
            lacks = "; ".join(text.format(n=earlier[key].get("source_files_total") or earlier[key].get("folders_total"))
                              for key, text in NOT_IN_CATALOGUE if key in earlier)
            if lacks:
                out["plain_success"] = False
                out["exit_code_meaning"] += EARLIER_CATALOGUE.format(what=lacks)
        if missed and state == FINISHED and code in (0, 1):
            nothing_else = code == 1 and out.get("series", {}).get("to_convert") == 0
            out["exit_code_meaning"] += (
                (NOT_PLAIN if code == 0 else ". ") + "LEFT OUT BY THE CATALOGUE, "
                + ("and there was nothing else to convert: " if nothing_else else "which the exit code does not say: ")
                + "; ".join(f"{n} {what} (see {key})" for n, what, key in missed))
        if state == FINISHED and code == 1:
            for key, files, text, advice in (
                    ("unreadable_source_files", "source_files",
                     "UNREADABLE SOURCE FILES: the catalogue could not open {n} vendor file(s), or refuses to ({names})",
                     ". The reason given for each says what is wrong and, where ImProc knows it, what to do; where it is only "
                     "an error of Bio-Formats, a file that is cut short can be the cause: run improc_check_sources on it"),
                    ("series_with_too_long_paths", "series",
                     "OUTPUT PATHS TOO LONG: {n} series of the catalogue are held back and not converted ({names})", ""),
                    ("folders_not_read", "folders",
                     "SOURCE FOLDERS NOT READ: {n} folder(s) or link(s) in the sources were not searched ({names})",
                     ". The error given for each says why")):
                if key in found:
                    total = found[key][files + "_total"]
                    names = (", ".join(str(f.get("name") or f["path"]) for f in found[key][files][:5])
                             + (", ..." if total > 5 else ""))
                    out["exit_code_meaning"] += ". " + text.format(n=total, names=names) + advice + f" (see {key})"

    # ------------------------------------------------------------------ environment
    def environment(self) -> dict:
        """Versions, whether ImProc's environment has Java and Bio-Formats (no Java is started), and whether its NumPy can
        calculate."""
        out = {"improc_mcp_version": __version__, "improc_versions_expected": list(IMPROC_VERSIONS),
               "improc_python": self.python, "roots": self.roots.folders, "state_dir": self.jobs.state_dir}
        try:
            run = self._ask_python("-c", PROBE, timeout=120)
        except (OSError, subprocess.TimeoutExpired) as err:
            out.update(ok=False, problems=[f"{self.python} could not be run: {err}"])
            return out
        line = next((ln for ln in run.stdout.splitlines() if ln.startswith("IMPROC_MCP_PROBE ")), None)
        if line is None:
            out.update(ok=False, problems=[f"the check ended with exit code {run.returncode}: "
                                           f"{(run.stderr or run.stdout).strip()[-2000:]}"])
            return out
        probe = json.loads(line[len("IMPROC_MCP_PROBE "):])
        out.update(probe)
        problems = []
        if not probe.get("improc_version"):
            problems.append(f"ImProc cannot be imported by {self.python}: {probe.get('improc_error')}")
        elif probe["improc_version"] not in IMPROC_VERSIONS:
            problems.append(other_version(probe["improc_version"]))
        if not probe.get("bioformats_jar"):
            problems.append(f"Bio-Formats not found: {probe.get('bioformats_jar_error')}")
        elif probe.get("bioformats_jar_is_the_tested_file") is False:
            problems.append(NOT_THE_TESTED_JAR.format(jar=probe["bioformats_jar"], tested=probe["bioformats_tested"]))
        elif probe.get("bioformats_jar_unread"):
            problems.append(JAR_UNREAD.format(jar=probe["bioformats_jar"], err=probe["bioformats_jar_unread"]))
        if not probe.get("jvm"):
            problems.append(f"Java not found: {probe.get('jvm_error')}")
        out["java_and_bioformats_present"] = bool(probe.get("bioformats_jar") and probe.get("jvm"))
        if probe.get("improc_version"):
            wrong = self._cannot_calculate()
            out["matrix_calculation_works"] = not wrong
            if wrong:
                problems.append(wrong)
            else:
                missing = self._second_readers_missing()
                if missing:
                    out["second_readers_missing"] = {"meaning": NO_SECOND_READER, **missing}
        out["ok"] = not problems
        out["problems"] = problems
        if probe.get("improc_version"):
            out["citation"] = citation(probe["improc_version"], __version__)
        if not out["java_and_bioformats_present"]:
            out["consequence"] = ("catalogue, conversion and the check of one series need Java and Bio-Formats "
                                  "and end with exit code 2 without them; the check of an output folder against "
                                  "its manifests and the reading of records work without them")
        if not probe.get("improc_version"):
            out["consequence"] = ("nothing can be catalogued, converted or checked without ImProc; only existing "
                                  "records can be read. Set IMPROC_MCP_PYTHON to the Python of ImProc's environment")
        return out

    def _second_readers_missing(self) -> dict:
        """{file type: [package: why]} of the formats that ImProc cannot decode a second time here. {} also when that cannot be found
        out: the runs then say it."""
        try:
            said = self._ask_python("-c", READERS, timeout=120).stdout.splitlines()
        except (OSError, subprocess.TimeoutExpired):
            return {}
        line = next((ln for ln in said if ln.startswith("IMPROC_MCP_READERS ")), None)
        return json.loads(line[len("IMPROC_MCP_READERS "):]) if line else {}

    def _cannot_calculate(self) -> str | None:
        """What is wrong when a small calculation with matrices does not work. In a process of its own, started as a job is:
        NumPy without its libraries does not raise an error, the process crashes."""
        try:
            run = self._ask_python("-c", CALCULATION, timeout=120)
        except subprocess.TimeoutExpired as err:
            what = f"it did not end within {err.timeout:.0f} s (the computer can also have been busy: ask again)"
        except OSError as err:
            what = f"it could not be started: {err}"
        else:
            if run.returncode == 0:
                return None
            said = [line for line in run.stderr.splitlines() if line.strip()] or ["nothing was said"]
            why = next((line for line in said if "OMP: Error" in line), said[-1])       # the last line is then only a hint
            what = how_it_ended(run.returncode) or (
                "it gave a wrong result" if run.returncode == 97 else f"it ended with exit code {run.returncode} ({why[:500]})")
        return (f"a small calculation with matrices (NumPy) does not work: {what}. The step analyse needs such calculations for "
                "its fits and figures: a run would end there at the latest, or what it gives would be wrong. Most often "
                f"{self.python} has no NumPy, or one whose libraries are missing or there twice: IMPROC_MCP_PYTHON (or --python) "
                "must name the Python of ImProc's own environment; if it does, make that environment again as ImProc's "
                "instructions say")

    # ------------------------------------------------------------------ configuration
    def new_config(self, config_file: str, sources: list, output_root: str, timezone: str,
                   work_dir: str | None = None, config_dir: str | None = None) -> dict:
        """Copy ImProc's own configuration template to a new file and fill in its five required lines."""
        path = self.roots.inside(config_file, "config_file")
        if os.path.exists(path):
            raise Refused(f"{path} exists; an existing configuration is never overwritten")
        if not os.path.isdir(os.path.dirname(path)):
            raise Refused(f"the folder {os.path.dirname(path)} does not exist")
        if not sources or isinstance(sources, str):
            raise Refused("sources must be a list with at least one folder")
        if not isinstance(timezone, str) or not timezone.strip() or timezone.startswith("<"):
            raise Refused("timezone must be an IANA time zone name, for example America/New_York")
        values = {
            "sources": [self.roots.inside(s, "sources") for s in sources],
            "output_root": self.roots.inside(output_root, "output_root"),
            "timezone": timezone.strip(),
        }
        values["work_dir"] = self.roots.inside(work_dir or os.path.join(values["output_root"], "_pipeline"),
                                               "work_dir")
        values["config_dir"] = self.roots.inside(config_dir or os.path.dirname(path), "config_dir")
        for source in values["sources"]:
            if named_in(source, values["output_root"]):
                raise Refused(f"the source folder {source} lies inside output_root ({values['output_root']}). ImProc leaves "
                              "out the subfolders of such a source folder, with all images in them. Choose an output_root "
                              "that holds no source folder")
        self._needs_improc()
        try:
            # ImProc itself meets a wrong name only after it has read all source files
            if self._ask_python("-c", HAS_ZONE, values["timezone"], timeout=60).returncode == 3:
                raise Refused(f"timezone {values['timezone']!r} is not known to {self.python}; no configuration was "
                              "written. It must be an IANA time zone name, for example America/New_York")
            run = self._ask_python("-m", "improc", "templates", "lmproc", "--out", path, timeout=120)
        except (OSError, subprocess.TimeoutExpired) as err:
            raise Refused(f"{self.python} could not be run: {err}; no configuration was written") from err
        if run.returncode != 0 or not os.path.isfile(path):
            self._remove_unfilled(path)          # it would be in the way of the next attempt
            raise Refused(f"ImProc did not write the template (exit code {run.returncode}): "
                          f"{(run.stderr or run.stdout).strip()[-2000:]}")
        with open_to_read(path, encoding="utf8") as fh:
            text = fh.read()
        try:
            for key, pattern in PLACEHOLDERS:
                if len(pattern.findall(text)) != 1:
                    raise Refused(f"the template of the installed ImProc has no single placeholder line for "
                                  f"{key}; nothing was written. Copy the template with "
                                  "`python -m improc templates lmproc --out <file>` and fill it in by hand")
                value = values[key]
                if key == "sources":
                    text = pattern.sub(lambda m: "\n".join(m.group(1) + json.dumps(v, ensure_ascii=False)
                                                           for v in value), text)
                else:
                    text = pattern.sub(lambda m: m.group(1) + json.dumps(value, ensure_ascii=False), text)
            cfg = yaml.safe_load(text)
            for key in ("output_root", "work_dir", "config_dir", "timezone", "sources"):
                if cfg.get(key) != values[key]:
                    raise Refused(f"{key} did not read back as written; nothing was written")
            with patiently(lambda: open(path, "w", encoding="utf8", newline="")) as fh:
                fh.write(text)
        except Exception:
            os.remove(path)
            raise
        return {"ok": True, "config_file": path, **values,
                "note": "every other setting is ImProc's default from its template; read the file before a run. No tool changes a "
                        "configuration: a person edits the file for any other setting. Give each configuration an output_root of its "
                        "own: two that share one can replace each other's images. "
                        "ImProc itself checks the configuration when it starts and refuses with exit code 2."}

    @staticmethod
    def _remove_unfilled(path: str) -> None:
        """Remove a template that ImProc wrote just now and that has not been filled in; nothing else."""
        try:
            with open_to_read(path, encoding="utf8") as fh:
                unfilled = all(len(pattern.findall(text)) == 1 for text in [fh.read()] for _, pattern in PLACEHOLDERS)
            if unfilled:
                os.remove(path)
        except (OSError, UnicodeDecodeError):
            pass

    # ------------------------------------------------------------------ runs
    def _pipeline(self, kind, config_file, steps, wait_seconds, jobs=None, match=None, match_base=None,
                  limit=None, force=False):
        path, cfg = self._config(config_file)
        command = [self.python, "-m", "lmproc", "--config", path, "--steps", steps]
        if jobs is not None:
            if not isinstance(jobs, int) or isinstance(jobs, bool) or jobs < 1:
                raise Refused("jobs must be a whole number of 1 or more")
            command += ["--jobs", str(jobs)]
        if match:
            command += ["--match", str(match)]
        if match_base:
            command += ["--match-base", str(match_base)]
        if limit is not None:
            if not isinstance(limit, int) or isinstance(limit, bool) or limit < 1:
                raise Refused("limit must be a whole number of 1 or more")
            command += ["--limit", str(limit)]
        if force:
            command += ["--force"]
        return self._start(kind, command, wait_seconds, work_dir=os.path.abspath(cfg["work_dir"]),
                           config_file=path, steps=steps, output_root=os.path.abspath(cfg["output_root"]))

    def catalog(self, config_file: str, wait_seconds: float = 20) -> dict:
        """Run the catalogue step: list the source folders and what would be converted. Converts nothing."""
        return self._pipeline("catalog", config_file, "catalog", wait_seconds)

    def convert(self, config_file: str, steps: str = "catalog,convert", jobs: int | None = None,
                match: str | None = None, match_base: str | None = None, limit: int | None = None,
                force: bool = False, wait_seconds: float = 20) -> dict:
        """Start a run of the given steps and return its job; the conversion goes on in the background."""
        if not isinstance(steps, str) or not steps.strip() or steps.startswith("-"):
            raise Refused("steps must be a comma-separated list, for example catalog,convert")
        return self._pipeline("convert", config_file, steps.strip(), wait_seconds, jobs=jobs, match=match,
                              match_base=match_base, limit=limit, force=force)

    def verify_output(self, target: str, include_superseded: bool = False, wait_seconds: float = 20) -> dict:
        """Check a delivered folder (or one improc_manifest.json) against its manifests: every file is hashed."""
        path = self.roots.inside(target, "target")
        command = [self.python, "-m", "improc", "verify", path]
        if include_superseded:
            command.append("--include-superseded")
        return self._start("verify_output", command, wait_seconds, target=path)

    def check_sources(self, paths: list, counts: bool = False, wait_seconds: float = 20) -> dict:
        """Check vendor files for being complete (python -m lmproc.tools.check_sources). Reads only: --out, which
        would write a table, is never passed."""
        if not paths or isinstance(paths, str):
            raise Refused("paths must be a list with at least one folder or file")
        inside = [self.roots.inside(p, "paths") for p in paths]
        command = [self.python, "-m", "lmproc.tools.check_sources", *inside]
        if counts:
            command.append("--counts")
        return self._start("check_sources", command, wait_seconds, paths=inside)

    def verify_series(self, source: str, series: int, ome_tiff: str, out: str, jvm_heap: str | None = None,
                      wait_seconds: float = 20) -> dict:
        """Check one OME-TIFF against one series of a vendor file, plane by plane (needs Java and Bio-Formats)."""
        if not isinstance(series, int) or isinstance(series, bool) or series < 0:
            raise Refused("series must be a whole number of 0 or more (0-based)")
        out_dir = self.roots.inside(out, "out")
        command = [self.python, "-m", "lmproc", "verify",
                   "--source", self.roots.inside(source, "source"), "--series", str(series),
                   "--ome-tiff", self.roots.inside(ome_tiff, "ome_tiff"), "--out", out_dir]
        if jvm_heap:
            if not re.fullmatch(r"\d+[kmgKMG]", str(jvm_heap)):
                raise Refused("jvm_heap must look like 1g or 4096m")
            command += ["--jvm-heap", str(jvm_heap)]
        return self._start("verify_series", command, wait_seconds, out=out_dir)

    def qa(self, config_file: str, match: str | None = None, match_base: str | None = None,
           limit: int | None = None, wait_seconds: float = 20) -> dict:
        """Run ImProc's check of a full run (python -m lmproc.tools.qa_full_run) on a finished run."""
        path, cfg = self._config(config_file)
        command = [self.python, "-m", "lmproc.tools.qa_full_run", "--config", path]
        if match:
            command += ["--match", str(match)]
        if match_base:
            command += ["--match-base", str(match_base)]
        if limit is not None:
            if not isinstance(limit, int) or isinstance(limit, bool) or limit < 1:
                raise Refused("limit must be a whole number of 1 or more")
            command += ["--limit", str(limit)]
        # with the lock on work_dir: the check of a run that is still going on would be none. The lock makes the
        # folder, so without a run there is no lock
        work = os.path.abspath(cfg["work_dir"])
        used = os.path.isdir(work) or any(j["state"] == RUNNING for j in self._jobs_on(work))
        return self._start("qa", command, wait_seconds, work_dir=work if used else None,
                           config_file=path, reports=os.path.join(work, "reports"))

    # ------------------------------------------------------------------ jobs
    def _goes_on(self, job: dict, wait: float | None = None) -> bool:
        """Is the lock of this job on its work_dir still held? Its command then runs, whatever the heartbeat says. `wait`:
        how long a lock file that is refused is asked for again; 0 where many jobs are looked at."""
        path = job.get("lock_file")
        if not path or f"job {job['job_id']}," not in lock_text(path, wait):
            return False
        try:
            lock = take_lock(path, wait)
        except OSError:        # removed since, or in use by a program that lets nobody write to it. Windows gives such a
            return False       # program no file that the holder of the lock has open for writing: nobody holds it
        if lock is not None:
            close_lock(lock)
        return lock is None

    def _at_work(self, job: dict) -> bool:
        """Whether the command of a job runs now, also when the process that watches it is gone."""
        return job["state"] == RUNNING or job["state"] == LOST and self._goes_on(job, wait=0)

    def _job(self, job_id: str) -> dict:
        """The job. "lost" is said only after a second look: when the computer was asleep, the heartbeat is old until
        the runner's next turn, up to a second later."""
        job = self.jobs.get(job_id)
        if job["state"] == LOST and (self._goes_on(job) or not job.get("lock_file")):
            time.sleep(2.0)
            job = self.jobs.get(job_id)
            if job["state"] == LOST and self._goes_on(job):
                job.update(command_still_runs=True, error=(
                    f"The command still runs ({lock_text(job['lock_file'])}), but the process that watches it has not "
                    "reported for a while: nothing is known about the result yet. Look again later, or stop it with "
                    "improc_cancel_job"))
        return job

    def job_status(self, job_id: str, tail_lines: int = 15) -> dict:
        """State of a job now: running, finished, cancelled or lost; with the last lines of its output."""
        return self._describe(self._job(job_id), min(max(int(tail_lines), 0), 400))

    def job_result(self, job_id: str, wait_seconds: float = 20, tail_lines: int = 40) -> dict:
        """Wait up to wait_seconds for a job to end, then return what job_status returns."""
        end = time.monotonic() + min(max(float(wait_seconds), 0.0), MAX_WAIT)
        while True:
            job = self._job(job_id)
            if job["state"] != RUNNING or time.monotonic() >= end:
                break
            time.sleep(0.25)
        out = self._describe(job, min(max(int(tail_lines), 0), 400))
        if job["state"] == RUNNING:
            out["next"] = "not finished: ask again with improc_job_result or improc_job_status and this job_id"
        return out

    def list_jobs(self, limit: int = 20) -> dict:
        damaged = []
        jobs = self.jobs.list(damaged)
        keys = ("job_id", "kind", "state", "exit_code", "started_utc", "ended_utc", "config_file", "work_dir",
                "target")
        out = {"jobs_total": len(jobs),
               "jobs": [{k: j[k] for k in keys if k in j} for j in jobs[:min(max(int(limit), 1), MAX_JOBS)]]}
        for job, shown in zip(jobs, out["jobs"]):
            if job["state"] == LOST and self._goes_on(job, wait=0):
                shown["command_still_runs"] = True
        if damaged:
            out["damaged_job_records"] = damaged[:MAX_JOBS]      # improc_job_status gives the reason
        return out

    def cancel_job(self, job_id: str) -> dict:
        """Stop a running job, also one that is shown as lost while its command goes on."""
        job = self.jobs.cancel(job_id)
        end = time.monotonic() + (20 if job["state"] == RUNNING or self._goes_on(job) else 3)
        while job["state"] in (RUNNING, LOST) and time.monotonic() < end:
            time.sleep(0.25)
            job = self.jobs.get(job_id)
        if job["state"] == RUNNING:
            return {**self._describe(job, 15), "cancel_note": "the stop was asked for and has not been carried out yet: ask for the state again"}
        if job["state"] == LOST and self._goes_on(job):
            job.update(command_still_runs=True, error=(
                f"The command still runs ({lock_text(job['lock_file'])}), but the process that watches it does not "
                "answer, so it could not be stopped from here. Stop it on the computer itself"))
            job["start"] = {k: v for k, v in (job.get("start") or {}).items() if k != "meaning"}   # "a cancel stops it"
        return self._describe(job, 15)

    # ------------------------------------------------------------------ records
    def read_records(self, config_file: str, what: str = "overview", name: str | None = None, offset: int = 0,
                     limit: int = 50, full: bool = False) -> dict:
        """Read what ImProc wrote for the run of a configuration. `what` is one of: overview, summary,
        series_status, series_record, conversion_log, catalog_files, catalog_series, source_checks, earlier_images,
        failed_outputs, superseded, run_log, run_config, reports, report_table."""
        work = self._work_dir(config_file)
        running = next((j for j in self._jobs_on(work) if j["kind"] in PIPELINE_KINDS and self._at_work(j)), None)
        try:
            out = self._read(config_file, work, what, name, max(int(offset), 0), min(max(int(limit), 1), MAX_ROWS), full)
        except records.RecordError as err:
            if running:
                raise records.RecordError(f"{err}. The job {running['job_id']} is at work on these records now") from err
            raise
        if running:
            out["running_job"] = {"job_id": running["job_id"], "note": (
                "this job is at work on these records: what is returned here includes records and tables of earlier "
                "runs, and a list can change between two calls (read it again from offset=0 when the job has ended). "
                "improc_job_status counts the results of this job alone")}
        return out

    def _images_beside(self, output_root, entries: list) -> list:
        """The OME-TIFFs in the folders of output_root that the present catalogue does not name."""
        # the images lie in <output_root>/<folder>/tif
        inner = sorted({"tif", *(os.path.basename(os.path.dirname(e["ome_tiff"])) for e in entries if e.get("ome_tiff"))})
        known, found = {os.path.normcase(os.path.realpath(e["ome_tiff"])) for e in entries if e.get("ome_tiff")}, []
        try:
            folders = sorted(e.path for e in os.scandir(output_root) if e.is_dir() and e.name != "_superseded")
        except (OSError, TypeError):
            return []
        for at in (os.path.join(folder, name) for folder in folders for name in inner):
            try:
                if self.roots.contains(at):
                    found += [os.path.join(at, n) for n in sorted(os.listdir(at)) if n.endswith(".ome.tif")
                              and os.path.normcase(os.path.realpath(os.path.join(at, n))) not in known]
            except OSError:
                continue
        return found

    def _older_than_the_images(self, work: str, table: str) -> str:
        """What to say of a table of the steps report, analyse or qa: it can be older than the images."""
        made = records.modified(table)
        note = "written by an earlier step (for conversion_log: report): it describes the state when that step last ran"
        try:
            entries = records.series_status(work, self.roots)
        except (records.RecordError, OSError):
            return note
        new = sum(1 for e in entries if records.written_since(e, made))
        if new:
            note += (f". OUT OF DATE: {new} conversion record(s) are newer than this table, so what it says of their images, also their "
                     "pixel size, can be wrong now. series_status and series_record give the present state; the step report writes "
                     "conversion_log again")
        elif records.modified(os.path.join(work, "catalog_series.csv")) > made + 1:
            note += ". The catalogue is newer than this table: series can be missing in it, or stand in it and not in the catalogue"
        return note

    def _read(self, config_file: str, work: str, what: str, name: str | None, offset: int, limit: int,
              full: bool) -> dict:
        reports = os.path.join(work, "reports")
        if what == "overview":
            files = {n: os.path.isfile(os.path.join(work, n)) for n in
                     ("run.log", "run_config.used.yaml", "catalog_files.csv", "catalog_series.csv",
                      "access_denied.csv", "source_checks.csv", "earlier_images.csv")}
            files.update({"reports/" + n: os.path.isfile(os.path.join(reports, n))
                          for n in ("summary.json", "conversion_log.csv")})
            out = {"work_dir": work, "files_present": files}
            out.update(records.not_taken_in(work))
            if files["catalog_series.csv"]:
                entries = records.series_status(work, self.roots)
                out["series"] = records.count_status(entries)
                out.update(by_earlier_version(entries))
                bare = pngs_without_a_bar(work)
                if bare:
                    out["pngs_without_scale_bar"] = bare
                others = self._images_beside(self._config(config_file)[1].get("output_root"), entries)
                if others:
                    out["ome_tiffs_not_in_the_catalogue"] = {"meaning": BESIDE_TEXT, "files_total": len(others), "files": others[:20]}
                out.update(doubts_of_the_catalogue(work))
                check = records.source_check(work, entries)
                if check:
                    out["source_check"] = check
            return records.shorten(out)
        if what == "summary":
            path = os.path.join(reports, "summary.json")
            if not os.path.isfile(path):
                raise records.RecordError(f"{path} does not exist: {REPORT_STEP}")
            out = {"file": path, "summary": records.read_json(path),
                   "note": "written by the report step: it describes the state when that step last ran"}
            try:
                check = records.source_check(work, records.series_status(work, self.roots), summary=True)
            except records.RecordError:
                check = records.source_check(work, [], summary=True)
            if check:
                out["source_check"] = check
            return records.shorten(out)
        if what == "series_status":
            entries = records.series_status(work, self.roots)
            out = {**records.count_status(entries), **by_earlier_version(entries)}      # of all series, not only the listed
            check = records.source_check(work, entries, shown=5)            # each entry has its own as well
            if check:
                out["source_check"] = check
            if name:
                entries = [e for e in entries if e["status"] == name]
                out.update(listed_status=name, listed_total=len(entries))
            out.update(offset=offset, series=entries[offset:offset + limit])
            return records.fit(out, "series", len(entries))
        if what in ("failed_outputs", "superseded"):
            cfg = self._config(config_file)[1]
            folders = [os.path.abspath(cfg["output_root"])]
            if what == "superseded":
                folders.append(work)
            files = records.set_aside([f for f in folders if os.path.isdir(f)],
                                      "failed" if what == "failed_outputs" else "superseded", self.roots)
            note = ("outputs that did not pass and were set aside by ImProc (tif/_failed/; <base>.FAILED.ome.tif "
                    "up to ImProc 1.3.0). None of them is a converted series"
                    if what == "failed_outputs" else
                    "files that a later run replaced or moved aside and ImProc kept (folders _superseded). They are not "
                    "the current output. Of an analysis with an output folder of its own (analysis.output_root) they are "
                    "not listed here. Before any of them is deleted: a file named <time>_<number>__improc_manifest.json holds the "
                    "checksums of files that later runs did not make again. Without it improc_verify_output can no longer check "
                    "these: keep every one")
            return records.fit({"folders": folders, "files_total": len(files), "offset": offset, "note": note,
                                "files": [{"path": f, "bytes": size(f)}
                                          for f in files[offset:offset + limit]]}, "files", len(files))
        if what == "series_record":
            if not name:
                raise Refused("series_record needs name: the out_base of the series (column of series_status)")
            match = [e for e in records.series_status(work, self.roots)
                     if name in (e["out_base"], f"{e['out_folder']}/{e['out_base']}")]
            if not match:
                raise Refused(f"the catalogue has no series to convert with out_base {name!r}")
            if len(match) > 1:
                raise Refused(f"{len(match)} series have out_base {name!r}; ask again with one of these as name: "
                              + "; ".join(f"{e['out_folder']}/{e['out_base']}" for e in match))
            entry = match[0]
            if entry["status"] in (records.NO_RECORD, records.OUTSIDE, records.UNREADABLE):
                return {**entry, "record_content": None}
            rec = records.read_json(entry["record"])
            if full:
                return {**entry, **records.part_of_record(rec, offset, limit)}
            return {**entry, "record_content": records.short_record(rec)}
        if what in ("conversion_log", "catalog_files", "catalog_series", "source_checks", "earlier_images",
                    "report_table"):
            if what == "report_table":
                if not name or os.path.basename(name) != name or not name.lower().endswith(".csv"):
                    raise Refused("report_table needs name: a .csv file name from what=reports")
                path = os.path.join(reports, name)
            elif what == "conversion_log":
                path = os.path.join(reports, "conversion_log.csv")
                if not os.path.isfile(path):
                    raise records.RecordError(f"{path} does not exist: {REPORT_STEP}")
            else:
                path = os.path.join(work, what + ".csv")
                if what == "source_checks" and not os.path.isfile(path):
                    raise records.RecordError(f"{path} does not exist: the convert step of ImProc 1.3.1 or later "
                                              "writes it")
                if what == "earlier_images" and not os.path.isfile(path):
                    raise records.RecordError(f"{path} does not exist: ImProc 1.4.1 or later writes it at the end of a run with "
                                              "the step catalog, convert or report, and only when images of an earlier run have "
                                              "another folder or name now. While a run with convert is at work, and after one "
                                              "that was cancelled or stopped by an error, it is not there either: let a run "
                                              "with one of these steps come to its end, then ask again")
            table = records.read_table(path, offset, limit)
            if what == "earlier_images":
                table["note"] = EARLIER_IMAGES_NOTE
            elif what in ("conversion_log", "report_table"):
                table["note"] = self._older_than_the_images(work, path)
            return table
        if what == "run_log":
            path = os.path.join(work, "run.log")
            if not os.path.isfile(path):
                raise records.RecordError(f"{path} does not exist")
            if name:
                with open_to_read(path, encoding="utf8", errors="replace") as fh:
                    lines = [line.rstrip("\n") for line in fh if name in line]
                return records.fit({"file": path, "lines_with": name, "note": RUN_LOG_NOTE, "lines_total": len(lines), "offset": offset,
                                    "lines": lines[offset:offset + limit]}, "lines", len(lines))
            lines = read_tail(path, limit)
            kept = records.last_that_fit(lines)
            out = {"file": path, "bytes": os.path.getsize(path), "last_lines": kept}
            if len(kept) < len(lines):
                out["note_rows"] = f"the last {len(kept)} lines; more do not fit into one answer"
            return out
        if what == "run_config":
            path = os.path.join(work, "run_config.used.yaml")
            if not os.path.isfile(path):
                raise records.RecordError(f"{path} does not exist")
            with open_to_read(path, encoding="utf8") as fh:
                text = fh.read()
            out = {"file": path, "text": text[:records.MAX_ANSWER_CHARS]}
            if len(text) > records.MAX_ANSWER_CHARS:
                out["note_rows"] = f"the first {records.MAX_ANSWER_CHARS} of {len(text)} characters; more do not fit"
            return out
        if what == "reports":
            if not os.path.isdir(reports):
                raise records.RecordError(f"{reports} does not exist: the report step has not run")
            return {"folder": reports,
                    "files": [{"name": n, "bytes": os.path.getsize(os.path.join(reports, n))}
                              for n in sorted(os.listdir(reports)) if os.path.isfile(os.path.join(reports, n))]}
        raise Refused(f"what={what!r} is not known; it is one of overview, summary, series_status, series_record, "
                      "conversion_log, source_checks, earlier_images, failed_outputs, superseded, catalog_files, "
                      "catalog_series, run_log, run_config, reports, report_table")


__all__ = ["Api", "Refused", "OutsideRoots", "JobError"]
