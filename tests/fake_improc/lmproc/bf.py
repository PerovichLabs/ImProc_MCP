import os


def find_bioformats_jar():
    if os.environ.get("FAKE_IMPROC_NO_JAVA"):
        raise FileNotFoundError("bioformats_package.jar not found (stand-in)")
    return os.path.join("stand-in", "bioformats_package.jar")


def find_jvm():
    if os.environ.get("FAKE_IMPROC_NO_JAVA"):
        raise FileNotFoundError("no Java found (stand-in)")
    return os.path.join("stand-in", "jvm")


if os.environ.get("FAKE_IMPROC_JAR"):             # an ImProc after 1.4.1 names the Bio-Formats that it was tested with
    BIOFORMATS = {"version": "9.0.0", "sha256": "tested"}

    def jar_sha256(path):
        if os.environ["FAKE_IMPROC_JAR"] == "unread":
            raise PermissionError("the jar is closed (stand-in)")
        return os.environ["FAKE_IMPROC_JAR"]
