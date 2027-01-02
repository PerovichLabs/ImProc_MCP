import hashlib
import json
import os
import sys

from . import __version__, end_by_a_fault

TEMPLATE = """\
# stand-in template
sources:
  - '<data-root>'
output_root: '<output-root>'
work_dir: '<output-root>/_pipeline'
config_dir: '<folder for sessions.csv>'
timezone: '<iana-time-zone>'
convert:
  compression: zlib
"""


def sha256(path):
    with open(path, "rb") as fh:
        return hashlib.sha256(fh.read()).hexdigest()


def main(argv):
    if argv == ["--version"]:
        print(f"ImProc {__version__}")
        return 0
    if len(argv) == 4 and argv[:2] == ["templates", "lmproc"] and argv[2] == "--out":
        if os.path.exists(argv[3]):
            print(f"{argv[3]} exists", file=sys.stderr)
            return 2
        with open(argv[3], "w", encoding="utf8") as fh:
            fh.write(TEMPLATE)
        return 0
    if argv and argv[0] == "verify" and len(argv) >= 2:
        if os.environ.get("FAKE_IMPROC_FAULT") == "verify":
            end_by_a_fault()
        target = argv[1]
        if os.path.isfile(target):
            manifests = [target]
        else:
            manifests = [os.path.join(d, "improc_manifest.json") for d, _, files in os.walk(target)
                         if "improc_manifest.json" in files
                         and ("--include-superseded" in argv or "_superseded" not in d.split(os.sep))]
        if not manifests:
            print("no manifest", file=sys.stderr)
            return 2
        bad = 0
        for manifest in manifests:
            with open(manifest, encoding="utf8") as fh:
                listed = json.load(fh)["files"]
            for rel, digest in listed.items():
                path = os.path.join(os.path.dirname(manifest), rel)
                if not os.path.isfile(path):
                    aside = os.path.join(os.path.dirname(path), "_superseded")
                    moved = [n for n in (sorted(os.listdir(aside)) if os.path.isdir(aside) else [])
                             if n.endswith("__" + os.path.basename(path))
                             and sha256(os.path.join(aside, n)) == digest]
                    where = os.path.dirname(rel) + "/_superseded/" + moved[0] if moved else ""
                    print(f"  MISSING  ome {rel}" + (f"  (a later run moved it to {where})" if moved else ""))
                    bad += 1
                elif sha256(path) != digest:
                    print(f"  CHANGED  ome {rel}")
                    bad += 1
        for folder in sorted(d for d, _, names in os.walk(target) if "stopped.fake" in names):         # ImProc 1.4.0
            print(f"NOTE: a run in {folder} was stopped, or goes on. Until the same steps have run again there, to their "
                  "end, files that it made again can be given above as CHANGED or MISSING")
        if os.environ.get("FAKE_IMPROC_STEP"):                          # as after ImProc 1.4.2: the word of a step that did not end well
            print(f"  STEP     {os.environ['FAKE_IMPROC_STEP']:<12s} mrc  (in mrc/: the step ended with an error. Read its messages, and run it again)")
            print(f"verify: {bad} problems; 1 step(s) did not end well: " + (
                "DIFFERENCES FOUND" if bad else "the files match their manifests, but NOT EVERY STEP ENDED WELL"))
            return 1
        print(f"verify: {bad} problems")
        return 1 if bad else 0
    print("usage", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))