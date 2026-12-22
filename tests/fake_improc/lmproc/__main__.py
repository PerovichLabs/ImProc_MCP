"""Stand-in for `python -m lmproc`. A source file is <name>.fake, a JSON list of series; each series is
{"name": ..., "behave": ...} where behave is absent (converted and verified), a failure status that the record
then holds, "DUPLICATE" (the catalogue skips it), "ORPHAN" (an OME-TIFF is written and no record) or "CRASH"
(the process ends at this series with a code ImProc does not document). The configuration key fake_sleep is the
number of seconds one series takes."""
import argparse
import csv
import datetime as dt
import hashlib
import json
import os
import sys
import time

import yaml

from . import bf

COLUMNS = ["action", "path", "series", "out_base", "out_folder", "out_tif"]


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
    rows = []
    for src in cfg["sources"]:
        for folder, _, files in sorted(os.walk(src)):
            for name in sorted(f for f in files if f.endswith(".fake")):
                path = os.path.join(folder, name)
                with open(path, encoding="utf8") as fh:
                    listed = json.load(fh)
                session = os.path.join(cfg["output_root"], os.path.splitext(name)[0])
                for i, series in enumerate(listed):
                    base = f"{os.path.splitext(name)[0]}_{series['name']}"
                    action = "skip:duplicate-series" if series.get("behave") == "DUPLICATE" else "convert"
                    rows.append({"action": action, "path": path, "series": i, "out_base": base,
                                 "out_folder": os.path.join(session, "ome"),
                                 "out_tif": os.path.join(session, "ome", base + ".ome.tif")})
    with open(os.path.join(work, "catalog_series.csv"), "w", encoding="utf8", newline="") as fh:
        writer = csv.DictWriter(fh, COLUMNS)
        writer.writeheader()
        writer.writerows(rows)
    with open(os.path.join(work, "catalog_files.csv"), "w", encoding="utf8", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(["path", "n_series"])
        for path in sorted({r["path"] for r in rows}):
            writer.writerow([path, sum(r["path"] == path for r in rows)])
    log(work, f"catalog: {len(rows)} series")


def convert(cfg, work, args):
    with open(os.path.join(work, "catalog_series.csv"), encoding="utf8", newline="") as fh:
        rows = [r for r in csv.DictReader(fh) if r["action"] == "convert"]
    if args.match:
        rows = [r for r in rows if args.match in r["path"]]
    if args.match_base:
        rows = [r for r in rows if args.match_base in r["out_base"]]
    if args.limit:
        rows = rows[:args.limit]
    if not rows:
        log(work, "convert: nothing selected")
        return 1
    failed = 0
    for row in rows:
        session = os.path.dirname(row["out_folder"])
        record = os.path.join(session, "meta", row["out_base"] + ".conversion.json")
        if not args.force and os.path.isfile(record):
            with open(record, encoding="utf8") as fh:
                if json.load(fh)["status"] == "ok":
                    log(work, f"skip {row['out_base']}: verified before")
                    continue
        with open(row["path"], encoding="utf8") as fh:
            behave = json.load(fh)[int(row["series"])].get("behave")
        time.sleep(float(cfg.get("fake_sleep", 0)))
        os.makedirs(row["out_folder"], exist_ok=True)
        os.makedirs(os.path.dirname(record), exist_ok=True)
        if behave == "CRASH":
            log(work, f"crash at {row['out_base']}")
            os._exit(7)
        data = pixels(row["path"], row["series"])
        if behave == "ORPHAN":
            with open(row["out_tif"], "wb") as fh:
                fh.write(data)
            continue
        out = row["out_tif"] if behave is None else row["out_tif"][:-len(".ome.tif")] + ".FAILED.ome.tif"
        with open(out, "wb") as fh:
            fh.write(data)
        rec = {"status": behave or "ok", "source": row["path"], "series": int(row["series"]), "output": out,
               "plane_zct": [[0, 0, 0], [1, 0, 0]], "plane_sha256": [hashlib.sha256(data).hexdigest()] * 2}
        if behave:
            rec.update(reason=f"stand-in failure {behave}", step="verify")
            failed += 1
        with open(record, "w", encoding="utf8") as fh:
            json.dump(rec, fh)
        if not behave:
            manifest = os.path.join(session, "improc_manifest.json")
            listed = {}
            if os.path.isfile(manifest):
                with open(manifest, encoding="utf8") as fh:
                    listed = json.load(fh)["files"]
            listed[os.path.relpath(out, session).replace(os.sep, "/")] = hashlib.sha256(data).hexdigest()
            with open(manifest, "w", encoding="utf8") as fh:
                json.dump({"files": listed}, fh)
        log(work, f"{row['out_base']}: {rec['status']}")
    return 1 if failed else 0


def report(work):
    reports = os.path.join(work, "reports")
    os.makedirs(reports, exist_ok=True)
    with open(os.path.join(work, "catalog_series.csv"), encoding="utf8", newline="") as fh:
        rows = list(csv.DictReader(fh))
    with open(os.path.join(reports, "summary.json"), "w", encoding="utf8") as fh:
        json.dump({"series_in_catalogue": len(rows)}, fh)
    with open(os.path.join(reports, "conversion_log.csv"), "w", encoding="utf8", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(["out_base", "action"])
        writer.writerows([r["out_base"], r["action"]] for r in rows)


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
    print("verified" if same else "NOT verified")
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
    code = 0
    if "catalog" in steps:
        catalog(cfg, work)
    if "convert" in steps:
        code = convert(cfg, work, args)
    if "report" in steps:
        report(work)
    log(work, f"end: exit code {code}")
    return code


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))