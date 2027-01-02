"""Stand-in for `python -m lmproc`. A source file is <name>.fake, a JSON list of series; each series is
{"name": ..., "behave": ...} where behave is absent (converted and verified), a failure status that the record
then holds, "DUPLICATE" (the catalogue skips it), "NODATE" (it has no acquisition date: held back by the catalogue
unless undated.action is "convert"), "NO_RECORD" (its conversion ends with an error that stands in run.log only), "ORPHAN" (an OME-TIFF is written and no record) or "CRASH"
(the process ends at this series with a code ImProc does not document) or "FAIL_ON_FORCE" (converted; with
--force the earlier output is moved to _superseded and the new conversion does not pass) or "CHANGED" (an earlier
output is not accepted as done: before the first series of the file is converted, the outputs of all of them are
moved aside and records with FAILED_NOT_CONVERTED are written, which the new conversions then replace). The
configuration keys fake_sleep and fake_catalog_sleep are the seconds that one series and the catalogue step take, and
fake_gate is a folder: the catalogue waits for a file "catalog" in it before it writes its tables, and the conversion for
a file "series_<n>" before each series, so that a test does not depend on the speed of the computer.

As in ImProc 1.3.1: a file <name>.fake.check holds the outcome of the check of the source file ("incomplete", "ends in
zeros", "not closed"; absent = "complete"); an incomplete file is refused as a whole unless
convert.on_incomplete_source is "convert"; failed outputs go to <out_folder>/_failed/ and are listed in the manifest like
all others, replaced files go to _superseded/;
the convert step writes source_checks.csv at its end and keeps the rows of files it did not look at; a record holds
the time at which the conversion of its series began. The catalogue step writes access_denied.csv first and
catalog_series.csv last, and leaves the tables of an earlier run in place until then. A file that is no JSON cannot be
opened (exit code 1), one with an empty list holds no image series, and one with a file <name>.fake.nopixels beside it
has no pixel files, one with <name>.fake.thumbnail is taken for a thumbnail (all three: exit code 0).

As in ImProc 1.4.0 (tests/test_improc_140.py), behave can also be "LONG" (a path of its outputs is too long: held back by the
catalogue, and a run that selects it fails), "ERROR_RECORD" (the conversion ends with an error, and there is a record that
says so) and "WARNED" (converted, with a warning of the second decoder in the record and in the log); a file that ends in
zeros or was not closed is refused when convert.on_suspect_source is "refuse"; and the configuration key fake_warnings holds
the lines that the convert step gives as "WARNING convert: ...". The outcome "not checked" of a source file comes with a warning
that its record does not hold when the file was converted before. The step render makes nothing and names the series that
have no verified output, in the words of both versions. A run without the catalogue step stops before it does anything when the
catalogue names folders outside output_root. With FAKE_IMPROC_VERSION=1.3.1 it does not, and render has the words of 1.3.1; the
version is 1.4.2 when nothing is set, and the first line of a run names it.

As in ImProc 1.4.1 and later: a series with "WRONG_SIZE" gets a wrong pixel size from every version before 1.4.1, with the status ok.
1.4.1 finds it when it has made the catalogue itself (column catalog_version). A run without the step convert then names it, and
the record still says ok. With that step it is converted again when the source file is there; when that is gone, it counts as
failed and the record gets the status WRONG_PIXEL_SIZE. Images that a new catalogue does not hold, because their source file is
gone, are named too. Over the catalogue of an earlier version, render, analyse and report stop before they do anything. A source
file that is not as it was when it was converted is named before render, analyse and report, and counts as failed there; convert
converts its series again. source_hashes.csv has a row for each state of a file that convert has seen. Every run names the series without an acquisition date. A source folder inside output_root is not
searched: excluded_paths.csv names its subfolders, and only 1.4.1 says so and counts it as failed. The configuration key
fake_catalog_warnings holds lines that the catalogue gives as "  WARNING: ...", with two blanks before it. The word "whole" in the
file <name>.fake.check stands for a whole .vsi that is refused, with other words than an incomplete file. A second line in that file
is the name of another file of the same recording (a .czi that was divided), in which that was found.

With FAKE_IMPROC_FAULT in the environment the process ends in the step analyse, which makes nothing otherwise: "analyse", it
crashes, after a line of ImProc 1.4.0 about an earlier run; "java" and "java memory", Java ends it, and "jpeg xr", it does so in
the library jxrjava; "taskkill", it ends with exit code 1 and without a word; "worker", the words of Java are those of a worker
process, and an exception of ImProc ends the run; "error", an exception that ImProc does not name. With "end" it crashes after its last file."""
import argparse
import csv
import datetime as dt
import hashlib
import json
import os
import re
import sys
import time

import yaml

from improc import __version__ as VERSION, end_by_a_fault, end_by_java

from . import bf

COLUMNS = ["action", "path", "rel", "series", "name", "out_base", "out_folder", "out_tif"]
CHECK_COLUMNS = ["path", "series", "outcome", "reason", "missing_bytes", "zero_bytes_at_end", "warning"]
WHOLE = ("the .vsi has no .ets file and holds 2 pictures behind its preview. The file itself is whole, and another copy of it does "
         "not help")
REASONS = {"incomplete": "the file ends 4096 bytes before the end of its last block",
           "ends in zeros": "the last 4096 bytes of the file are zero",
           "not closed": "the file was not closed by the program that wrote it",
           "not checked": "1 of the 3 stack folders of the .vsi hold no .ets file (stack1): images can be missing"}
SUSPECT = ("ends in zeros", "not closed")
EARLIER_VERSIONS = ("1.3.0", "1.3.1", "1.4", "1.4.0")               # versions that write wrong pixel sizes
EARLIER = VERSION in EARLIER_VERSIONS


def source_check(path):
    """The check of a source file, as lmproc.complete gives it."""
    outcome, other = "complete", ""
    if os.path.isfile(path + ".check"):
        with open(path + ".check", encoding="utf8") as fh:
            outcome, _, other = fh.read().strip().partition("\n")
    reason = WHOLE if outcome == "whole" else REASONS.get(outcome, "")
    outcome = "incomplete" if outcome == "whole" else outcome
    if other:                                             # since ImProc 1.4.1: what was found in another file of a divided .czi
        reason = f"{other}, another file of the same recording" + (", is incomplete: " if outcome == "incomplete" else ": ") + reason
    return {"outcome": outcome, "reason": reason, "missing_bytes": 4096 if outcome == "incomplete" else 0,
            "zero_bytes_at_end": 4096 if outcome == "ends in zeros" and not other else 0,
            "warning": reason if outcome != "incomplete" else ""}


def why_not(check):
    """The words before the reason of a file that is refused, as lmproc.complete.why_not."""
    return f"the source file {'cannot be converted as it is' if check['reason'] == WHOLE else 'is incomplete'}: {check['reason']}"


def now():
    """The time as the records of ImProc hold it: UTC, whole seconds."""
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")


def utc():
    return dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def set_aside(path):
    """Move a file to _superseded/<UTC time>__<name> beside its place."""
    folder = os.path.join(os.path.dirname(path), "_superseded")
    os.makedirs(folder, exist_ok=True)
    to = os.path.join(folder, f"{utc()}__{os.path.basename(path)}")
    move(path, to)
    return to


def move(path, to):
    """os.replace, tried for a while: on Windows it fails as long as the server has one of the files open."""
    for _ in range(500):
        try:
            return os.replace(path, to)
        except PermissionError:
            time.sleep(0.02)
    os.replace(path, to)


def write_json(path, content):
    """Under another name first, as ImProc does: a reader never sees a part of a record."""
    with open(path + ".tmp", "w", encoding="utf8") as fh:
        json.dump(content, fh)
    move(path + ".tmp", path)


def gate(cfg, name):
    """Wait for the file <fake_gate>/<name>, which the test makes when it has seen what it wanted to see."""
    folder, end = cfg.get("fake_gate"), time.monotonic() + 120
    while folder and not os.path.exists(os.path.join(folder, name)) and time.monotonic() < end:
        time.sleep(0.05)


def pixels(path, series):
    return f"pixels of series {series} of {os.path.basename(path)}".encode()


def log(work, text):
    with open(os.path.join(work, "run.log"), "a", encoding="utf8") as fh:
        fh.write(f"{dt.datetime.now().isoformat(timespec='seconds')} {text}\n")
    print(text, flush=True)


def need_java():
    try:
        bf.find_bioformats_jar()
        bf.find_jvm()
    except FileNotFoundError as err:
        print(f"lmproc: {err}", file=sys.stderr)
        sys.exit(2)


def changed_since(row):
    """Whether the source file is not as it was when this series was converted (ImProc 1.4.1 compares its SHA-256)."""
    if EARLIER or not os.path.isfile(record_of(row)) or not os.path.isfile(row["path"]):
        return False
    try:
        with open(record_of(row), encoding="utf8") as fh:
            record = json.load(fh)
    except ValueError:
        return False
    now = sha256(row["path"])
    return record["status"] == "ok" and (record.get("source_used_files_sha256") or {}).get(row["path"], now) != now


def sha256(path):
    with open(path, "rb") as fh:
        return hashlib.sha256(fh.read()).hexdigest()


def output_fault(row):
    """What the tables of ImProc call a verified series whose OME-TIFF is not there (since 1.4.0), or has another number of bytes than
    its record says (since 1.4.1); "" for any other."""
    if not os.path.isfile(record_of(row)):
        return ""
    try:
        with open(record_of(row), encoding="utf8") as fh:
            record = json.load(fh)
    except ValueError:
        return ""
    if record["status"] != "ok":
        return ""
    if not os.path.isfile(row["out_tif"]):
        return "OUTPUT_MISSING"
    return "" if record.get("output_bytes") in (None, os.path.getsize(row["out_tif"])) else "OUTPUT_CHANGED"


def note_compared_size(row):
    """ImProc 1.4.1 adds to the record of an earlier version what it found for the pixel size; nothing else in the record changes."""
    if EARLIER or not os.path.isfile(record_of(row)):
        return
    with open(record_of(row), encoding="utf8") as fh:
        record = json.load(fh)
    if record["status"] == "ok" and record["versions"]["lmproc"] in EARLIER_VERSIONS and "pixel_size_compared_later" not in record:
        write_json(record_of(row), {**record, "pixel_size_compared_later": {"lmproc": VERSION, "outcome": "confirmed", "note": ""}})


def remember(work, path):
    """Add the present state of a source file to source_hashes.csv, as ImProc does with each state that it reads."""
    table, now = os.path.join(work, "source_hashes.csv"), os.stat(path)
    row = [path, str(now.st_size), repr(now.st_mtime), sha256(path)]
    with open(table, "a+", encoding="utf8", newline="") as fh:
        fh.seek(0)
        known = list(csv.reader(fh))
        if row not in known:
            csv.writer(fh).writerows([row] if known else [["path", "bytes", "mtime", "sha256"], row])


def name_changed_sources(work, args):
    """What a run of render, analyse or report says of them; the words of ImProc 1.4.1."""
    rows = [r for r in selected(work, args) if r["action"] == "convert"]
    for path in {r["path"] for r in rows if not EARLIER and os.path.isfile(r["path"])}:
        remember(work, path)
    names = [f"{r['out_folder']}/{r['out_base']}" for r in rows if changed_since(r)]
    if names:
        log(work, f"WARNING: the source file of {len(names)} image(s) is not the file that was converted: it was changed or replaced since. "
                  "They count as not converted, and no picture, figure or table is made of them. Run --steps catalog,convert, then the "
                  "other steps: " + ", ".join(names))


def name_undated(work, args):
    """What every run of 1.4.1 says of the series without an acquisition date; they have no output name for --match-base."""
    with open(os.path.join(work, "catalog_series.csv"), encoding="utf8", newline="") as fh:
        held = [r for r in csv.DictReader(fh) if r["action"] == "hold:NODATE" and re.search(args.match or "", r["path"], re.I)]
    if held:
        log(work, f"NOT CONVERTED: {len(held)} series are held, because LmProc read no acquisition date from the file (folder_date_issues.csv, status "
                  "NODATE). Set "
                  "undated.action: convert to convert them into NODATE_ folders: " + ", ".join(r["path"] for r in held))


def catalog(cfg, work):
    rows, found, unreadable, inside = [], [], 0, []
    for src in cfg["sources"]:
        if src.startswith(cfg["output_root"] + os.sep) and os.path.isdir(src):
            inside += [(src, os.path.join(src, name)) for name in sorted(os.listdir(src)) if os.path.isdir(os.path.join(src, name))]
    with open(os.path.join(work, "excluded_paths.csv"), "w", encoding="utf8", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(["path", "rule", "reason", "n_files", "bytes"])
        writer.writerows([path, f"exclude_paths:{cfg['output_root']}", "output_root of this run (always excluded)", 1, 1]
                         for _, path in inside)
    denied = [src for src in cfg["sources"] if not os.path.isdir(src)]
    with open(os.path.join(work, "access_denied.csv"), "w", encoding="utf8", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(["path", "error", "winerror", "errno"])
        writer.writerows([src, "FileNotFoundError(2, 'No such file or directory')", "", 2] for src in denied)
    for src in denied:
        log(work, f"   denied: {src}")
    time.sleep(float(cfg.get("fake_catalog_sleep", 0)))
    gate(cfg, "catalog")
    undated = "convert" if (cfg.get("undated") or {}).get("action", "hold") == "convert" else "hold:NODATE"
    for src in cfg["sources"]:
        for folder, _, files in sorted(os.walk(src)):
            if any(folder == path or folder.startswith(path + os.sep) for _, path in inside):
                continue
            for name in sorted(files):
                path = os.path.join(folder, name)
                if not name.endswith(".fake"):
                    if name.lower().endswith((".tif", ".tiff")):
                        found.append([path, "", "derived_tif", "pre-exported/edited TIFF (by extension; not probed)", ""])
                    elif not name.endswith((".nopixels", ".thumbnail")):
                        found.append([path, "", "other", "", ""])
                    continue
                if os.path.isfile(path + ".nopixels"):
                    found.append([path, "", "header_only", "no .ets pixel folder", ""])
                    continue
                if os.path.isfile(path + ".thumbnail"):
                    found.append([path, "", "header_only", "; only cellSens thumbnail readable", ""])
                    continue
                try:
                    with open(path, encoding="utf8") as fh:
                        listed = json.load(fh)
                except ValueError as err:          # as a vendor file that Bio-Formats cannot open
                    found.append([path, "", "unreadable", repr(err)[:300], ""])
                    unreadable += 1
                    continue
                if not listed:
                    found.append([path, "", "unreadable", f"no image series in the container ({os.path.getsize(path)} "
                                  "B; stand-in)", ""])
                    continue
                found.append([path, len(listed), "raw", "another .oir begins with the same file and goes on in other files: one of them can be "
                              "incomplete" if os.environ.get("FAKE_IMPROC_OTHER_FILES") else "", ""])
                session = os.path.join(cfg["output_root"], os.path.splitext(name)[0])
                for i, series in enumerate(listed):
                    base = f"{os.path.splitext(name)[0]}_{series['name']}"
                    action = {"DUPLICATE": "skip:duplicate-series", "NODATE": undated,
                              "LONG": "hold:PATH_TOO_LONG"}.get(series.get("behave"), "convert")
                    rows.append({"action": action, "path": path, "name": series["name"], "rel": os.path.relpath(path, src), "series": i,
                                 "out_base": base, "out_folder": os.path.join(session, "ome"),
                                 "out_tif": os.path.join(session, "ome", base + ".ome.tif")})
    with open(os.path.join(work, "catalog_files.csv"), "w", encoding="utf8", newline="") as fh:
        writer = csv.writer(fh)
        same = bool(os.environ.get("FAKE_IMPROC_SAME_PIXEL_FILES"))      # a copy of the kind .oif: equal pixel files, another header
        writer.writerow(["path", "n_series", "file_class", "reason", "converted_copy"] + ["canonical_copy", "duplicate_relation"] * same)
        writer.writerows(found)
        if same:
            writer.writerow([found[0][0] + "2", 1, "skip", "", "", found[0][0], "same-pixels-different-header"])
    with open(os.path.join(work, "catalog_series.csv"), "w", encoding="utf8", newline="") as fh:
        copies = [row for row in rows if row["action"] == "skip:duplicate-series"] if os.environ.get("FAKE_IMPROC_OTHER_SIZE") else []
        for row in copies:                 # as ImProc says it since 1.4.2
            row["duplicate_check"] = "same pixels, but another pixel size than x series 0, which is converted: X 0.2 um here, 0.1 um there"
        writer = csv.DictWriter(fh, COLUMNS + ([] if EARLIER else ["catalog_version"]) + ["duplicate_check"] * bool(copies))
        writer.writeheader()
        writer.writerows(rows if EARLIER else [{**row, "catalog_version": VERSION} for row in rows])
    log(work, f"catalog: {len(rows)} series")
    for row in copies:
        log(work, f"WARNING {row['path']} series {row['series']} is not converted: {row['duplicate_check']}. The scale bar is that of the converted file")
    for text in cfg.get("fake_catalog_warnings") or ():
        log(work, f"  WARNING: {text}")
    if inside and not EARLIER:
        for src in dict.fromkeys(src for src, _ in inside):
            left = [path for of, path in inside if of == src]
            log(work, f"catalog FAILED: the source folder {src} lies inside output_root ({cfg['output_root']}), which is never searched. "
                      f"{len(left)} folder(s) of the source were left out with all their images: {', '.join(left)}. Choose an output_root "
                      "that does not hold a source folder")
    if unreadable:
        log(work, f"catalog: FAILED: {unreadable} vendor file(s) could not be opened (catalog_files.csv, "
                  "file_class unreadable)")
    if not rows:
        log(work, "catalog FAILED: no image series was found in the sources, so there is nothing to convert.")
    return unreadable + len(denied) + (not rows) + (0 if EARLIER else len(inside))


def write_source_checks(work, rows, checks):
    """One row per source file; the rows of files that this run did not look at stay."""
    table = os.path.join(work, "source_checks.csv")
    kept = {}
    if os.path.isfile(table):
        with open(table, encoding="utf8", newline="") as fh:
            kept = {r["path"]: r for r in csv.DictReader(fh)}
    for path, check in checks.items():
        kept[path] = {"path": path, "series": sum(r["path"] == path for r in rows), **check}
    with open(table, "w", encoding="utf8", newline="") as fh:
        writer = csv.DictWriter(fh, CHECK_COLUMNS)
        writer.writeheader()
        writer.writerows(kept[path] for path in sorted(kept))


def record_of(row):
    return os.path.join(os.path.dirname(row["out_folder"]), "meta", row["out_base"] + ".conversion.json")


def work_of(row):
    return os.path.join(os.path.dirname(os.path.dirname(row["out_folder"])), "_pipeline")


def behaviour(row):
    with open(row["path"], encoding="utf8") as fh:
        return json.load(fh)[int(row["series"])].get("behave")


def wrong_size(row):
    """Whether an earlier version converted this series with another pixel size than its source file states. The catalogue of such a
    version does not hold the stated size."""
    if EARLIER or not row.get("catalog_version") or not os.path.isfile(record_of(row)):
        return False
    try:
        with open(record_of(row), encoding="utf8") as fh:
            record = json.load(fh)
    except ValueError:                                             # damaged: nothing is known about the image
        return False
    return record["status"] == "ok" and record.get("fake_pixel_size_um") == 0.1


def name_wrong_sizes(work, args):
    """What a run without the step convert says of them, before its steps; the words of ImProc 1.4.1."""
    wrong = [r["out_base"] for r in selected(work, args) if wrong_size(r)]
    if wrong:
        log(work, f"WARNING: {len(wrong)} image(s) that an earlier version converted have a wrong pixel size (status "
                  "WRONG_PIXEL_SIZE). No picture and no figure is made of them. Run --steps convert, then the other steps: "
                  + ", ".join(wrong))


def outside_the_catalogue(cfg, work):
    """What 1.4.1 says of converted images that the catalogue does not hold; how many of them have the status WRONG_PIXEL_SIZE, which
    it counts as failed."""
    with open(os.path.join(work, "catalog_series.csv"), encoding="utf8", newline="") as fh:
        known = {r["out_tif"] for r in csv.DictReader(fh)}
    old, wrong, end = [], [], ".conversion.json"
    for folder in sorted(os.listdir(cfg["output_root"])):
        meta = os.path.join(cfg["output_root"], folder, "meta")
        for name in sorted(os.listdir(meta)) if os.path.isdir(meta) else ():
            tif = os.path.join(cfg["output_root"], folder, "ome", name[:-len(end)] + ".ome.tif")
            if not name.endswith(end) or tif in known or not os.path.isfile(tif):
                continue
            try:
                with open(os.path.join(meta, name), encoding="utf8") as fh:
                    record = json.load(fh)
            except ValueError:
                continue
            if record["status"] == "WRONG_PIXEL_SIZE":
                wrong.append(name[:-len(end)])
            elif record["status"] == "ok" and record.get("versions", {}).get("lmproc") in EARLIER_VERSIONS:
                old.append(name[:-len(end)])
    why = ("the catalogue does not hold them, because their source file is not in the folders of 'sources' or they have another name "
           "or folder now")
    if wrong:
        log(work, f"WARNING convert: {len(wrong)} image(s) in the output folders have a wrong pixel size (status WRONG_PIXEL_SIZE; where "
                  f"X is wrong, the scale bar is, too) and are not converted again: {why}. Put the source files back and run all steps, "
                  f"or delete these images with their pictures: {', '.join(wrong)}")
    if old:
        log(work, f"WARNING convert: the pixel size of {len(old)} image(s) that an earlier version converted was not compared with "
                  f"anything: {why}. Their pixel sizes and scale bars can be wrong although their records say ok (UPGRADING.md, "
                  "entries 76 to 110). Put the source files back and run all steps, or compare a scale bar with the software of the "
                  f"microscope: {', '.join(old)}")
    return len(wrong)


def not_accepted(row, refused):
    """An earlier output that is not taken as done: moved aside, and a record that says so until the new one."""
    record = record_of(row)
    if not os.path.isfile(row["path"]) or not os.path.isfile(record) or not os.path.isfile(row["out_tif"]):
        return
    with open(record, encoding="utf8") as fh:
        told = json.load(fh)["status"] == "WRONG_PIXEL_SIZE"
    if told or wrong_size(row):
        log(work_of(row), f"NOT ACCEPTED AS DONE {row['out_base']}: its pixel size is not the one that the file states: X 0.1 um, "
                          "stated 0.01 um; converted again")
    elif changed_since(row) and not refused:                 # nothing is done with the outputs of a file that is refused
        log(work_of(row), f"NOT ACCEPTED AS DONE {row['out_base']}: the source file has changed; converted again")
    elif output_fault(row) == "OUTPUT_CHANGED" and not refused:
        log(work_of(row), f"NOT ACCEPTED AS DONE {row['out_base']}: the output is not the file that was verified; converted again")
    elif behaviour(row) != "CHANGED":
        return
    moved = set_aside(row["out_tif"])
    set_aside(record)
    write_json(record, {"status": "FAILED_NOT_CONVERTED", "failed_utc": now(), "source": row["path"],
                        "source_series": int(row["series"]), "output_moved_to": moved,
                        "reason": "the source file has changed. The file was moved aside and the conversion that "
                                  "replaces it has not passed."})


def selected(work, args):
    """The series that --match and --match-base select, also those that are held for their long paths."""
    with open(os.path.join(work, "catalog_series.csv"), encoding="utf8", newline="") as fh:
        rows = [r for r in csv.DictReader(fh) if r["action"] in ("convert", "hold:PATH_TOO_LONG")]
    if args.match:
        rows = [r for r in rows if re.search(args.match, r["path"], re.I)]
    if args.match_base:
        rows = [r for r in rows if re.search(args.match_base, r["out_base"], re.I)]
    return rows


def render(work, args):
    skipped = 0
    for row in [r for r in selected(work, args) if r["action"] == "convert"][:args.limit]:
        status = None
        if os.path.isfile(record_of(row)):
            with open(record_of(row), encoding="utf8") as fh:
                status = json.load(fh)["status"]
        if status is None and VERSION != "1.3.1":
            log(work, f"render: no PNG of {row['out_base']} (not converted: it has no conversion record)")
        elif status is None:
            log(work, f"render: no projection for {row['out_base']} (not converted)")
        skipped += status not in (None, "ok") or wrong_size(row)
    if skipped:
        log(work, f"render: {skipped} series NOT rendered because their conversion is not verified (png_skipped.csv)")


def convert(cfg, work, args):
    """What failed, as {word of the last line: number}."""
    rows = selected(work, args)
    held = [r for r in rows if r["action"] != "convert"]
    rows = [r for r in rows if r["action"] == "convert"]
    if held:
        log(work, f"NOT CONVERTED: {len(held)} series would write output paths longer than 250 characters (Windows allows "
                  "260) and are held (path_too_long.csv); shorten output_root by 12 characters")
    if args.limit:
        rows = rows[:args.limit]
    if not rows:
        log(work, "convert: nothing selected")
        return {"path_too_long": len(held), "nothing_selected": 1}
    failed = 0
    checks = {path: source_check(path) for path in sorted({r["path"] for r in rows})}
    for path in filter(os.path.isfile, checks):
        remember(work, path)
    refuse = (cfg.get("convert") or {}).get("on_incomplete_source", "refuse") != "convert"
    suspect = (cfg.get("convert") or {}).get("on_suspect_source") == "refuse"
    for path, check in checks.items():
        n = sum(r["path"] == path for r in rows)
        if check["outcome"] == "incomplete" and refuse:
            log(work, f"ERROR {path}: {why_not(check)}. {n} series not converted. "
                      + ("Set convert.on_incomplete_source" if check["reason"] == WHOLE else
                         "Copy the file again from where it was first saved"))
        elif check["outcome"] == "incomplete":
            log(work, f"WARNING {path}: {why_not(check)}. It is converted all the same")
        elif check["warning"]:
            log(work, f"WARNING {path}: {check['warning']}. Compare the file with the one that the microscope "
                      "saved")
            if suspect and check["outcome"] in SUSPECT:
                log(work, f"ERROR {path}: the source file may be incomplete: {check['warning']}. {n} series not converted")
    look, begun, gone = {}, set(), []
    for row in rows:
        check = checks[row["path"]]
        refused = check["outcome"] == "incomplete" and refuse or check["outcome"] in SUSPECT and suspect
        if row["path"] not in begun:
            begun.add(row["path"])
            for other in rows:
                if other["path"] == row["path"]:
                    not_accepted(other, refused)
        session, record = os.path.dirname(row["out_folder"]), record_of(row)
        done, old = False, {}
        if os.path.isfile(record):
            with open(record, encoding="utf8") as fh:
                old = json.load(fh)
            done = old["status"] == "ok" and output_fault(row) != "OUTPUT_MISSING"
        if wrong_size(row) or old.get("status") == "WRONG_PIXEL_SIZE":          # not_accepted has moved those with a source file
            if done:
                set_aside(record)
                write_json(record, {**old, "status": "WRONG_PIXEL_SIZE", "status_before": "ok",
                                    "status_reason": "its pixel size is not the one that the file states: X 0.1 um, stated 0.01 um"})
            gone.append(row["out_base"])
            failed += 1
            continue
        if refused and done:            # counted as failed; the output of another state of the file and its record stay
            failed += 1
            continue
        if done and not args.force:
            log(work, f"skip {row['out_base']}: verified before")
            continue
        behave, converted_utc = behaviour(row), now()
        warned = {"warning": "8 of the 24 blocks of the image are not stored in the file"} if behave == "WARNED" else {}
        um = 0.1 if behave == "WRONG_SIZE" and EARLIER else 0.01
        if behave in ("CHANGED", "NODATE", "WARNED", "WRONG_SIZE"):
            behave = None
        time.sleep(float(cfg.get("fake_sleep", 0)))
        gate(cfg, f"series_{row['series']}")
        os.makedirs(row["out_folder"], exist_ok=True)
        os.makedirs(os.path.dirname(record), exist_ok=True)
        if refused:
            sure = check["outcome"] == "incomplete"
            write_json(record, {"status": "REFUSED_INCOMPLETE_SOURCE" if sure else "REFUSED_SUSPECT_SOURCE",
                                "reason": why_not(check) if sure else f"the source file may be incomplete: {check['reason']}",
                                "failed_utc": now(),
                                "source": row["path"], "source_series": int(row["series"]), "source_check": check})
            failed += 1
            continue
        moved = None
        if behave == "FAIL_ON_FORCE":
            behave = None
            if args.force and os.path.isfile(row["out_tif"]):
                moved = set_aside(row["out_tif"])
                if os.path.isfile(record):
                    set_aside(record)
                write_json(record, {"status": "FAILED_NOT_CONVERTED", "failed_utc": now(), "source": row["path"],
                                    "source_series": int(row["series"]), "output_moved_to": moved,
                                    "reason": "--force. The file was moved aside and the conversion that replaces it "
                                              "has not passed.", "error": "stand-in failure"})
                failed += 1
                log(work, f"{row['out_base']}: FAILED_NOT_CONVERTED")
                continue
        if behave == "NO_RECORD":
            log(work, f"ERROR {row['out_base']}: OSError(28, 'No space left on device')")
            failed += 1
            continue
        if behave == "ERROR_RECORD":
            write_json(record, {"status": "FAILED_NOT_CONVERTED", "failed_utc": now(), "source": row["path"],
                                "source_series": int(row["series"]), "error": "stand-in error",
                                "reason": "the conversion ended with an error (writing): stand-in error"})
            log(work, f"ERROR {row['out_base']}: stand-in error")
            failed += 1
            continue
        if behave == "CRASH":
            log(work, f"crash at {row['out_base']}")
            os._exit(7)
        data = pixels(row["path"], row["series"])
        if behave == "ORPHAN":
            with open(row["out_tif"], "wb") as fh:
                fh.write(data)
            continue
        out = row["out_tif"]
        if behave is not None:
            out = os.path.join(row["out_folder"], "_failed", os.path.basename(out))
            os.makedirs(os.path.dirname(out), exist_ok=True)
        with open(out, "wb") as fh:
            fh.write(data)
        second = json.loads(os.environ.get("FAKE_IMPROC_SECOND", "{}")).get(row["out_base"], {})          # {out_base: what the record then holds}
        rec = {"status": behave or "ok", "verification": {"second_decoder": {**warned, **second}}, "converted_utc": converted_utc, "source": row["path"],
               "source_series": int(row["series"]), "output": out, "output_bytes": len(data), "source_check": check, "versions": {"lmproc": VERSION},
               "fake_pixel_size_um": um, "source_used_files_sha256": {row["path"]: sha256(row["path"])},
               "plane_zct": [[0, 0, 0], [1, 0, 0]], "plane_sha256": [hashlib.sha256(data).hexdigest()] * 2}
        if not behave and check["outcome"] not in ("complete", "not checked"):
            look[check["outcome"]] = look.get(check["outcome"], 0) + 1
        if behave:
            rec.update(reason=f"stand-in failure {behave}", step="verify")
            failed += 1
        write_json(record, rec)
        manifest, listed = os.path.join(session, "improc_manifest.json"), {}
        if os.path.isfile(manifest):
            with open(manifest, encoding="utf8") as fh:
                listed = json.load(fh)["files"]
        listed[os.path.relpath(out, session).replace(os.sep, "/")] = hashlib.sha256(data).hexdigest()
        write_json(manifest, {"files": listed})
        log(work, f"{row['out_base']}: {rec['status']}")
        if warned:
            log(work, f"WARNING {row['out_folder']}/{row['out_base']}: {warned['warning']}")
    write_source_checks(work, rows, checks)
    for row in rows:
        note_compared_size(row)
    if gone:
        log(work, f"WARNING convert: {len(gone)} image(s) that an earlier version converted have a wrong pixel size, and could not be "
                  "converted again because their source file is not there (status WRONG_PIXEL_SIZE; in brackets the axes): "
                  f"{', '.join(name + ' (X)' for name in gone)}. Where X is wrong, the scale bar is, too. Put the source files back and "
                  "run all steps again")
    for text in cfg.get("fake_warnings") or ():
        log(work, f"WARNING convert: {text}")
    for outcome, n in look.items():
        log(work, f"convert: LOOK AT {n} series of {sum(c['outcome'] == outcome for c in checks.values())} source "
                  f"file(s) with the check '{outcome}': planes, mostly the last ones, can be missing although the status is ok "
                  "(source_checks.csv; column source_check of conversion_log.csv)")
    return {"path_too_long": len(held), "convert": failed}


def report(work):
    """How many series have a record that is not ok, which ImProc counts as failed here too."""
    reports = os.path.join(work, "reports")
    os.makedirs(reports, exist_ok=True)
    with open(os.path.join(work, "catalog_series.csv"), encoding="utf8", newline="") as fh:
        rows = list(csv.DictReader(fh))
    counted = {k: 0 for k in ("complete", "ends_in_zeros", "not_closed", "incomplete", "not_checked",
                              "not_recorded")}
    lines = []
    keys = ("out_folder", "image", "out_base", "action", "status", "source_check", "source_check_note")
    for r in rows:
        status, check = "", {}
        record = os.path.join(os.path.dirname(r["out_folder"]), "meta", r["out_base"] + ".conversion.json")
        if r["action"] == "convert" and os.path.isfile(record):
            with open(record, encoding="utf8") as fh:
                rec = json.load(fh)
            status, check = "WRONG_PIXEL_SIZE" if wrong_size(r) else rec["status"], rec.get("source_check") or {}
            status = "RECORD_OF_ANOTHER_SOURCE" if changed_since(r) else status
            fault = output_fault(r) if status == "ok" else ""
            if fault == "OUTPUT_MISSING" and VERSION != "1.3.1" or fault and not EARLIER:
                status = fault
            if status == "ok":
                counted[check.get("outcome", "not recorded").replace(" ", "_")] += 1
        lines.append([r["out_folder"], r["out_base"], r["out_base"], r["action"], status, check.get("outcome", ""),
                      check.get("warning") or check.get("reason", "")])
    with open(os.path.join(reports, "summary.json"), "w", encoding="utf8") as fh:
        json.dump({"series_in_catalogue": len(rows), "source_check_of_series_converted_ok": counted}, fh)
    with open(os.path.join(reports, "conversion_log.csv"), "w", encoding="utf8", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(keys)
        writer.writerows(lines)
    return sum(line[4] not in ("", "ok") for line in lines)


def verify(argv):
    ap = argparse.ArgumentParser(prog="lmproc verify")
    ap.add_argument("--source", required=True)
    ap.add_argument("--series", type=int, required=True)
    ap.add_argument("--ome-tiff", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--jvm-heap")
    args = ap.parse_args(argv)
    need_java()
    if not os.path.isfile(args.source) or not os.path.isfile(args.ome_tiff):
        print("lmproc verify: no such file", file=sys.stderr)
        return 2
    with open(args.ome_tiff, "rb") as fh:
        same = fh.read() == pixels(args.source, args.series)
    os.makedirs(args.out, exist_ok=True)
    with open(os.path.join(args.out, "verification.json"), "w", encoding="utf8") as fh:
        json.dump({"status": "ok" if same else "FAILED_VERIFICATION"}, fh)
    if os.environ.get("FAKE_IMPROC_JAR", "tested") != "tested":
        print("lmproc verify: WARNING: this run reads the files with Bio-Formats 8.0.0 (x). This version of ImProc was tested with 9.0.0", file=sys.stderr)
    alone = os.environ.get("FAKE_IMPROC_ALONE")                     # "0", or "1": and its manifest could not be written
    print(("NOT VERIFIED: " if not same else "VERIFIED AGAINST BIO-FORMATS ALONE: " if alone else "VERIFIED: ") + args.ome_tiff)
    for line in filter(None, os.environ.get("FAKE_IMPROC_VERIFY_LINES", "").split("|")):      # as 1.4.1 prints below its result
        print("  " + line)
    return 0 if same and alone != "1" else 1


def end(work, failures):
    """The exit code of a run, and the line that names what failed."""
    if not any(failures.values()):
        return 0
    log(work, f"exit code 1: failed or not verified: {', '.join(f'{k} {v}' for k, v in failures.items() if v)}; see run.log and the "
              "step tables in <work_dir>/reports")
    return 1


def main(argv):
    if argv and argv[0] == "verify":
        return verify(argv[1:])
    ap = argparse.ArgumentParser(prog="lmproc")
    ap.add_argument("--config", required=True)
    ap.add_argument("--steps", default="catalog,convert,render,analyse,report")
    ap.add_argument("--match")
    ap.add_argument("--match-base")
    ap.add_argument("--limit", type=int)
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--jobs", type=int, default=1)
    args = ap.parse_args(argv)
    for name, text in (("--match", args.match), ("--match-base", args.match_base)):
        try:
            re.compile(text or "")
        except re.error as err:
            print(f"lmproc: {name} {text!r} is not a valid regular expression: {err}", file=sys.stderr)
            return 2
    with open(args.config, encoding="utf8") as fh:
        cfg = yaml.safe_load(fh)
    need_java()
    work = cfg["work_dir"]
    os.makedirs(work, exist_ok=True)
    with open(os.path.join(work, "run_config.used.yaml"), "w", encoding="utf8") as fh:
        yaml.safe_dump(cfg, fh)
    steps = args.steps.split(",")
    log(work, f"lmproc {VERSION} git None Bio-Formats 8.0.0")
    log(work, f"run: steps {args.steps}, jobs {args.jobs}")
    failures = {}
    if "catalog" not in steps and set(steps) & ({"convert", "render", "analyse"} | (set() if EARLIER else {"report"})) and VERSION != "1.3.1":
        todo = [r for r in selected(work, args) if r["action"] == "convert"]
        other = [r["out_folder"] for r in todo if not r["out_folder"].startswith(cfg["output_root"] + os.sep)]
        if other:
            log(work, f"STOPPED: the catalogue in {work} gives {os.path.dirname(other[0])} as the place of converted images, and that is "
                      f"not in output_root ({cfg['output_root']}): the archive was copied or moved, or output_root was changed, since "
                      f"catalog ran. The steps {', '.join(steps)} would work in that other folder. Nothing was done. Run all steps, or "
                      "catalog before these steps, with the source files in the folders that 'sources' names (without them catalog "
                      "finds no image)")
            return end(work, {"catalogue_of_another_place": len(todo)})
    bars = ((cfg.get("render") or {}).get("scale_bar") or {}).get("enabled", True)
    if "catalog" not in steps and set(steps) & {"render", "analyse", "report"} and bars and not EARLIER:
        todo = [r for r in selected(work, args) if r["action"] == "convert"]
        if not all(r.get("catalog_version") for r in todo):
            log(work, f"STOPPED: ImProc 1.4.0 or an earlier version wrote the catalogue in {work}. It did not compare every pixel size "
                      f"with the one that the source file states, so scale bars of the {len(todo)} selected image(s) can be wrong, and the "
                      f"step(s) {', '.join(steps)} would draw them. Nothing was done. Run --steps catalog,convert,render,analyse,report "
                      "once, with the source files in the folders that 'sources' names")
            return end(work, {"catalogue_of_an_earlier_version": len(todo)})
    if "catalog" in steps:
        failures["catalog"] = catalog(cfg, work)
    if "convert" in steps and not EARLIER and os.path.isdir(os.path.join(work, "earlier_images.csv")):
        # a folder here stands for a table that is open in another program on Windows, so that it cannot be moved
        log(work, f"STOPPED: earlier_images.csv in {work} cannot be moved to _superseded/ ([WinError 32]). Nothing was converted. Is it "
                  "open in another program, in a spreadsheet for example? Close it, and run again")
        return end(work, {**failures, "table_in_use": 1})
    if set(steps) & {"catalog", "convert", "report"} and not EARLIER:
        failures["wrong_size_outside_the_catalogue"] = outside_the_catalogue(cfg, work)
        if os.path.isdir(os.path.join(work, "earlier_images.csv")):
            log(work, f"ERROR earlier_images.csv in {work} is that of an earlier run and could not be replaced ([WinError 32]): do not use "
                      "it. Is it open in another program? Close it, and run again")
            failures["table_in_use"] = 1
    if not EARLIER:
        name_undated(work, args)
    if "convert" in steps:
        failures.update(convert(cfg, work, args))
    else:
        name_wrong_sizes(work, args)
    if set(steps) & {"render", "analyse", "report"}:
        name_changed_sources(work, args)
    if "render" in steps:
        render(work, args)
    fault = os.environ.get("FAKE_IMPROC_FAULT")
    if "analyse" in steps and fault == "analyse":
        print(f"provenance manifest: {work}/improc_manifest.json (of a run that was stopped: the 1 file(s) that it had finished)",
              flush=True)                                          # as ImProc 1.4.0 at the start of a run
        end_by_a_fault()
    if "analyse" in steps and fault in ("java", "java memory", "jpeg xr"):
        end_by_java(memory=fault == "java memory", at="libjxrjava.so+0x1" if fault == "jpeg xr" else None)
    if "analyse" in steps and fault == "taskkill":
        os._exit(1)
    if "analyse" in steps and fault == "worker":
        log(work, "# A fatal error has been detected by the Java Runtime Environment:")
        log(work, "FATAL: run stopped by an exception; traceback follows")
        return 1
    if "analyse" in steps and fault == "error":
        raise AttributeError("stand-in error")
    if "report" in steps:
        failures["report"] = report(work)
    code = end(work, failures)
    log(work, f"end: exit code {code}")
    if fault == "end":
        print(f"provenance manifest: {work}/improc_manifest.json", flush=True)
        end_by_a_fault()
    return code


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))