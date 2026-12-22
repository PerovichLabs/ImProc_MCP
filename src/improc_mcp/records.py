# SPDX-License-Identifier: Apache-2.0
"""Reading the records that ImProc writes. Nothing here writes, and nothing here decides what was verified:
a series counts as verified only when its own <base>.conversion.json says status "ok"."""
from __future__ import annotations

import csv
import json
import os

import yaml

VERIFIED = "ok"                      # the only status of conversion.json that means converted and verified
NO_RECORD = "NO_RECORD"              # no conversion.json: the series was not converted (or the record is gone)
UNREADABLE = "RECORD_UNREADABLE"
OUTSIDE = "RECORD_OUTSIDE_ROOTS"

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
    return {"file": path, "columns": columns, "rows_total": total, "offset": offset, "rows": rows}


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
                        for key in ("reason", "error", "converted_utc"):
                            if rec.get(key):
                                entry[key] = str(rec[key])[:2000]
                        if rec.get("output"):
                            entry["ome_tiff"] = rec["output"]
                except RecordError:
                    entry["status"] = UNREADABLE
            entry["verified"] = entry["status"] == VERIFIED
            out.append(entry)
    return out


def count_status(entries: list) -> dict:
    by_status = {}
    for e in entries:
        by_status[e["status"]] = by_status.get(e["status"], 0) + 1
    return {"to_convert": len(entries), "verified_ok": by_status.get(VERIFIED, 0),
            "not_verified": len(entries) - by_status.get(VERIFIED, 0), "by_status": by_status}


def short_record(record: dict) -> dict:
    """A conversion record without its per-plane lists (their lengths are given instead)."""
    out = {}
    for key, value in record.items():
        if key in PER_PLANE_KEYS and isinstance(value, (list, dict)):
            out[key] = f"{len(value)} entries left out; ask for the full record to read them"
        else:
            out[key] = value
    return out
