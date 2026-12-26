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
have no verified output, in the words of both versions. With FAKE_IMPROC_VERSION=1.4.0 a run without the catalogue step stops
before it does anything when the catalogue names folders outside output_root.

With FAKE_IMPROC_FAULT in the environment the process ends in the step analyse, which makes nothing otherwise: "analyse", it
crashes, after a line of ImProc 1.4.0 about an earlier run; "java" and "java memory", Java ends it; "taskkill", it ends with
exit code 1 and without a word; "worker", the words of Java are those of a worker process, and an exception of ImProc ends
the run; "error", an exception that ImProc does not name. With "end" it crashes after its last file."""
import argparse
import csv
import datetime as dt
import hashlib
import json
import os
import sys
import time

import yaml

from improc import end_by_a_fault, end_by_java

from . import bf

COLUMNS = ["action", "path", "rel", "series", "name", "out_base", "out_folder", "out_tif"]
CHECK_COLUMNS = ["path", "series", "outcome", "reason", "missing_bytes", "zero_bytes_at_end", "warning"]
REASONS = {"incomplete": "the file ends 4096 bytes before the end of its last block",
           "ends in zeros": "the last 4096 bytes of the file are zero",
           "not closed": "the file was not closed by the program that wrote it",
           "not checked": "1 of the 3 stack folders of the .vsi hold no .ets file (stack1): images can be missing"}
SUSPECT = ("ends in zeros", "not closed")


def source_check(path):
    """The check of a source file, as lmproc.complete gives it."""
    outcome = "complete"
    if os.path.isfile(path + ".check"):
        with open(path + ".check", encoding="utf8") as fh:
            outcome = fh.read().strip()
    reason = REASONS.get(outcome, "")
    return {"outcome": outcome, "reason": reason, "missing_bytes": 4096 if outcome == "incomplete" else 0,
            "zero_bytes_at_end": 4096 if outcome == "ends in zeros" else 0,
            "warning": reason if outcome != "incomplete" else ""}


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


def catalog(cfg, work):
    rows, found, unreadable = [], [], 0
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
                found.append([path, len(listed), "raw", "", ""])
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
        writer.writerow(["path", "n_series", "file_class", "reason", "converted_copy"])
        writer.writerows(found)
    with open(os.path.join(work, "catalog_series.csv"), "w", encoding="utf8", newline="") as fh:
        writer = csv.DictWriter(fh, COLUMNS)
        writer.writeheader()
        writer.writerows(rows)
    log(work, f"catalog: {len(rows)} series")
    if unreadable:
        log(work, f"catalog: FAILED: {unreadable} vendor file(s) could not be opened (catalog_files.csv, "
                  "file_class unreadable)")
    if not rows:
        log(work, "catalog FAILED: no image series was found in the sources, so there is nothing to convert.")
    return unreadable + len(denied) + (not rows)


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


def behaviour(row):
    with open(row["path"], encoding="utf8") as fh:
        return json.load(fh)[int(row["series"])].get("behave")


def not_accepted(row):
    """An earlier output that is not taken as done: moved aside, and a record that says so until the new one."""
    record = record_of(row)
    if behaviour(row) != "CHANGED" or not os.path.isfile(record) or not os.path.isfile(row["out_tif"]):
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
        rows = [r for r in rows if args.match in r["path"]]
    if args.match_base:
        rows = [r for r in rows if args.match_base in r["out_base"]]
    return rows


def render(work, args):
    skipped = 0
    for row in [r for r in selected(work, args) if r["action"] == "convert"][:args.limit]:
        status = None
        if os.path.isfile(record_of(row)):
            with open(record_of(row), encoding="utf8") as fh:
                status = json.load(fh)["status"]
        if status is None and os.environ.get("FAKE_IMPROC_VERSION") == "1.4.0":
            log(work, f"render: no PNG of {row['out_base']} (not converted: it has no conversion record)")
        elif status is None:
            log(work, f"render: no projection for {row['out_base']} (not converted)")
        skipped += status not in (None, "ok")
    if skipped:
        log(work, f"render: {skipped} series NOT rendered because their conversion is not verified (png_skipped.csv)")


def convert(cfg, work, args):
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
        log(work, "exit code 1: failed or not verified: " + (f"path_too_long {len(held)}, " if held else "") + "selected 1")
        return 1
    failed = 0
    checks = {path: source_check(path) for path in sorted({r["path"] for r in rows})}
    refuse = (cfg.get("convert") or {}).get("on_incomplete_source", "refuse") != "convert"
    suspect = (cfg.get("convert") or {}).get("on_suspect_source") == "refuse"
    for path, check in checks.items():
        n = sum(r["path"] == path for r in rows)
        if check["outcome"] == "incomplete" and refuse:
            log(work, f"ERROR {path}: the source file is incomplete: {check['reason']}. {n} series not "
                      "converted. Copy the file again from where it was first saved")
        elif check["outcome"] == "incomplete":
            log(work, f"WARNING {path}: the source file is incomplete: {check['reason']}. It is converted all the same")
        elif check["warning"]:
            log(work, f"WARNING {path}: {check['warning']}. Compare the file with the one that the microscope "
                      "saved")
            if suspect and check["outcome"] in SUSPECT:
                log(work, f"ERROR {path}: the source file may be incomplete: {check['warning']}. {n} series not converted")
    look, begun = {}, set()
    for row in rows:
        if row["path"] not in begun:
            begun.add(row["path"])
            for other in rows:
                if other["path"] == row["path"]:
                    not_accepted(other)
        session, record = os.path.dirname(row["out_folder"]), record_of(row)
        check = checks[row["path"]]
        done = False
        if os.path.isfile(record):
            with open(record, encoding="utf8") as fh:
                done = json.load(fh)["status"] == "ok"
        refused = check["outcome"] == "incomplete" and refuse or check["outcome"] in SUSPECT and suspect
        if refused and done:            # counted as failed; the output of another state of the file and its record stay
            failed += 1
            continue
        if done and not args.force:
            log(work, f"skip {row['out_base']}: verified before")
            continue
        behave, converted_utc = behaviour(row), now()
        warned = {"warning": "8 of the 24 blocks of the image are not stored in the file"} if behave == "WARNED" else {}
        if behave in ("CHANGED", "NODATE", "WARNED"):
            behave = None
        time.sleep(float(cfg.get("fake_sleep", 0)))
        gate(cfg, f"series_{row['series']}")
        os.makedirs(row["out_folder"], exist_ok=True)
        os.makedirs(os.path.dirname(record), exist_ok=True)
        if refused:
            sure = check["outcome"] == "incomplete"
            write_json(record, {"status": "REFUSED_INCOMPLETE_SOURCE" if sure else "REFUSED_SUSPECT_SOURCE",
                                "reason": f"the source file {'is' if sure else 'may be'} incomplete: {check['reason']}",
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
        rec = {"status": behave or "ok", "verification": {"second_decoder": warned}, "converted_utc": converted_utc, "source": row["path"],
               "source_series": int(row["series"]), "output": out, "source_check": check,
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
    for text in cfg.get("fake_warnings") or ():
        log(work, f"WARNING convert: {text}")
    for outcome, n in look.items():
        log(work, f"convert: LOOK AT {n} series of {sum(c['outcome'] == outcome for c in checks.values())} source "
                  f"file(s) with the check '{outcome}': the last planes can be missing although the status is ok "
                  "(source_checks.csv; column source_check of conversion_log.csv)")
    failures = {"path_too_long": len(held), "convert": failed}
    if any(failures.values()):
        log(work, f"exit code 1: failed or not verified: {', '.join(f'{k} {v}' for k, v in failures.items() if v)}; see "
                  "run.log and the step tables in <work_dir>/reports")
    return 1 if any(failures.values()) else 0


def report(work):
    reports = os.path.join(work, "reports")
    os.makedirs(reports, exist_ok=True)
    with open(os.path.join(work, "catalog_series.csv"), encoding="utf8", newline="") as fh:
        rows = list(csv.DictReader(fh))
    counted = {k: 0 for k in ("complete", "ends_in_zeros", "not_closed", "incomplete", "not_checked",
                              "not_recorded")}
    lines = []
    for r in rows:
        status, check = "", {}
        record = os.path.join(os.path.dirname(r["out_folder"]), "meta", r["out_base"] + ".conversion.json")
        if r["action"] == "convert" and os.path.isfile(record):
            with open(record, encoding="utf8") as fh:
                rec = json.load(fh)
            status, check = rec["status"], rec.get("source_check") or {}
            if status == "ok":
                counted[check.get("outcome", "not recorded").replace(" ", "_")] += 1
        lines.append([r["out_base"], r["action"], status, check.get("outcome", ""),
                      check.get("warning") or check.get("reason", "")])
    with open(os.path.join(reports, "summary.json"), "w", encoding="utf8") as fh:
        json.dump({"series_in_catalogue": len(rows), "source_check_of_series_converted_ok": counted}, fh)
    with open(os.path.join(reports, "conversion_log.csv"), "w", encoding="utf8", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(["out_base", "action", "status", "source_check", "source_check_note"])
        writer.writerows(lines)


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
    print(("VERIFIED: " if same else "NOT VERIFIED: ") + args.ome_tiff)
    return 0 if same else 1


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
    with open(args.config, encoding="utf8") as fh:
        cfg = yaml.safe_load(fh)
    need_java()
    work = cfg["work_dir"]
    os.makedirs(work, exist_ok=True)
    with open(os.path.join(work, "run_config.used.yaml"), "w", encoding="utf8") as fh:
        yaml.safe_dump(cfg, fh)
    steps = args.steps.split(",")
    log(work, f"run: steps {args.steps}, jobs {args.jobs}")
    code = said = 0
    if "catalog" not in steps and set(steps) & {"convert", "render", "analyse"} and os.environ.get("FAKE_IMPROC_VERSION") == "1.4.0":
        todo = [r for r in selected(work, args) if r["action"] == "convert"]
        other = [r["out_folder"] for r in todo if not r["out_folder"].startswith(cfg["output_root"] + os.sep)]
        if other:
            log(work, f"STOPPED: the catalogue in {work} gives {os.path.dirname(other[0])} as the place of converted images, and that is "
                      f"not in output_root ({cfg['output_root']}): the archive was copied or moved, or output_root was changed, since "
                      f"catalog ran. The steps {', '.join(steps)} would work in that other folder. Nothing was done. Run all steps, or "
                      "catalog before these steps, with the source files in the folders that 'sources' names (without them catalog "
                      "finds no image)")
            log(work, f"exit code 1: failed or not verified: catalogue_of_another_place {len(todo)}; see run.log and the step tables in "
                      "<work_dir>/reports")
            return 1
    if "catalog" in steps:
        code = 1 if catalog(cfg, work) else 0
    if "convert" in steps:
        said = convert(cfg, work, args)                            # it says itself why it ends with 1
        code = max(code, said)
    if "render" in steps:
        render(work, args)
    fault = os.environ.get("FAKE_IMPROC_FAULT")
    if "analyse" in steps and fault == "analyse":
        print(f"provenance manifest: {work}/improc_manifest.json (of a run that was stopped: the 1 file(s) that it had finished)",
              flush=True)                                          # as ImProc 1.4.0 at the start of a run
        end_by_a_fault()
    if "analyse" in steps and fault in ("java", "java memory"):
        end_by_java(memory=fault == "java memory")
    if "analyse" in steps and fault == "taskkill":
        os._exit(1)
    if "analyse" in steps and fault == "worker":
        log(work, "# A fatal error has been detected by the Java Runtime Environment:")
        log(work, "FATAL: run stopped by an exception; traceback follows")
        return 1
    if "analyse" in steps and fault == "error":
        raise AttributeError("stand-in error")
    if "report" in steps:
        report(work)
    if code and not said:
        log(work, "exit code 1: failed or not verified: catalog 1; see run.log and the step tables in <work_dir>/reports")
    log(work, f"end: exit code {code}")
    if fault == "end":
        print(f"provenance manifest: {work}/improc_manifest.json", flush=True)
        end_by_a_fault()
    return code


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))