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
    print(f"qa_full_run: {bad} series not converted")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())