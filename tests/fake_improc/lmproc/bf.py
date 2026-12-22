import os


def find_bioformats_jar():
    if os.environ.get("FAKE_IMPROC_NO_JAVA"):
        raise FileNotFoundError("bioformats_package.jar not found (stand-in)")
    return os.path.join("stand-in", "bioformats_package.jar")


def find_jvm():
    if os.environ.get("FAKE_IMPROC_NO_JAVA"):
        raise FileNotFoundError("no Java found (stand-in)")
    return os.path.join("stand-in", "jvm")