# SPDX-License-Identifier: Apache-2.0
"""Reading the records that ImProc writes. Nothing here writes, and nothing here decides what was verified:
a series counts as verified only when its own <base>.conversion.json says status "ok"."""
from __future__ import annotations

import csv
import datetime as dt
import io
import json
import math
import ntpath
import os
import re
import time

import yaml

from ._runjob import in_rounds, open_to_read

VERIFIED = "ok"                      # the only status of conversion.json that means converted and verified
NO_RECORD = "NO_RECORD"              # no conversion.json: the series was not converted (or the record is gone)
UNREADABLE = "RECORD_UNREADABLE"
OUTSIDE = "RECORD_OUTSIDE_ROOTS"
OTHER_SOURCE = "RECORD_OF_ANOTHER_SOURCE"   # the record under this output name is of another file or series
OUTPUT_MISSING = "OUTPUT_MISSING"    # the record says ok and the OME-TIFF is not there (also a word of ImProc 1.4.0)
OUTPUT_CHANGED = "OUTPUT_CHANGED"    # the record says ok and the OME-TIFF has another size (also a word of ImProc 1.4.1)
OUTPUT_FAULTS = {OUTPUT_MISSING: "is not there", OUTPUT_CHANGED: "has another number of bytes than the one that was verified"}
NOT_A_FAILURE = (VERIFIED, NO_RECORD, OTHER_SOURCE)     # the last two: this series was not converted
WINDOWS_PATH = re.compile(r"[A-Za-z]:[\\/]|\\\\|//[^/\\]+/.*\\")          # as in lmproc/convert.py, recorded_sources

# Since ImProc 1.3.1: the check of a source file before it is opened (lmproc/complete.py), kept in each record
SOURCE_REFUSED = "REFUSED_INCOMPLETE_SOURCE"
SUSPECT_REFUSED = "REFUSED_SUSPECT_SOURCE"      # ImProc 1.4.0, with convert.on_suspect_source: refuse
NOT_CONVERTED = "FAILED_NOT_CONVERTED"
WRONG_PIXEL_SIZE = "WRONG_PIXEL_SIZE"               # ImProc 1.4.1, of an image that an earlier version converted
CUT_PHOTO = "REFUSED_CUT_PHOTO"                      # ImProc 1.4.1, of a photo of a slide in a .czi
INCOMPLETE = "incomplete"
LOOK_AT = ("ends in zeros", "not closed", INCOMPLETE)   # status ok, and planes can still be missing
FAILED_DIR, SUPERSEDED_DIR, FAILED_SUFFIX = "_failed", "_superseded", ".FAILED.ome.tif"
MEANINGS = {
    NO_RECORD: "no conversion record is there: no run has selected this series yet, a run was stopped before it, its output "
               "folder (with tif and meta) was moved, renamed or deleted since or is on a drive that is not connected, or "
               "its conversion ended with an error that is in run.log only (improc_read_records what=run_log, name = the "
               "out_base or ERROR). ImProc 1.3.1 writes no record for such an error; since 1.4.0 it does, unless the record "
               "cannot be written",
    OUTPUT_MISSING: "the record says ok, but the OME-TIFF is not there: it was moved, renamed or deleted since. The series "
                    "has no OME-TIFF now. Put the file back; or convert again, for the next run with the step convert that "
                    "selects this series makes it again if the source file is there",
    OUTPUT_CHANGED: "the record says ok, but the OME-TIFF has another number of bytes than the one that was verified: a copy of "
                    "it was stopped before its end, or another file has its place now. It must not be used. Put the verified "
                    "file back; or convert again, for the next run with the step convert that selects this series makes it again "
                    "if the source file is there",
    SOURCE_REFUSED: "the source file is incomplete, or it cannot be converted as it is: it was cut short, for example by a copy "
                    "that did not finish, or (since ImProc 1.4.1) a file or folder that belongs to it is missing or is not the "
                    "right one, or the file is whole and Bio-Formats would not give its images as they are; reason says which. "
                    "ImProc refused the whole file and converted none of its series: this is not a crash of the conversion and "
                    "running it again changes nothing. Copy the file again, with everything that belongs to it, from where the "
                    "microscope saved it, then convert again. When reason names another remedy that fits, for example other "
                    "names for .czi tiles that were exported one by one, or to export each image of a .vsi as a file of its own, "
                    "do that instead",
    SUSPECT_REFUSED: "the source file ends in zeros or was not closed, and the configuration says "
                     "convert.on_suspect_source: refuse. ImProc converted none of its series: this is not a crash. Compare "
                     "the file with the one that the microscope saved and copy it again if they differ. If the two are "
                     "the same, convert it once with convert.on_suspect_source: convert",
    NOT_CONVERTED: "the series has no verified OME-TIFF now: its conversion ended with an error (see error), or ImProc no "
                   "longer accepts its earlier output and the conversion that replaces it has not passed (see reason). An "
                   "earlier file that was set aside is where output_moved_to says; one that could not be moved "
                   "(output_not_moved is there, or reason says it) is still under its name and must not be used. The next "
                   "run that selects the series tries again; do first what error says",
    WRONG_PIXEL_SIZE: "an earlier version of ImProc gave this image another pixel size than its source file states (see "
                      "status_reason; where X is wrong, the scale bar is, too), and it must not be used. ImProc could not "
                      "convert it again, because a file from which it was made was not in its place or was refused, for example "
                      "as incomplete (an ERROR line of run.log then says why). Put that file back, or copy it again with "
                      "everything that belongs to it, then run the steps catalog,convert. If the source file is in its place and "
                      "only a file beside it was renamed or moved on purpose, run catalog,convert for this image with force=true "
                      "and match",
    CUT_PHOTO: "a photo of the slide or of its label that the microscope saved in the .czi file. ImProc made no image of it, "
               "because Bio-Formats does not give it as the file holds it, or because nothing shows that it does: reason says "
               "which. When the reason is that the size of the photo in the file cannot be read, the picture can be whole, and "
               "the file can be damaged. The scans of the file are converted as usual. This is not a crash, and running it again "
               "on the same file changes nothing: look at the photo in ZEN. Do not use a picture that an earlier version made of "
               "it before you have compared it with the photo in ZEN",
    UNREADABLE: "the conversion record of this series, if there is one, could not be read (see record_error): the series is "
                "not counted as verified, and nothing is known about it from here. Ask again when record_error says that "
                "the file was refused (permission denied, or in use): another program, for example a virus scanner, can have "
                "it for itself for a while. A damaged record stays so until a run selects the series again: ImProc then "
                "converts it again",
    OTHER_SOURCE: "the record under this output name is of another source file or series (see record_source and "
                  "record_series): this series has not been converted. The next run that selects it converts it; an "
                  "output of the other one is then moved to _superseded",
}
REPLACED_TEXT = ("the record says ok, but when the step report last ran, the source file was not the file that was converted: "
                 "it had been changed or replaced since. ImProc then counts this series as not converted (conversion_log: "
                 "RECORD_OF_ANOTHER_SOURCE). Run the steps catalog,convert, then the others")
NOT_MOVED_TEXT = ("An earlier output could not be moved (output_not_moved): it is still under its name (ome_tiff) and must "
                  "not be used")
KEPT_TEXT = ("files that this job refused and that have series with status ok all the same: ImProc left the output and the record "
             "of an earlier run, which can be of another state of the file (see the ERROR lines of run.log)")
LOOK_AT_TEXT = ("status ok, but not a plain success, which the exit code does not say: ImProc marked the source file of "
                "these series ({marks}). Planes, mostly the last ones, can be missing or wrong although every check of the "
                "conversion passed. Compare these files with the ones the microscope saved before the OME-TIFFs are used. "
                "When one was copied again, run catalog,convert with force=true and match (a regular expression for the path of the "
                "source file), then the other steps: without force ImProc keeps the image when the new copy has the size and "
                "the time of the damaged one. All this is said of the series counted in series_ok_total. A file under "
                "source_files of which no series is counted there was marked when source_checks.csv was written; its series "
                "have no verified OME-TIFF, or one that was made from the file in another state, or by an earlier version of "
                "ImProc that did not find this")
# ImProc 1.4.1 and later checks every file of a .czi recording that ZEN divided into several, and says what it found in one of them of the
# file that stands for the recording. How it names the other one, and what the texts about marked and refused files add then
OTHER_PART = ", another file of the same recording"
OTHER_PART_TEXT = (". A .czi recording was divided into several files here, and the damaged file can be another one than the file "
                   "given as source or path: source_check_note, warning or reason names it. Compare every file of the recording; "
                   "it is whole only when all of them are. What is missing can be anywhere in the image. ImProc before 1.4.1 "
                   "looked at one file of a recording only: an image that it made can be black in part although its record says "
                   "complete, so do not use it before the files are compared")
WARNED_TEXT = ("status ok, but not a plain success, which the exit code does not say: ImProc wrote a warning into the record of "
               "these series (record_warning), for example that a part of the image is not in the source file, or that the "
               "second decoder could not read it. Pass the warning on before the OME-TIFFs are used")
UNREADABLE_TEXT = ("vendor files that ImProc's catalogue could not open or refuses to open (catalog_files.csv, file_class "
                   "unreadable). The catalogue step ends with exit code 1 for them, and their series are not in the "
                   "catalogue: they are not converted, and outputs of an earlier run, which are kept, are no longer counted. "
                   "Read the reason of each file. (1) It says what to do, for example about the names or the tiles of .czi "
                   "files: do that; an OME-TIFF that an earlier version of ImProc made from this file can be wrong. (2) It "
                   "begins with 'the source file is incomplete' or 'the source file may be incomplete': copy the file again, "
                   "with everything that belongs to it; with 'the source file cannot be converted as it is', do what it "
                   "says. (3) It holds only an error of Bio-Formats: a file that is cut short can be the cause, for example "
                   "an .oib, or with ImProc 1.3.1 a .vsi whose .ets pixel file is incomplete. Run improc_check_sources on it "
                   "to see; a file which that calls 'not checked' is one it knows nothing about, not a complete one")
# lmproc/catalog.py does not count the next two in its exit code: it could read these files
NO_SERIES = "no image series in the container"     # how the reason of such a file begins (file_class unreadable)
NO_SERIES_TEXT = ("vendor files that ImProc opened and that hold no image series, for example an empty LAS X project. "
                  "There is nothing to convert in them; the exit code does not count them")
SAME_NAME = ("converted_copy = a file with the same name elsewhere in the sources that the catalogue marks for conversion (which "
             "can still fail): a copy of this one, or another image that happens to have its name (ImProc compares nothing "
             "else here)")
NO_PIXELS_TEXT = ("vendor files whose pixel files are missing or empty (catalog_files.csv, file_class header_only), for "
                  "example a .vsi without the .ets files of its folder _<name>_, or an .oif without its folder "
                  "<name>.oif.files. Nothing of them is converted, and "
                  "ImProc's exit code does NOT count them. " + SAME_NAME)
THUMBNAIL = "; only cellSens thumbnail readable"          # how the reason ends then (header_only)
WITHOUT_PIXELS = ("no .ets pixel folder", "no .oif.files companion folder")      # how it begins when pixel files are missing
THUMBNAIL_TEXT = ("vendor files in which ImProc found nothing but 8-bit colour images of at most 1024 x 1024 pixels in one "
                  "plane, which it takes for thumbnails (catalog_files.csv, file_class header_only). Since version 1.4.1 "
                  "ImProc does this only with a .vsi, and with a .czi that gives nothing but the photos of its slide and "
                  "label; before, with every file. The file can be complete and the image real; for a .vsi it can also mean "
                  "that its .ets files hold no image that can be read, and with a version before 1.4.1 also that the .vsi "
                  "itself was cut short. It is NOT converted, and the exit code does not count it. "
                  + SAME_NAME)
PHOTOS = ("no image is made of it", "there is none in the output")      # in the reason of a .czi whose scans are converted
PHOTOS_TEXT = ("photos of the slide or of its label in .czi files of which ImProc makes no image since version 1.4.1: Bio-Formats does not give "
               "them, or gives them not as the file holds them, or nothing shows that it gives the whole photo (reason says "
               "which; catalog_files.csv). The scans of the files are catalogued as usual, and the step catalog does not count "
               "the photos in its exit code. A photo that is a series marked to convert gets the status REFUSED_CUT_PHOTO, and "
               "every run with the step convert that selects it ends with exit code 1. Look at the photo in ZEN")
NO_DATE = "hold:NODATE"            # action of a series without an acquisition date (undated.action: hold, the default)
NO_DATE_TEXT = ("series that ImProc holds back because it read no acquisition date from the file (catalog_series.csv, action "
                "hold:NODATE). They are NOT converted, and neither the counts of series nor the exit code count them. The file can "
                "hold a date all the same: ImProc before 1.5 reads none from a Nikon .nd2, for example. "
                "A file that is cut short can give no date either, and nothing says so here: run improc_check_sources on it first. "
                "To convert them set undated.action: convert in the configuration and run again: they then go to a "
                "folder whose name begins with NODATE")
TOO_LONG = "hold:PATH_TOO_LONG"    # action of a series, ImProc 1.4.0; ImProc 1.3.1 stops the catalogue step instead
TOO_LONG_TEXT = ("series that ImProc holds back because a path of their outputs would have more than 250 characters "
                 "(path_too_long.csv in work_dir, action hold:PATH_TOO_LONG). They are NOT converted and in no count of "
                 "series; a run that selects them ends with exit code 1. run.log says by how much to shorten output_root or "
                 "the names (improc_read_records what=run_log, name=NOT CONVERTED), and what a shorter one means for "
                 "images that are converted already")
SKIPPED_TEXT = ("how many series the catalogue leaves out by a rule (catalog_series.csv, column action); they are not "
                "converted and are in no count of series. skip:thumbnail = a small 8-bit colour image beside other images: since "
                "ImProc 1.4.1 one in a .vsi (it can be a real one) or a photo of the slide or label in a .czi; before, one in "
                "any file (it can be a real one, and version 1.4.1 and later ones convert it unless it is one of these two), skip:lasx_derived "
                "= a product of an analysis in LAS X, skip:duplicate-series = a series with the same pixels in another file "
                "stands for it (which can itself be held back or fail, or state another pixel size: see other_pixel_sizes), skip:class-not-in-include_classes = left out by "
                "include_classes in the configuration")
# in the column duplicate_check of catalog_series.csv, since ImProc 1.4.2; and in the answers for 1.4.1
OTHER_SIZE = "same pixels, but another pixel size than "
OTHER_SIZE_TEXT = ("two source files hold the same pixels and state different pixel sizes. ImProc converts one of the two, with its own "
                   "size, and leaves the other one out as a copy (catalog_series.csv, action skip:duplicate-series). Nothing in the records "
                   "tells which size is right: the pixel size and the scale bar of the converted image can be wrong. Compare both with the "
                   "microscope or its software. When the size of the converted file is the wrong one, name that file, with its whole path, in "
                   "exclude_files of the configuration (a person edits it: no tool does) and "
                   "run the steps catalog,convert, then the others. The image that was made from it stays in its folder and is in no "
                   "count after that: do not use it")
# ImProc 1.5 converts both. How it says so of a whole file that it opened to compare, in catalog_files.csv
OTHER_SIZE_FILE = ", but another pixel size: both kept"
BOTH_SIZES_TEXT = ("two source files hold the same pixels and state different pixel sizes. ImProc converts both, each with its own size and "
                   "scale bar (entries with both_converted true), and only one can be right: nothing in the records tells which. Compare both "
                   "with the microscope or its software. Then name the file with the wrong size, with its whole path, in exclude_files of the "
                   "configuration (a person edits it: no tool does) and run the steps catalog,convert, then the others. The images that were "
                   "made from it stay in their folder and are in no count after that: do not use them. exclude_files leaves out every image "
                   "of a file: when the file holds other images, too, leave it in, and do not use the image with the wrong size. Until "
                   "then, count the recording once: it is in every count of series twice")
# ImProc takes two files of the kinds with pixel files of their own (.vsi, .oif) for copies when these are equal, and before 1.5 it does
# not open the second one
SAME_PIXEL_FILES, SIZES_COMPARED_SINCE = "same-pixels-different-header", (1, 5)
SIZE_NOT_KNOWN = "whether it states the same pixel size"          # "is not known", or "and channels is not known"
NOT_COMPARED_TEXT = ("the pixel files of these source files are equal to those of another file that is converted for them, and the files that "
                     "state the pixel size are not: ImProc left these out as copies and did not compare the pixel sizes. When they "
                     "are not the same, nothing in the records tells which one is right, and the scale bar of the converted image can be "
                     "wrong. Compare the pixel size of both in the software of the microscope")
# how ImProc 1.5 says that the channels of the two files have other names, dyes or colours
OTHER_CHANNELS = "same pixels, but other channels than "
OTHER_CHANNELS_TEXT = ("the pixels of these series are those of another file that is converted for them, and the two files give the channels other "
                       "names, dyes or colours, as after a correction in the program of the microscope. The converted image has those of the converted "
                       "file. When these are the wrong ones, name that file, with its whole path, in exclude_files of the configuration (a person "
                       "edits it: no tool does) and run the steps catalog,convert, then the others")
# the same of the column reason of catalog_files.csv
OIR_PART = re.compile(r"(.*)_(\d{5})", re.S)          # the files in which <name>.oir goes on: <name>_00001 and so on
OTHER_FILES = "another .oir begins with the same file and goes on in other files"
OTHER_FILES_TEXT = ("long .oir recordings go on in further files (<name>_00001 and so on). These begin with the same file as another one "
                    "in the sources, and their further files are not the same: one of them can lack a file or have one that was cut short, and ImProc 1.4.1 can convert that one and leave the whole one out as a "
                    "duplicate; 1.4.2 converts both, the incomplete one too. "
                    "Its image then has black rows, black planes or fewer planes, and its record says ok all the same. Compare the files with "
                    "those that the microscope saved, copy the incomplete one again or name it, with its whole path, in exclude_files of the configuration "
                    "(a person edits it: no tool does), then run the steps "
                    "catalog,convert, then the others. An image that was made from an excluded file stays in its folder and is in no "
                    "count after that: do not use it")
BY_RULE = ("other", "derived_tif", "duplicate")       # the classes of catalog_files.csv that ImProc never converts
FILES_OUT_TEXT = ("how many files the catalogue lists and never converts, by class and by the ending of the name "
                  "(catalog_files.csv, column file_class); the exit code does not count them. other = no file type that ImProc "
                  "takes: it takes .vsi, .lif, .oif, .oib, .oir, .czi, .nd2, .lsm and .ims, so an image in another "
                  "microscope format is here, beside texts and pictures, and since version 1.4.1 every .oif file when the "
                  "configuration says olympus_oif.enabled: false. derived_tif = every .tif and .tiff, taken for an "
                  "export and not opened. duplicate = another file in the sources stands for this one, because ImProc found the same "
                  "content or the same pixels in both (it can itself be held back or fail). It does so also when the two state different pixel sizes, "
                  "and ImProc 1.4.1 when a long .oir goes on in other files than the other: other_pixel_sizes and recordings_in_doubt name such "
                  "pairs when the catalogue shows them")
DENIED_TEXT = ("folders and links in the sources that ImProc did not search; error says why. It could not read the folder, or "
               "it is not there, for example on a network drive that is not connected (access_denied.csv), or, since 1.5, a "
               "source folder that holds no file. Or it is a link to another folder, which ImProc does not follow, or a link that leads to nothing (both here since version 1.4.1). "
               "Or it lies inside output_root, which ImProc never searches (excluded_paths.csv). Nothing below these folders was "
               "catalogued or converted from there. The catalogue step ends with exit code 1 for them; for one inside "
               "output_root only since version 1.4.1")
OWN_OUTPUT = "output_root of this run"      # how the reason of such a folder begins in excluded_paths.csv
OWN_OUTPUT_TEXT = "it lies inside output_root ({}): choose an output_root that does not hold a source folder"
INCOMPLETE_TEXT = ("source files that the table source_checks.csv or a conversion record names as incomplete: cut short, or "
                   "(since ImProc 1.4.1) a file or folder that belongs to it is missing or is not the right one, or the file "
                   "is whole and Bio-Formats would not give its images as they are; reason says which. ImProc refuses such a "
                   "file as a whole, unless the configuration says convert.on_incomplete_source: convert (which does not "
                   "help when a file of a divided .czi recording has lost its list of blocks, the subblock directory); this "
                   "is not a crash of the conversion. Copy the files again, with everything that belongs to them, from where "
                   "the microscope saved them, unless that has been done since, then convert again. When reason names "
                   "another remedy that fits, for example other names for .czi tiles that were exported one by one, or to "
                   "export each image of a .vsi as a file of its own, do that instead. series_with_a_verified_output, where "
                   "given, = series of these files that have one all the same: it was made from the file in another state, "
                   "or by an earlier version of ImProc that did not find this, or its record does not say whether the file "
                   "was complete. source_checks_csv, where given = what the table says of a file that a record names as "
                   "incomplete: one of the two is older")

# keys of conversion.json with one entry per plane; left out of the short form of a record
PER_PLANE_KEYS = ("plane_sha256", "plane_zct")

csv.field_size_limit(2 ** 31 - 1)


class RecordError(Exception):
    """A record is absent or cannot be read."""


def load_config(path: str) -> dict:
    try:
        with open_to_read(path, encoding="utf8") as fh:
            cfg = yaml.safe_load(fh)
    except (OSError, ValueError, yaml.YAMLError) as err:       # ValueError: no text, or a date that does not exist
        raise RecordError(f"configuration {path} cannot be read: {err}") from err
    if not isinstance(cfg, dict):
        raise RecordError(f"configuration {path} is not a YAML mapping")
    return cfg


def config_paths(cfg: dict, config_file: str) -> list:
    """(what, path) for every folder or file that the configuration tells ImProc to read or write.
    config_dir is resolved as ImProc resolves it: against the folder of the configuration file."""
    out = []
    sources = cfg.get("sources")
    for i, src in enumerate(sources if isinstance(sources, list) else [sources]):
        out.append((f"sources[{i}]", src))
    for key in ("output_root", "work_dir"):
        out.append((key, cfg.get(key)))
    config_dir = cfg.get("config_dir")
    if isinstance(config_dir, str) and not os.path.isabs(config_dir):
        config_dir = os.path.join(os.path.dirname(config_file), config_dir)
    out.append(("config_dir", config_dir))
    analysis = cfg.get("analysis")
    if isinstance(analysis, dict) and analysis.get("output_root"):
        out.append(("analysis.output_root", analysis["output_root"]))
    if cfg.get("analysis_config") and not (isinstance(analysis, dict) and "output_root" in analysis):
        # the file named by analysis_config can hold an analysis.output_root, a folder ImProc then writes to; a line
        # in the configuration itself, also "output_root: null", always wins over it (lmproc/analysis.py, settings)
        raise RecordError(f"{config_file} names an analysis_config and has no output_root line under analysis: the "
                          "folder for the outputs of the analysis could then come from that file, which this server "
                          "does not check. Add 'output_root: null' (the session folders) or a folder inside the "
                          "root folders under analysis")
    duplicates = cfg.get("duplicates")
    if isinstance(duplicates, dict) and duplicates.get("hash_seed_manifest"):
        out.append(("duplicates.hash_seed_manifest", duplicates["hash_seed_manifest"]))
    return out


# A client passes on an answer of limited length only: Claude Code puts one of more than 25,000 tokens into a file,
# which a model without file tools cannot open. A row of catalog_series.csv has about 3,400 characters (67 columns).
MAX_ANSWER_CHARS = 40_000


def length(value) -> int:
    """Characters of a value as a client is sent it."""
    return len(json.dumps(value, ensure_ascii=False))


def fit(out: dict, key: str, total: int) -> dict:
    """`out` with as many of the rows in out[key] as fit into one answer beside the rest of it, and where to go on."""
    rows, kept = out[key], 0
    used = length({k: v for k, v in out.items() if k != key})
    for row in rows:
        used += length(row)
        if kept and used > MAX_ANSWER_CHARS:
            break
        kept += 1
    out[key] = rows[:kept]
    out["rows_returned"] = kept
    nxt = out["offset"] + kept
    if kept and nxt < total:
        out["next_offset"] = nxt
        out["note_rows"] = (f"rows {out['offset']} to {nxt - 1} of {total} (counted from 0): ask again with "
                            f"offset={nxt} for the next ones")
    return out


def last_that_fit(lines: list) -> list:
    """The last lines of a log that fit into one answer; one line at least."""
    used, kept = 0, 0
    for line in reversed(lines):
        used += length(line)
        if kept and used > MAX_ANSWER_CHARS:
            break
        kept += 1
    return lines[len(lines) - kept:]


RUN_CUT = ("lists were cut so that the answer is not too long; the totals are complete. improc_read_records has the rest: "
           "series_status, source_checks, catalog_files, catalog_series, run_log")
CHECK_CUT = ("only the last lines of the console that fit into one answer are given; all of them are in the file "
             "console_file, which this server does not read out")


def shorten(out: dict, shown: int = 5) -> dict:
    """The answer about a job within MAX_ANSWER_CHARS. Lists that say again what stands elsewhere are cut to `shown`
    entries first, the names of files that were not converted last. The totals beside the lists stay as they are."""
    def part(*keys):
        box = out
        for key in keys:
            box = box.get(key) or {}
        return box
    look, cut = part("source_check", "to_look_at"), part("source_check", "incomplete")
    for box, key in ((out, "run_log_tail"), (part("series"), "failed_records"), (look, "series_ok"),
                     (out, "console_tail"), (look, "source_files"), (cut, "source_files"),
                     (part("source_files_without_image_series"), "source_files"),
                     (part("source_files_without_pixel_data"), "source_files"),
                     (part("source_files_taken_for_thumbnails"), "source_files"),
                     (part("photos_of_slides_left_out"), "source_files"),
                     (part("source_check", "refused_suspect"), "source_files"),
                     (part("source_check", "converted_with_a_warning"), "series_ok"), (part("warnings"), "lines"),
                     (part("series_without_a_date"), "series"), (part("series_with_too_long_paths"), "series"),
                     (part("folders_not_read"), "folders"), (part("unreadable_source_files"), "source_files")):
        if length(out) <= MAX_ANSWER_CHARS:
            break
        if len(box.get(key) or ()) > shown:
            check = "console_tail" in out and "series" not in out and "work_dir" not in out        # not a run, not records
            out["note_shortened"] = CHECK_CUT if check else RUN_CUT
            if key.endswith("_tail"):                       # the last lines, as many as fit
                while len(box[key]) > shown and length(out) > MAX_ANSWER_CHARS:
                    box[key] = box[key][max(1, len(box[key]) // 20):]
            else:
                box[key] = box[key][:shown]
    return out


def settled_text(path: str, wait: float = 1.5) -> str:
    """The text of a table that ImProc may be writing at this moment (it writes the tables in place): read again
    while the file changes, is empty or ends within a line, for `wait` seconds at most."""
    end, first = time.monotonic() + wait, None
    while True:
        before = os.stat(path)
        first = first or (before.st_mtime_ns, before.st_size)
        with open_to_read(path, "rb") as fh:
            data = fh.read()
        after = os.stat(path)
        settled = ((before.st_mtime_ns, before.st_size) == (after.st_mtime_ns, after.st_size)
                   and len(data) == after.st_size and data.endswith(b"\n") and abs(time.time() - after.st_mtime) > 0.3)
        late = time.monotonic() > end
        if not settled and late and (after.st_mtime_ns, after.st_size) != first:
            raise RecordError(f"{path} is being written at this moment: ask again in a few seconds")
        if settled or late:
            return data.decode("utf8", errors="replace")
        time.sleep(0.1)


def table_rows(path: str) -> list:
    """All rows of a table of ImProc; [] when it is not there."""
    try:
        return list(csv.DictReader(io.StringIO(settled_text(path), newline="")))
    except FileNotFoundError:
        return []
    except (OSError, csv.Error) as err:
        raise RecordError(f"{path} cannot be read: {err}") from err


def read_table(path: str, offset: int = 0, limit: int = 50) -> dict:
    """Rows of a CSV table as text, exactly as written (no number is parsed)."""
    if not os.path.isfile(path):
        raise RecordError(f"{path} does not exist")
    rows, total = [], 0
    reader = csv.DictReader(io.StringIO(settled_text(path), newline=""))
    for row in reader:
        if total >= offset and len(rows) < limit:
            rows.append(row)
        total += 1
    columns = reader.fieldnames or []
    return fit({"file": path, "columns": columns, "rows_total": total, "offset": offset, "rows": rows}, "rows",
               total)


def read_json(path: str, wait: float | None = None):
    """The content of a JSON file; `wait` as in _runjob.patiently."""
    if not os.path.isfile(path):
        raise RecordError(f"{path} does not exist") from FileNotFoundError(path)
    try:
        with open_to_read(path, "rb", wait=wait) as fh:        # closed again before it is parsed: ImProc replaces its
            data = fh.read()                                   # records, which Windows can refuse while one is open
        return json.loads(data.decode("utf8"))
    except (OSError, ValueError) as err:
        raise RecordError(f"{path} cannot be read: {err}") from err


def record_path(row: dict) -> str | None:
    """Where ImProc writes the conversion record of a catalogue row: <session>/meta/<out_base>.conversion.json,
    the OME-TIFF being <session>/<folder>/<file>."""
    out_tif, base = row.get("out_tif"), row.get("out_base")
    if not out_tif or not base:
        return None
    return os.path.join(os.path.dirname(os.path.dirname(out_tif)), "meta", base + ".conversion.json")


def of_this_series(rec: dict, row: dict) -> bool:
    """Whether a conversion record is of the source file and series of this catalogue row. The rule is that of
    ImProc when it resumes (lmproc/convert.py, _same_source): the path below the source folder (`rel`) must be the
    same, so the records of an archive that was moved to another drive still count. / and \\ are the same, as in ImProc
    1.4.0, for an archive that was made on Windows can be read on Linux (ImProc 1.3.1 converts it again there)."""
    def norm(path):
        return os.path.normcase(os.path.normpath(str(path).replace("\\", "/"))).replace("\\", "/")
    try:
        if int(float(rec["source_series"])) != int(float(row["series"])):
            return False
    except (KeyError, TypeError, ValueError):
        pass                                     # not recorded: nothing says that it is another series
    if not rec.get("source"):
        return True
    have, rel = norm(rec["source"]), row.get("rel") or ""
    if rel.strip():
        return have == norm(rel) or have.endswith("/" + norm(rel))
    return have == norm(row.get("path"))


def another_file(recorded, now, roots) -> bool:
    """Whether the source file that a record names is still there beside the one of the catalogue and is not the same file or a copy of it: two
    configurations with one output_root can give their images the same name. Compared are the size and samples of the bytes, so True
    is certain; False also stands for "not known"."""
    if not recorded or not now or recorded == now or not all(os.path.isabs(p) and roots.contains(p) for p in (recorded, now)):
        return False
    try:
        a, b = os.stat(recorded), os.stat(now)
        if os.path.samestat(a, b):
            return False
        key = (recorded, a.st_size, a.st_mtime_ns, now, b.st_size, b.st_mtime_ns)
        if key not in _COMPARED:
            _COMPARED[key] = a.st_size != b.st_size
            if not _COMPARED[key]:
                part, step = 65536, max(65536, a.st_size // 64)
                with open(recorded, "rb") as one, open(now, "rb") as two:
                    for at in (*range(0, a.st_size, step), max(0, a.st_size - part)):
                        one.seek(at)
                        two.seek(at)
                        if one.read(part) != two.read(part):
                            _COMPARED[key] = True
                            break
        return _COMPARED[key]
    except OSError:
        return False


_COMPARED = {}


def replaced_other_sources(entries: list, begin: float, end: float, roots) -> list:
    """The images that were moved to _superseded between two times to make room for those of `entries`, and that were made of another source
    file of the same name which is still there: as a rule the image of another configuration with the same output_root. The name of a file in
    _superseded begins with the UTC time at which it was moved there (<time>[_number]__<name>)."""
    names, found = {}, []
    for e in entries:
        folder = os.path.join(os.path.dirname(e.get("record") or ""), SUPERSEDED_DIR)
        if folder not in names:
            names[folder] = {}
            try:
                for name in os.listdir(folder) if e.get("record") and roots.contains(folder) else ():
                    moved = re.match(r"(\d{8}T\d{6})Z(?:_[^_]+)?__(.+)$", name)
                    if moved and int(begin) <= dt.datetime.strptime(moved[1] + "+0000", "%Y%m%dT%H%M%S%z").timestamp() <= end + 1:
                        names[folder].setdefault(moved[2], []).append(name)
            except (OSError, ValueError):
                pass                                    # nothing is known then, and nothing is said
        for name in sorted(names[folder].get(os.path.basename(e.get("record") or ""), ())):
            try:
                with open(os.path.join(folder, name), encoding="utf8") as fh:
                    source = json.load(fh).get("source")
            except (OSError, ValueError, AttributeError):
                continue
            if isinstance(source, str) and another_file(source, e.get("source"), roots):
                found.append({"out_base": e.get("out_base"), "source": e.get("source"), "replaced_image_of": source})
                break
    return found


# What series_status needs of each conversion record, kept while the file stays as it is: a status call during a run
# of thousands of series then opens only the records that are new. {path: ((time, size), entry, source and series)}
_READ = {}
_READ_MAX = 200_000


def warnings_of(rec: dict) -> list:
    """What ImProc notes in a record with status ok as a warning, beside the marks of LOOK_AT: about the source file (a .vsi
    of which some image folders hold no pixels) and about the second decoder, which began to read the image and could not,
    or found blocks of the image that the file does not hold. ImProc writes a WARNING into the log for each of them."""
    check, checks = rec.get("source_check"), rec.get("verification")
    second = checks.get("second_decoder") if isinstance(checks, dict) else None
    out = []
    if isinstance(check, dict) and check.get("warning") and check.get("outcome") not in LOOK_AT:
        out.append(str(check["warning"]))
    if isinstance(second, dict):
        if second.get("exception"):
            out.append(f"not compared by the second decoder: {second.get('reason')}")
        if second.get("warning"):
            out.append(str(second["warning"]))
    return out


def second_decode_of(rec: dict) -> dict:
    """Whether a second reader, beside Bio-Formats, gave the pixels of an image with status ok: "identical", or "not compared" with
    the reason, in the words of ImProc; "not recorded" for a record that does not say it (as ImProc counts it in run.log)."""
    second = rec["verification"].get("second_decoder") if isinstance(rec.get("verification"), dict) else None
    status = second.get("status") if isinstance(second, dict) else None
    if status not in ("identical", "not compared"):
        return {"second_decode": "not recorded"}
    why = {"second_decode_reason": str(second["reason"])[:300]} if status == "not compared" and second.get("reason") else {}
    return {"second_decode": status, **why}


def _record(path: str) -> tuple:
    """(entry, what the record says about its source) of one conversion record. Tried once: series_status asks again."""
    st = os.stat(path)
    key, known = (st.st_mtime_ns, st.st_size), _READ.get(path)
    if known and known[0] == key:
        return known[1], known[2]
    rec = read_json(path, wait=0)
    if not isinstance(rec, dict):
        return {"status": UNREADABLE, "record_error": "it does not hold what ImProc writes"}, {}
    entry = {"status": str(rec.get("status"))}
    for name in ("reason", "status_reason", "error", "converted_utc", "failed_utc", "output_moved_to", "output_set_aside",
                 "output_not_moved"):
        if rec.get(name):
            entry[name] = str(rec[name])[:2000]
    if rec.get("output"):
        entry["ome_tiff"] = rec["output"]
    check = rec.get("source_check")
    if isinstance(check, dict) and check.get("outcome"):
        entry["source_check"] = str(check["outcome"])
        note = note_of(check)
        if note and entry["source_check"] in LOOK_AT:
            entry["source_check_note"] = note[:2000]
    versions = rec.get("versions")
    if isinstance(versions, dict) and versions.get("lmproc"):
        entry["improc_version"] = str(versions["lmproc"])[:50]             # which wrote the record
    if entry["status"] == VERIFIED:
        entry.update(second_decode_of(rec))
        doubts = warnings_of(rec)
        if doubts:
            entry["record_warning"] = "; ".join(doubts)[:2000]
    origin = {k: rec.get(k) for k in ("source", "source_series", "source_used_files_sha256", "output_bytes")}
    if abs(time.time() - st.st_mtime) > 5:       # a file this new can change again without another time or size
        if len(_READ) >= _READ_MAX:
            _READ.clear()
        _READ[path] = (key, entry, origin)
    return entry, origin


def output_fault(path, recorded, roots) -> str:
    """OUTPUT_MISSING when an OME-TIFF is not there, OUTPUT_CHANGED when it has another number of bytes than its record says
    (`recorded`; the rule of ImProc 1.4.1, lmproc/report.py, conversion_status), else "". Nothing is read of the file, so ""
    does not say that it is unchanged. A place that cannot be looked at (outside the roots, no answer of a share) is not said
    to be empty."""
    if not path or not os.path.isabs(path) or not roots.contains(path):
        return ""
    try:
        now = os.stat(path).st_size
    except (FileNotFoundError, NotADirectoryError):
        return OUTPUT_MISSING
    except OSError:
        return ""
    return OUTPUT_CHANGED if isinstance(recorded, int) and recorded != now else ""


def source_is_back(origin: dict, row: dict, hashes: dict, roots) -> bool:
    """Whether the source files of this row of the catalogue are again the ones that were converted, by the rule of ImProc
    (lmproc/convert.py, recorded_sources and source_state), but without reading a file: `hashes` is source_hashes.csv, to which
    ImProc adds the SHA-256 of each state of a file that it reads. What it does not hold is not known: False then."""
    files = origin.get("source_used_files_sha256")
    if not isinstance(files, dict) or not files:
        return False
    try:
        # the catalogue can name another folder, and the paths of a record are those of the system that wrote it
        rules = ntpath if WINDOWS_PATH.match(origin["source"]) else os.path
        home, now = rules.dirname(origin["source"]), os.path.dirname(row["path"])
        for was, sha in files.items():
            path = os.path.normpath(os.path.join(now, *rules.relpath(was, home).split(rules.sep)))
            if not roots.contains(path):
                return False
            st = os.stat(path)
            if (hashes.get((path, st.st_size, st.st_mtime)) or hashes.get((was, st.st_size, st.st_mtime))) != sha:
                return False
    except (KeyError, OSError, TypeError, ValueError):
        return False
    return True


def series_status(work_dir: str, roots) -> list:
    """One entry per series that the catalogue marks to convert, with the status its conversion record holds."""
    table = os.path.join(work_dir, "catalog_series.csv")
    if not os.path.isfile(table):
        raise RecordError(f"{table} does not exist: the catalogue step has not written it")
    # a record of ImProc 1.3.0 or earlier has no source_check: the last check of the file then counts, as in ImProc's
    # own report (lmproc/report.py)
    checks = {r.get("path"): r for r in table_rows(os.path.join(work_dir, "source_checks.csv"))}
    rows = [row for row in table_rows(table) if row.get("action") == "convert"]
    # the step report of ImProc 1.4.1 finds the images whose source file was replaced since; their records still say ok
    log = os.path.join(work_dir, "reports", "conversion_log.csv")
    replaced = {(r.get("out_folder"), r.get("image")) for r in table_rows(log) if r.get("status") == OTHER_SOURCE}
    told = modified(log)
    try:
        hashes = {(r["path"], int(r["bytes"]), float(r["mtime"])): r["sha256"]
                  for r in (table_rows(os.path.join(work_dir, "source_hashes.csv")) if replaced else ())}
    except (RecordError, KeyError, TypeError, ValueError):        # a run is adding to it: what the report said then stays
        hashes = {}
    paths = [path for path in map(record_path, rows) if path and os.path.isabs(path) and roots.contains(path)]
    read = in_rounds(_record, paths, (RecordError, OSError))
    out, lost = [], []
    for row in rows:
        entry = {"out_base": row.get("out_base"), "source": row.get("path"), "series": row.get("series"),
                 "out_folder": row.get("out_folder"), "ome_tiff": row.get("out_tif")}
        path = record_path(row)
        entry["record"] = path
        if path not in read:
            entry["status"] = OUTSIDE if path else NO_RECORD
        elif isinstance(read[path], Exception):
            err = read[path]
            entry["status"] = NO_RECORD            # not there, or moved aside between two looks at it
            if not any(isinstance(e, (FileNotFoundError, NotADirectoryError)) for e in (err, err.__cause__)):
                entry.update(status=UNREADABLE, record_error=str(err)[:500])
        else:
            found, origin = read[path]
            if of_this_series(origin, row) and not another_file(origin.get("source"), row.get("path"), roots):
                entry.update(found)
                fault = output_fault(row.get("out_tif"), origin.get("output_bytes"), roots) if entry["status"] == VERIFIED else ""
                # asked before the fault, as in ImProc, which cannot ask when the source file is not there now. The time is the
                # earlier of the two: ImProc 1.4.1 adds to the record of an earlier version what it found for the pixel size,
                # which makes the file new and not the conversion
                if (entry["status"] == VERIFIED and (row.get("out_folder"), row.get("out_base")) in replaced
                        and min(modified(path), looked_at(entry)) < told and not source_is_back(origin, row, hashes, roots)
                        and not (fault and not os.path.exists(row.get("path") or ""))):
                    entry.update(status=OTHER_SOURCE, meaning=REPLACED_TEXT, record_source=origin["source"], source_replaced=True)
                elif fault:
                    entry.update(status=fault, ome_tiff=row.get("out_tif"))
                    lost.append(entry)
            else:                                # what went wrong with another file is nothing to say of this one
                entry.update({k: found[k] for k in ("converted_utc", "failed_utc") if k in found}, status=OTHER_SOURCE,
                             record_source=origin["source"], record_series=origin["source_series"])
        out.append(entry)
    if lost:
        # a run replaces a file and its record one after the other: this is said only of what is so at a second look
        time.sleep(0.5)
        for entry in lost:
            try:
                found, origin = _record(entry["record"])
            except FileNotFoundError:            # the record was moved aside too: a run is at work on this series
                found, origin = {"status": NO_RECORD}, {}
            except (RecordError, OSError):
                continue
            fault = output_fault(entry["ome_tiff"], origin.get("output_bytes"), roots) if found["status"] == VERIFIED else ""
            entry.update({**found, "ome_tiff": entry["ome_tiff"], "status": fault} if fault else found)
    for entry, row in zip(out, rows):
        entry["verified"] = entry["status"] == VERIFIED
        if entry["verified"]:
            entry["ome_tiff"] = row.get("out_tif")       # the record names the place before the outputs were moved
            last = checks.get(entry["source"]) or {}
            if "source_check" not in entry and last.get("outcome") in LOOK_AT:
                entry.update(source_check=last["outcome"], source_check_note=note_of(last),
                             source_check_from="source_checks.csv: the last check of the file, the record holds none")
        if entry["status"] in MEANINGS and not entry.get("source_replaced"):
            entry["meaning"] = with_other_part(MEANINGS[entry["status"]], entry.get("reason"))
        if entry.get("output_not_moved") and not entry["verified"] and entry["status"] != NOT_CONVERTED:   # which says it
            entry["meaning"] = (entry["meaning"] + ". " if "meaning" in entry else "") + NOT_MOVED_TEXT
        if entry["verified"] and entry.get("source_check") in LOOK_AT:
            entry["look_at"] = True                      # verified against the source as it was read; see LOOK_AT
        if not entry["verified"]:
            for name in ("record_warning", "second_decode", "second_decode_reason"):       # of an image that is not used
                entry.pop(name, None)
    return out


def _sizes_that_differ(copy: dict, other: dict) -> str:
    """"X 0.2 um here, 0.1 um there; ..." for two rows of catalog_series.csv; "" when they state the same sizes."""
    out = []
    for axis in "xyz":
        here, there = (row.get(f"physical_size_{axis}_um") or "" for row in (copy, other))
        try:
            same = math.isclose(float(here), float(there), rel_tol=1e-6)            # the same number, stored with fewer digits
        except ValueError:                                                         # one states none
            same = here == there
        if not same:
            out.append(f"{axis.upper()} {here + ' um' if here else 'none'} here, {there + ' um' if there else 'none'} there")
    return "; ".join(out)


def other_pixel_sizes(work_dir: str, shown: int = 20) -> dict:
    """The series whose pixels are those of another file that states another pixel size; {} when there is none. ImProc up to 1.4.2 converts
    one of the two and leaves the other one out as a copy, 1.5 converts both (both_converted in the entry). It says it in duplicate_check
    since 1.4.2; for 1.4.1 the sizes in the table are compared here."""
    rows, found, places = table_rows(os.path.join(work_dir, "catalog_series.csv")), [], None
    for row in rows:
        said = row.get("duplicate_check") or ""
        if OTHER_SIZE not in said:
            said = ""
            if row.get("action") == "skip:duplicate-series" and row.get("duplicate_of"):
                if places is None:             # as duplicate_of names a series: by its number, or by its name in a .lif
                    places = {f"{r.get('path')}::{key}": r for r in rows for key in (r.get("name"), f"s{r.get('series')}")}
                other = places.get(row["duplicate_of"])
                sizes = _sizes_that_differ(row, other) if other else ""
                said = f"{OTHER_SIZE}{other['path']} series {other.get('series')}: {sizes}" if sizes else ""
        if said:
            found.append({"source": row.get("path"), "series": row.get("series"), "duplicate_check": said[:1500],
                          "both_converted": not (row.get("action") or "").startswith("skip:")})
    for row in table_rows(os.path.join(work_dir, "catalog_files.csv")):          # a whole file that ImProc 1.5 opened to compare
        said = row.get("reason") or ""
        if OTHER_SIZE in said or OTHER_SIZE_FILE in said:
            found.append({"source": row.get("path"), "series": None, "duplicate_check": said[:1500], "both_converted": OTHER_SIZE_FILE in said})
    texts = [text for text, both in ((BOTH_SIZES_TEXT, True), (OTHER_SIZE_TEXT, False)) if any(e["both_converted"] is both for e in found)]
    return {"meaning": ". ALSO: ".join(texts), "series_total": len(found), "series": found[:shown]} if found else {}


def other_channels(work_dir: str, shown: int = 20) -> dict:
    """The series and whole files that the present catalogue leaves out as copies although their channels have other names, dyes or colours; {} when
    there is none. ImProc says it since 1.5."""
    found = [{"source": row.get("path"), "series": row.get("series") or None, "duplicate_check": row[column][:1500]}
             for table, column in (("catalog_series.csv", "duplicate_check"), ("catalog_files.csv", "reason"))
             for row in table_rows(os.path.join(work_dir, table)) if OTHER_CHANNELS in (row.get(column) or "")]
    return {"meaning": OTHER_CHANNELS_TEXT, "series_total": len(found), "series": found[:shown]} if found else {}


def sizes_not_compared(work_dir: str, shown: int = 20) -> dict:
    """The source files that the present catalogue leaves out as copies because their pixel files are equal, of which ImProc did not compare
    the pixel size; {} when there is none."""
    rows = [r for r in table_rows(os.path.join(work_dir, "catalog_files.csv")) if r.get("duplicate_relation") == SAME_PIXEL_FILES]
    if not rows:
        return {}
    said = next((r["catalog_version"] for r in table_rows(os.path.join(work_dir, "catalog_series.csv")) if r.get("catalog_version")), "")
    number = re.match(r"(\d+)\.(\d+)", said)
    if number and tuple(map(int, number.groups())) >= SIZES_COMPARED_SINCE:
        rows = [r for r in rows if SIZE_NOT_KNOWN in (r.get("reason") or "")]
    return {"meaning": NOT_COMPARED_TEXT, "source_files_total": len(rows),
            "source_files": [{"path": r.get("path"), "converted_for_it": r.get("canonical_copy")} for r in rows[:shown]]} if rows else {}


def recordings_in_doubt(work_dir: str, shown: int = 20) -> dict:
    """The .oir files of the present catalogue that begin with the same file as another one and go on in other files; {} when there is none.
    ImProc says it in the column reason since 1.4.2. 1.4.1 compares the first file only and calls one a duplicate of the other: here the
    further files that the catalogue lists are compared by their number and size."""
    rows = table_rows(os.path.join(work_dir, "catalog_files.csv"))
    found = {r["path"]: r["reason"][:1500] for r in rows if OTHER_FILES in (r.get("reason") or "")}
    first, further = {}, {}
    for r in rows:
        path = r.get("path") or ""
        part = OIR_PART.fullmatch(path)
        if part:
            further.setdefault(part[1], {})[part[2]] = r.get("bytes")
        elif path.lower().endswith(".oir") and r.get("content_sha256"):
            first.setdefault(r["content_sha256"], []).append(r)
    for same in first.values():
        parts = [further.get(r["path"][:-4], {}) for r in same]
        if any(r.get("file_class") == "duplicate" for r in same) and any(p != parts[0] for p in parts):
            for r, p in zip(same, parts):
                found.setdefault(r["path"], f"{OTHER_FILES}: {len(p)} further file(s) here; {r.get('file_class')} in the catalogue")
    return {"meaning": OTHER_FILES_TEXT, "source_files_total": len(found),
            "source_files": [{"path": p, "reason": why} for p, why in list(found.items())[:shown]]} if found else {}


def not_taken_in(work_dir: str, tables=("catalog_files.csv", "catalog_series.csv", "access_denied.csv"),
                 shown: int = 20, too_long: bool = False) -> dict:
    """What the catalogue step did not take in, from those of its tables that are named in `tables`: vendor files
    that it could not open, files without an image series, files without their pixel files or taken for thumbnails, photos
    of slides, series that are held back or left out, files of the classes that ImProc never converts, and source folders
    that it did not search (with access_denied.csv also those that excluded_paths.csv names for this). Only what there is;
    {} when there is nothing. too_long: name the series whose output paths are too long also when catalog_series.csv is not
    among `tables`, for every run that selects one fails for it."""
    unread, empty, no_pixels, small, photos, held, long, skipped, by_rule = [], [], [], [], [], [], [], {}, {}
    for row in table_rows(os.path.join(work_dir, "catalog_files.csv")) if "catalog_files.csv" in tables else ():
        reason = row.get("reason") or ""
        entry = {"path": row.get("path"), "reason": reason[:1500]}       # what to do can stand at its end
        if row.get("file_class") == "unreadable":
            (empty if reason.startswith(NO_SERIES) else unread).append(entry)
        elif row.get("file_class") == "header_only":
            thumbnail = reason.endswith(THUMBNAIL) and not reason.startswith(WITHOUT_PIXELS)
            (small if thumbnail else no_pixels).append({**entry, "converted_copy": row.get("converted_copy") or None})
        elif row.get("file_class") in BY_RULE:
            ends = by_rule.setdefault(row["file_class"], {})
            end = os.path.splitext(row.get("path") or "")[1].lower() or "(none)"
            end = end if end in ends or len(ends) < 20 else "(others)"
            ends[end] = ends.get(end, 0) + 1
        elif any(text in reason for text in PHOTOS):
            photos.append(entry)
    listed = "catalog_series.csv" in tables
    for row in table_rows(os.path.join(work_dir, "catalog_series.csv")) if listed or too_long else ():
        action = row.get("action") or ""
        if action == TOO_LONG:
            long.append({"path": row.get("path"), "series": row.get("series"),
                         "name": f"{row.get('out_folder')}/{row.get('out_base')}"})
        elif not listed:
            continue
        elif action == NO_DATE:
            held.append({"path": row.get("path"), "series": row.get("series"), "name": row.get("name")})
        elif action != "convert":
            skipped[action] = skipped.get(action, 0) + 1
    denied = [{"path": row.get("path"), "error": (row.get("error") or "")[:500]} for row in
              (table_rows(os.path.join(work_dir, "access_denied.csv")) if "access_denied.csv" in tables else ())]
    for row in table_rows(os.path.join(work_dir, "excluded_paths.csv")) if "access_denied.csv" in tables else ():
        output = (row.get("rule") or "").partition(":")[2]          # output_root itself, inside a source, is left out rightly
        if (row.get("reason") or "").startswith(OWN_OUTPUT) and row.get("path") != output:
            denied.append({"path": row.get("path"), "error": OWN_OUTPUT_TEXT.format(output)})
    out = {}
    for key, text, rows in (("unreadable_source_files", UNREADABLE_TEXT, unread),
                            ("source_files_without_image_series", NO_SERIES_TEXT, empty),
                            ("source_files_without_pixel_data", NO_PIXELS_TEXT, no_pixels),
                            ("source_files_taken_for_thumbnails", THUMBNAIL_TEXT, small),
                            ("photos_of_slides_left_out", PHOTOS_TEXT, photos)):
        if rows:
            out[key] = {"meaning": text, "source_files_total": len(rows), "source_files": rows[:shown]}
            if "converted_copy" in rows[0]:
                out[key]["without_a_converted_copy"] = sum(1 for r in rows if not r["converted_copy"])
    if held:
        out["series_without_a_date"] = {"meaning": NO_DATE_TEXT, "series_total": len(held), "series": held[:shown]}
    if long:
        out["series_with_too_long_paths"] = {"meaning": TOO_LONG_TEXT, "series_total": len(long), "series": long[:shown]}
    if skipped:
        out["series_left_out"] = {"meaning": SKIPPED_TEXT, "by_action": skipped}
    if by_rule:
        out["files_left_out"] = {"meaning": FILES_OUT_TEXT, "by_class": by_rule}
    if denied:
        out["folders_not_read"] = {"meaning": DENIED_TEXT, "folders_total": len(denied), "folders": denied[:shown]}
    return out


def started(text) -> float:
    """started_utc of a job as seconds since 1970; 0 when it cannot be read (every record then counts)."""
    try:
        return dt.datetime.fromisoformat(str(text)).timestamp()
    except ValueError:
        return 0.0


def start_of(job: dict) -> tuple:
    """(start of a job in whole seconds, the same with its fraction): what written_since needs."""
    since, at = started(job.get("started_utc")), job.get("started_at")
    return since, at if isinstance(at, (int, float)) else int(since) + 1


def written_since(entry: dict, since: float, at: float | None = None) -> bool:
    """Whether the conversion record of `entry` (of series_status) was written after the second of the time
    `since` (seconds since 1970): by the time in the record (converted_utc, when the conversion of the series began,
    or failed_utc of one that did not pass), else by the time of the record file.

    The times in the records are whole seconds. When that second is the one in which the job started, the time of the
    file decides, which has a fraction: an earlier run on the same work_dir had ended when the job started, at the time `at`
    (ImProc 1.4.1 marks an image with WRONG_PIXEL_SIZE less than a second later). Without `at`, for a job of an earlier
    version of this server, or on a drive that keeps whole seconds only, such a record is taken as older: a job may then
    leave out a record of its own, but does not count an earlier one."""
    if entry["status"] in (NO_RECORD, OUTSIDE):
        return False
    since = int(since)
    at = since + 1 if at is None else at
    for key in ("converted_utc", "failed_utc"):
        try:
            when = dt.datetime.fromisoformat(entry[key].replace("Z", "+00:00"))
        except (KeyError, ValueError, AttributeError):
            continue
        if when.tzinfo is None:
            when = when.replace(tzinfo=dt.timezone.utc)
        if int(when.timestamp()) > since:
            return True
        if int(when.timestamp()) == since:
            break
        # ImProc changes two kinds of records later and leaves their time: it adds the error to FAILED_NOT_CONVERTED when the
        # new conversion has failed, and writes WRONG_PIXEL_SIZE into the record of an image that it could not convert again.
        # Only the time of the file shows that
        if not (entry["status"] == WRONG_PIXEL_SIZE or entry["status"] == NOT_CONVERTED and entry.get("error")):
            return False
    try:
        return os.path.getmtime(entry["record"]) >= at
    except (KeyError, OSError, TypeError):
        return False


def count_status(entries: list) -> dict:
    by_status = {}
    for e in entries:
        by_status[e["status"]] = by_status.get(e["status"], 0) + 1
    out = {"to_convert": len(entries), "verified_ok": by_status.get(VERIFIED, 0),
           "not_verified": len(entries) - by_status.get(VERIFIED, 0), "by_status": by_status}
    decoded = {}                  # of the verified ones: whether a second reader gave the same pixels
    for e in entries:
        if e["status"] == VERIFIED and "second_decode" in e:
            decoded[e["second_decode"]] = decoded.get(e["second_decode"], 0) + 1
    if decoded:
        out["second_decode_of_verified_ok"] = decoded
    look = sum(1 for e in entries if e.get("look_at"))
    if look:
        out["verified_ok_to_look_at"] = look
    if by_status.get(SOURCE_REFUSED):
        out["refused_source_incomplete"] = by_status[SOURCE_REFUSED]
    if by_status.get(SUSPECT_REFUSED):
        out["refused_source_suspect"] = by_status[SUSPECT_REFUSED]
    return out


def looked_at(entry: dict) -> float:
    """When ImProc looked at the source file of a series, in seconds since 1970: by the time in its conversion record,
    which stays when the files are copied elsewhere, else by the time of the record file; 0 = not known."""
    for key in ("converted_utc", "failed_utc"):
        try:
            when = dt.datetime.fromisoformat(entry[key].replace("Z", "+00:00"))
            return (when if when.tzinfo else when.replace(tzinfo=dt.timezone.utc)).timestamp()
        except (KeyError, ValueError, AttributeError, OverflowError):
            continue
    return modified(entry.get("record"))


def modified(path) -> float:
    try:
        return os.path.getmtime(path)
    except (OSError, TypeError):
        return 0.0


def source_check(work_dir: str, entries: list, shown: int = 20, summary: bool = False, table: bool = True,
                 catalogued: list | None = None) -> dict:
    """What ImProc's check of the source files says that a reader must be told: files that are incomplete, and
    files that ImProc marked although their series have status ok. Read from the conversion records (`entries`
    of series_status), from <work_dir>/source_checks.csv and, with summary=True, from reports/summary.json;
    {} when there is nothing.
    The last look at a file counts, whether it is in the table or in a record: ImProc writes the table at the end of
    the convert step, so a run that was stopped leaves that of the run before; and a run with `limit` leaves records
    of an earlier refusal although it found the file complete.
    table=False: source_checks.csv is of an earlier run and is left out. catalogued: the series of the whole catalogue, when
    `entries` is a part of them; ImProc keeps the rows of files that are no longer in the sources, and those are not
    reported."""
    known = {e["source"] for e in (entries if catalogued is None else catalogued)}
    rows = {r.get("path"): r for r in (table_rows(os.path.join(work_dir, "source_checks.csv")) if table else ())
            if r.get("path") in known}
    files = [r for r in rows.values() if r.get("outcome") in LOOK_AT]
    out = {}
    refused = [e for e in entries if e["status"] == SOURCE_REFUSED]
    written = modified(os.path.join(work_dir, "source_checks.csv"))
    last = {r["path"]: (written, r) for r in files if r["outcome"] == INCOMPLETE}
    doubt = {e["source"] for e in refused} | set(last)
    for e in entries:
        outcome = INCOMPLETE if e["status"] == SOURCE_REFUSED else e.get("source_check")
        if (e["source"] in doubt and outcome and "source_check_from" not in e
                and e["status"] not in (NOT_CONVERTED, OTHER_SOURCE)):
            when = looked_at(e)
            before = last.get(e["source"], (-1.0, {}))[0]
            if when > before or when == before and outcome == INCOMPLETE:           # the times are whole seconds
                last[e["source"]] = when, {"path": e["source"], "outcome": outcome, "reason": e.get("reason", "")}
                told = rows.get(e["source"], {}).get("outcome")
                if told and told != outcome:
                    last[e["source"]][1]["source_checks_csv"] = told
    cut = [r for _, r in last.values() if r["outcome"] == INCOMPLETE]
    refused = [e for e in refused if last[e["source"]][1]["outcome"] == INCOMPLETE]
    if refused or cut:
        out["incomplete"] = {"meaning": with_other_part(INCOMPLETE_TEXT, *(r.get("reason") for r in cut)),
                             "series_refused": len(refused),
                             "source_files_total": len(cut), "source_files": cut[:shown]}
        # refused as well, but ImProc writes no record over that of an output it had verified before
        names = {r["path"] for r in cut}
        kept = sum(1 for e in (entries if catalogued is None else catalogued) if e["verified"] and e["source"] in names
                   and (e.get("source_check") != INCOMPLETE or "source_check_from" in e))
        if kept:
            out["incomplete"]["series_with_a_verified_output"] = kept
    marked = [e for e in entries if e.get("look_at")]
    # a file that a later run found complete was copied again since: the refusals that are left are of its earlier state
    held_back, newest = [e for e in entries if e["status"] == SUSPECT_REFUSED], {}
    for e in entries:
        if e.get("source_check") and "source_check_from" not in e and e["status"] not in (NOT_CONVERTED, OTHER_SOURCE):
            newest[e["source"]] = max(newest.get(e["source"], (0.0, "")), (looked_at(e), e["source_check"]))
    suspect = [e for e in held_back if newest.get(e["source"], (0.0, LOOK_AT[0]))[1] in LOOK_AT]
    if suspect:
        names = sorted({e["source"] for e in suspect})
        other = {e["source"]: e["reason"] for e in suspect if OTHER_PART in str(e.get("reason"))}
        out["refused_suspect"] = {"meaning": with_other_part(MEANINGS[SUSPECT_REFUSED], *other.values()),
                                  "series_refused": len(suspect),
                                  "source_files_total": len(names), "source_files": names[:shown]}
        if other:
            out["refused_suspect"]["reasons"] = [other[path] for path in names[:shown] if path in other]
    # files to compare because of their images: not those of which every series was refused
    none_made = {e["source"] for e in held_back} - {e["source"] for e in marked}
    seen = [r for r in files if r.get("outcome") != INCOMPLETE and r["path"] not in none_made]
    counts = {}
    try:        # the counts of the report step are of the time it ran: used only where summary.json is read
        counted = read_json(os.path.join(work_dir, "reports", "summary.json")) if summary else None
        counted = counted.get("source_check_of_series_converted_ok") if isinstance(counted, dict) else None
        if isinstance(counted, dict):
            counts = {k: counted[k] for k in ("ends_in_zeros", "not_closed", "incomplete") if counted.get(k)}
    except RecordError:
        pass
    warned = [e for e in entries if e.get("record_warning")]
    if warned:
        keys = ("out_base", "source", "series", "ome_tiff", "record_warning")
        out["converted_with_a_warning"] = {"meaning": WARNED_TEXT, "series_ok_total": len(warned),
                                           "series_ok": [{k: e[k] for k in keys if k in e} for e in warned[:shown]]}
    if marked or seen or counts:
        by = {}
        for e in marked:
            by[e["source_check"]] = by.get(e["source_check"], 0) + 1
        marks = sorted(set(by) | {r["outcome"] for r in seen}
                       | {k.replace("_", " ") for k in counts}) or ["see source_checks.csv"]
        keys = ("out_base", "source", "series", "ome_tiff", "source_check", "source_check_note")
        said = [e.get("source_check_note") for e in marked] + [r.get("warning") for r in seen]
        out["to_look_at"] = {"meaning": with_other_part(LOOK_AT_TEXT.format(marks=", ".join(marks)), *said),
                             "series_ok_total": len(marked), "series_ok_by_source_check": by,
                             "series_ok": [{k: e[k] for k in keys if k in e} for e in marked[:shown]],
                             "source_files_total": len(seen), "source_files": seen[:shown]}
        if counts:
            out["to_look_at"]["summary_json_series_converted_ok"] = counts
    return out


def set_aside(folders: list, kind: str, roots) -> list:
    """The files ImProc set aside below `folders`: kind "failed" = outputs that did not pass (tif/_failed/, and
    <base>.FAILED.ome.tif of ImProc up to 1.3.0), kind "superseded" = files a later run replaced or moved aside (_superseded/).
    Sorted paths; a folder outside the roots (reached through a link) is not entered."""
    found = set()
    for top in folders:
        for folder, sub, names in os.walk(top):
            sub[:] = sorted(d for d in sub if roots.contains(os.path.join(folder, d)))
            parts = os.path.relpath(folder, top).split(os.sep)
            if kind == "superseded":
                if SUPERSEDED_DIR in parts:
                    found.update(os.path.join(folder, n) for n in names)
            elif SUPERSEDED_DIR not in parts:
                found.update(os.path.join(folder, n) for n in names
                             if parts[-1] == FAILED_DIR or n.endswith(FAILED_SUFFIX))
    return sorted(found)


def note_of(check: dict) -> str:
    """What ImProc says of a source file that it marked. Of an incomplete one it can say two things: the reason names what is
    missing, and the warning another fault, of another file of a divided recording, for example."""
    why = check.get("reason") if check.get("outcome") == INCOMPLETE else None
    warning = check.get("warning")
    return ". ".join(str(t) for t in (why, warning if warning != why else None) if t) or str(check.get("reason") or "")


def with_other_part(text: str, *told) -> str:
    """The text about marked or refused files; with what is to be said of a divided recording when ImProc's words name one."""
    return text + OTHER_PART_TEXT if any(OTHER_PART in str(t) for t in told) else text


def in_no_manifest(target: str, roots) -> list:
    """The OME-TIFFs below a folder that no manifest there lists, not even one that a later run moved to _superseded.
    `improc verify` does not look at them and does not name them. ImProc writes a manifest at the end of a run, of the
    files that this run made: when a run is stopped before, the next one keeps its verified outputs and lists only its
    own. Failed and replaced files are not meant."""
    listed, found = set(), {}
    for folder, sub, names in os.walk(target):
        sub[:] = sorted(d for d in sub if roots.contains(os.path.join(folder, d)))
        # the paths in a manifest are relative to its folder; of a replaced one, in _superseded or in a folder there that has the
        # time as its name, to the folder that holds _superseded (improc.provenance.manifest_base). An output folder that
        # somebody put into _superseded has manifests of its own
        above = os.path.dirname(folder)
        base = folder
        if os.path.basename(folder) == SUPERSEDED_DIR:
            base = above
        elif os.path.basename(above) == SUPERSEDED_DIR and re.match(r"\d{8}T\d{6}Z", os.path.basename(folder)):
            base = os.path.dirname(above)
        aside = {SUPERSEDED_DIR, FAILED_DIR, "_staging"} & set(os.path.relpath(folder, target).split(os.sep))
        for name in names:
            path = os.path.join(folder, name)
            if name.endswith("improc_manifest.json"):
                for f in read_json(path).get("files") or ():
                    rel = f["path"] if isinstance(f, dict) else f
                    listed.add(os.path.normcase(os.path.normpath(os.path.join(base, rel))))
            elif name.endswith(".ome.tif") and not name.endswith(FAILED_SUFFIX) and not aside:
                found[os.path.normcase(os.path.normpath(path))] = path
    return sorted(path for key, path in found.items() if key not in listed)


def fewer_files(record: dict, shown: int = 20) -> dict:
    """The record with the first of its source files only, when it is too long: an .oif has two files per plane."""
    files = record.get("source_used_files_sha256")
    if not isinstance(files, dict) or len(files) <= shown or length(record) <= MAX_ANSWER_CHARS:
        return record
    return {**record, "source_used_files_sha256": dict(list(files.items())[:shown]),
            "note_source_used_files": f"the first {shown} of {len(files)} source files; the record file has all"}


def part_of_record(record: dict, offset: int, limit: int) -> dict:
    """The full conversion record, or, when it is too long for one answer, the record with the per-plane lists from
    `offset` on. The two lists have one entry per plane in the same order."""
    if length(record) <= MAX_ANSWER_CHARS:
        return {"record_content": record}
    record = fewer_files(record)
    lists = {k: v for k, v in record.items() if k in PER_PLANE_KEYS and isinstance(v, list)}
    planes = max((len(v) for v in lists.values()), default=0)
    left = MAX_ANSWER_CHARS - length({k: v for k, v in record.items() if k not in lists})
    kept = 0
    for i in range(offset, min(offset + limit, planes)):
        left -= sum(length(v[i]) + 2 for v in lists.values() if i < len(v))
        if kept and left < 0:
            break
        kept += 1
    out = {"record_content": {k: v[offset:offset + kept] if k in lists else v for k, v in record.items()},
           "planes_total": planes, "offset": offset, "planes_returned": kept}
    if kept and offset + kept < planes:
        out["next_offset"] = offset + kept
        out["note_rows"] = (f"{', '.join(lists)}: planes {offset} to {offset + kept - 1} of {planes} (counted from 0); "
                            f"ask again with offset={offset + kept} for the next ones")
    return out


def short_record(record: dict) -> dict:
    """A conversion record without its per-plane lists (their lengths are given instead)."""
    out = {}
    for key, value in record.items():
        if key in PER_PLANE_KEYS and isinstance(value, (list, dict)):
            out[key] = f"{len(value)} entries left out; ask for the full record to read them"
        else:
            out[key] = value
    return fewer_files(out)
