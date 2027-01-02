import argparse
import csv
import json
import os
import sys

import yaml


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", required=True)
    ap.add_argument("--match")
    ap.add_argument("--match-base")
    ap.add_argument("--limit", type=int)
    args = ap.parse_args()
    with open(args.config, encoding="utf8") as fh:
        work = yaml.safe_load(fh)["work_dir"]
    bad = 0
    with open(os.path.join(work, "catalog_series.csv"), encoding="utf8", newline="") as fh:
        for row in csv.DictReader(fh):
            if row["action"] != "convert":
                continue
            rec = os.path.join(os.path.dirname(os.path.dirname(row["out_tif"])), "meta",
                               row["out_base"] + ".conversion.json")
            try:
                with open(rec, encoding="utf8") as fh2:
                    bad += json.load(fh2)["status"] != "ok"
            except OSError:
                bad += 1
    # as ImProc: a summary, a line of its own only for what is not good, and (1.4.0) exit code 1 without its manifest
    print(json.dumps({"scope": {"match": args.match}, "series_not_ok": bad}))
    if os.environ.get("FAKE_IMPROC_QA_LINE"):                       # a line of a module that the check uses, without its name in front
        print(os.environ["FAKE_IMPROC_QA_LINE"])
    if os.environ.get("FAKE_IMPROC_QA_WARNING"):                    # 1.4.1, whatever the result is
        print(f"qa_full_run: WARNING: {os.environ['FAKE_IMPROC_QA_WARNING']}", file=sys.stderr)
    if bad:
        print(f"qa_full_run: {bad} series NOT ok (conversion or analysis)", file=sys.stderr)
    return 1 if bad or os.path.isfile(os.path.join(work, "_superseded")) else 0


if __name__ == "__main__":
    sys.exit(main())