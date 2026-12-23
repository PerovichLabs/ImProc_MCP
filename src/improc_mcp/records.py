# SPDX-License-Identifier: Apache-2.0
"""Reading the records that ImProc writes. Nothing here writes, and nothing here decides what was verified:
a series counts as verified only when its own <base>.conversion.json says status "ok"."""
from __future__ import annotations

import csv
import datetime as dt
import json
import os

import yaml

VERIFIED = "ok"                      # the only status of conversion.json that means converted and verified
NO_RECORD = "NO_RECORD"              # no conversion.json: the series was not converted (or the record is gone)
UNREADABLE = "RECORD_UNREADABLE"
OUTSIDE = "RECORD_OUTSIDE_ROOTS"

# ImProc 1.3.1: the check of a source file before it is opened (lmproc/complete.py), kept in each record
SOURCE_REFUSED = "REFUSED_INCOMPLETE_SOURCE"
NOT_CONVERTED = "FAILED_NOT_CONVERTED"
INCOMPLETE = "incomplete"
LOOK_AT = ("ends in zeros", "not closed", INCOMPLETE)   # status ok, and planes can still be missing
FAILED_DIR, SUPERSEDED_DIR, FAILED_SUFFIX = "_failed", "_superseded", ".FAILED.ome.tif"
MEANINGS = {
    SOURCE_REFUSED: "the source file is incomplete (cut short, for example by a copy that did not finish). ImProc "
                    "refused the whole file and converted none of its series: this is not a crash of the "
                    "conversion and running it again changes nothing. Copy the file again from where the "
                    "microscope saved it, then convert again",
    NOT_CONVERTED: "an earlier output of this series was moved aside and the conversion that replaces it has not "
                   "passed: the series has no verified OME-TIFF now. The earlier file is kept where "
                   "output_moved_to says",
}
LOOK_AT_TEXT = ("status ok and exit code 0, but not a plain success: ImProc marked the source file of these series "
                "({marks}). The last planes can be missing or wrong although every check of the conversion passed. "
                "Compare these files with the ones the microscope saved before the OME-TIFFs are used")
UNREADABLE_TEXT = ("vendor files that ImProc's catalogue could not open (catalog_files.csv, file_class unreadable; "
                   "the catalogue step ends with exit code 1 for them and none of their series is converted). A "
                   "file that is cut short can be the cause, for example a .vsi whose .ets pixel file is "
                   "incomplete: run improc_check_sources on these files or their folder to see")
INCOMPLETE_TEXT = ("source files that are incomplete (cut short). ImProc refuses such a file as a whole; this is "
                   "not a crash of the conversion. Copy the files again from where the microscope saved them")

# keys of conversion.json with one entry per plane; left out of the short form of a record
PER_PLANE_KEYS = ("plane_sha256", "plane_zct")

csv.field_size_limit(2 ** 31 - 1)


class RecordError(Exception):
    """A record is absent or cannot be read."""


def load_config(path: str) -> dict:
    try:
        with open(path, encoding="utf8") as fh:
            cfg = yaml.safe_load(fh)
    except (OSError, UnicodeDecodeError, yaml.YAMLError) as err:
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
    duplicates = cfg.get("duplicates")
    if isinstance(duplicates, dict) and duplicates.get("hash_seed_manifest"):
        out.append(("duplicates.hash_seed_manifest", duplicates["hash_seed_manifest"]))
    return out


# A client passes on an answer of limited length only: Claude Code puts one of more than 25,000 tokens into a file,
# which a model without file tools cannot open. A row of catalog_series.csv has about 3,400 characters (67 columns).
MAX_ANSWER_CHARS = 40_000


def fit(out: dict, key: str, total: int) -> dict:
    """`out` with as many of the rows in out[key] as fit into one answer, and where to go on."""
    rows, used, kept = out[key], 0, 0
    for row in rows:
        used += len(json.dumps(row, ensure_ascii=False))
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


def read_table(path: str, offset: int = 0, limit: int = 50) -> dict:
    """Rows of a CSV table as text, exactly as written (no number is parsed)."""
    if not os.path.isfile(path):
        raise RecordError(f"{path} does not exist")
    rows, total = [], 0
    with open(path, encoding="utf8", newline="") as fh:
        reader = csv.DictReader(fh)
        for row in reader:
            if total >= offset and len(rows) < limit:
                rows.append(row)
            total += 1
        columns = reader.fieldnames or []
    return fit({"file": path, "columns": columns, "rows_total": total, "offset": offset, "rows": rows}, "rows",
               total)


def read_json(path: str):
    if not os.path.isfile(path):
        raise RecordError(f"{path} does not exist")
    try:
        with open(path, encoding="utf8") as fh:
            return json.load(fh)
    except (OSError, ValueError) as err:
        raise RecordError(f"{path} cannot be read: {err}") from err


def record_path(row: dict) -> str | None:
    """Where ImProc writes the conversion record of a catalogue row: <session>/meta/<out_base>.conversion.json,
    the OME-TIFF being <session>/<folder>/<file>."""
    out_tif, base = row.get("out_tif"), row.get("out_base")
    if not out_tif or not base:
        return None
    return os.path.join(os.path.dirname(os.path.dirname(out_tif)), "meta", base + ".conversion.json")


def series_status(work_dir: str, roots) -> list:
    """One entry per series that the catalogue marks to convert, with the status its conversion record holds."""
    table = os.path.join(work_dir, "catalog_series.csv")
    if not os.path.isfile(table):
        raise RecordError(f"{table} does not exist: the catalogue step has not written it")
    out = []
    with open(table, encoding="utf8", newline="") as fh:
        for row in csv.DictReader(fh):
            if row.get("action") != "convert":
                continue
            entry = {"out_base": row.get("out_base"), "source": row.get("path"), "series": row.get("series"),
                     "out_folder": row.get("out_folder"), "ome_tiff": row.get("out_tif")}
            path = record_path(row)
            entry["record"] = path
            if path is None or not os.path.isabs(path) or not roots.contains(path):
                entry["status"] = OUTSIDE if path else NO_RECORD
            elif not os.path.isfile(path):
                entry["status"] = NO_RECORD
            else:
                try:
                    rec = read_json(path)
                    entry["status"] = str(rec.get("status")) if isinstance(rec, dict) else UNREADABLE
                    if isinstance(rec, dict):
                        for key in ("reason", "error", "converted_utc", "output_moved_to", "output_set_aside"):
                            if rec.get(key):
                                entry[key] = str(rec[key])[:2000]
                        if rec.get("output"):
                            entry["ome_tiff"] = rec["output"]
                        check = rec.get("source_check")
                        if isinstance(check, dict) and check.get("outcome"):
                            entry["source_check"] = str(check["outcome"])
                            note = check.get("warning") or check.get("reason")
                            if note and entry["source_check"] in LOOK_AT:
                                entry["source_check_note"] = str(note)[:2000]
                except RecordError:
                    entry["status"] = UNREADABLE
            entry["verified"] = entry["status"] == VERIFIED
            if entry["status"] in MEANINGS:
                entry["meaning"] = MEANINGS[entry["status"]]
            if entry["verified"] and entry.get("source_check") in LOOK_AT:
                entry["look_at"] = True                     # verified against the source as it was read; see LOOK_AT
            out.append(entry)
    return out


def unreadable_sources(work_dir: str, shown: int = 20) -> dict:
    """The vendor files that ImProc's catalogue could not open (file_class "unreadable" in catalog_files.csv);
    {} when there is none or no catalogue. A source file that is cut short can show up here, not as refused."""
    table = os.path.join(work_dir, "catalog_files.csv")
    try:
        with open(table, encoding="utf8", newline="") as fh:
            rows = [r for r in csv.DictReader(fh) if r.get("file_class") == "unreadable"]
    except (OSError, UnicodeDecodeError, csv.Error):
        return {}
    if not rows:
        return {}
    return {"meaning": UNREADABLE_TEXT, "source_files_total": len(rows),
            "source_files": [{"path": r.get("path"), "reason": (r.get("reason") or "")[:500]}
                             for r in rows[:shown]]}


def started(text) -> float:
    """started_utc of a job as seconds since 1970; 0 when it cannot be read (every record then counts)."""
    try:
        return dt.datetime.fromisoformat(str(text)).timestamp()
    except ValueError:
        return 0.0


def written_since(entry: dict, since: float) -> bool:
    """Whether the conversion record of `entry` (of series_status) was written after the second of the time
    `since` (seconds since 1970): by converted_utc of the record, else by the time of the record file.

    Both times are known to the whole second only, so a record of the second in which the job started cannot be
    told from one of an earlier run. It is taken as older: a running job may then count a record of its own too
    late, but never one of an earlier run as its own."""
    if entry["status"] in (NO_RECORD, OUTSIDE):
        return False
    since = int(since)
    try:
        when = dt.datetime.fromisoformat(entry["converted_utc"].replace("Z", "+00:00"))
        if when.tzinfo is None:
            when = when.replace(tzinfo=dt.timezone.utc)
        return int(when.timestamp()) > since
    except (KeyError, ValueError, AttributeError):
        pass
    try:
        return int(os.path.getmtime(entry["record"])) > since
    except (OSError, TypeError):
        return False


def count_status(entries: list) -> dict:
    by_status = {}
    for e in entries:
        by_status[e["status"]] = by_status.get(e["status"], 0) + 1
    out = {"to_convert": len(entries), "verified_ok": by_status.get(VERIFIED, 0),
           "not_verified": len(entries) - by_status.get(VERIFIED, 0), "by_status": by_status}
    look = sum(1 for e in entries if e.get("look_at"))
    if look:
        out["verified_ok_to_look_at"] = look
    if by_status.get(SOURCE_REFUSED):
        out["refused_source_incomplete"] = by_status[SOURCE_REFUSED]
    return out


def source_check(work_dir: str, entries: list, shown: int = 20, summary: bool = False) -> dict:
    """What ImProc's check of the source files says that a reader must be told: files that are incomplete, and
    files that ImProc marked although their series have status ok. Read from the conversion records (`entries`
    of series_status), from <work_dir>/source_checks.csv and, with summary=True, from reports/summary.json;
    {} when there is nothing."""
    files, table = [], os.path.join(work_dir, "source_checks.csv")
    if os.path.isfile(table):
        try:
            with open(table, encoding="utf8", newline="") as fh:
                files = [r for r in csv.DictReader(fh) if r.get("outcome") in LOOK_AT]
        except (OSError, UnicodeDecodeError, csv.Error):
            files = []
    out = {}
    refused = [e for e in entries if e["status"] == SOURCE_REFUSED]
    cut = [r for r in files if r.get("outcome") == INCOMPLETE]
    if refused or cut:
        out["incomplete"] = {"meaning": INCOMPLETE_TEXT, "series_refused": len(refused),
                             "source_files_total": len(cut), "source_files": cut[:shown]}
    marked = [e for e in entries if e.get("look_at")]
    seen = [r for r in files if r.get("outcome") != INCOMPLETE]
    counts = {}
    try:        # the counts of the report step are of the time it ran: used only where summary.json is read
        counted = read_json(os.path.join(work_dir, "reports", "summary.json")) if summary else None
        counted = counted.get("source_check_of_series_converted_ok") if isinstance(counted, dict) else None
        if isinstance(counted, dict):
            counts = {k: counted[k] for k in ("ends_in_zeros", "not_closed", "incomplete") if counted.get(k)}
    except RecordError:
        pass
    if marked or seen or counts:
        by = {}
        for e in marked:
            by[e["source_check"]] = by.get(e["source_check"], 0) + 1
        marks = sorted(set(by) | {r["outcome"] for r in seen}
                       | {k.replace("_", " ") for k in counts}) or ["see source_checks.csv"]
        keys = ("out_base", "source", "series", "ome_tiff", "source_check", "source_check_note")
        out["to_look_at"] = {"meaning": LOOK_AT_TEXT.format(marks=", ".join(marks)),
                             "series_ok_total": len(marked), "series_ok_by_source_check": by,
                             "series_ok": [{k: e[k] for k in keys if k in e} for e in marked[:shown]],
                             "source_files_total": len(seen), "source_files": seen[:shown]}
        if counts:
            out["to_look_at"]["summary_json_series_converted_ok"] = counts
    return out


def set_aside(folders: list, kind: str, roots) -> list:
    """The files ImProc set aside below `folders`: kind "failed" = outputs that did not pass (tif/_failed/, and
    <base>.FAILED.ome.tif of ImProc up to 1.3.0), kind "superseded" = files a later run replaced (_superseded/).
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


def short_record(record: dict) -> dict:
    """A conversion record without its per-plane lists (their lengths are given instead)."""
    out = {}
    for key, value in record.items():
        if key in PER_PLANE_KEYS and isinstance(value, (list, dict)):
            out[key] = f"{len(value)} entries left out; ask for the full record to read them"
        else:
            out[key] = value
    return out
