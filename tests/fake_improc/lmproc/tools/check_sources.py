"""Stand-in for `python -m lmproc.tools.check_sources <folder or file> ... [--out <csv>] [--counts]`."""
import argparse
import os
import sys

from ..__main__ import source_check


def main():
    ap = argparse.ArgumentParser(prog="check_sources")
    ap.add_argument("paths", nargs="+")
    ap.add_argument("--out")
    ap.add_argument("--counts", action="store_true")
    args = ap.parse_args()
    files = []
    for path in args.paths:
        if os.path.isfile(path):
            files.append(path)
        elif os.path.isdir(path):
            files += [os.path.join(d, n) for d, _, names in sorted(os.walk(path)) for n in sorted(names)
                      if n.endswith(".fake")]
        else:
            print(f"check_sources: not found: {path}", file=sys.stderr)
            return 2
    links = [os.path.join(d, n) for path in args.paths if os.path.isdir(path) for d, below, _ in os.walk(path) for n in below
             if os.path.islink(os.path.join(d, n))] if os.environ.get("FAKE_IMPROC_LINKS") else []         # as after ImProc 1.4.2
    if args.out:
        with open(args.out, "w", encoding="utf8") as fh:
            fh.write("path,outcome\n")
    if not files:
        print("check_sources: NOT CHECKED: no vendor file found")
        return 1
    counts, bad = {}, 0
    for path in files:
        check = source_check(path)
        counts[check["outcome"]] = counts.get(check["outcome"], 0) + 1
        bad += check["outcome"] == "incomplete"
        if not args.counts and check["outcome"] == "incomplete":
            print(f"INCOMPLETE {path}: {check['reason']}")
        elif not args.counts and check["warning"]:
            print(f"WARNING {path}: {check['warning']}")
    for link in links:
        print("NOT CHECKED" + (": a link that is not followed or leads to nothing" if args.counts else
                               f" {link}: a link to {os.readlink(link)}, which is not followed: name that folder too"))
    print(f".fake: {len(files)} files: " + ", ".join(f"{n} {k}" for k, n in sorted(counts.items())))
    print(f"check_sources: {len(files)} files, {bad} incomplete or not readable")
    return 1 if bad or links else 0


if __name__ == "__main__":
    sys.exit(main())
