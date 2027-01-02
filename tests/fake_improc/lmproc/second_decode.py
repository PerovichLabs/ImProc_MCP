"""Stand-in for lmproc/second_decode.py (after 1.4.1)."""


def how_to_install(library):
    return "pip install " + library if library == "json" else ""       # "json": a package that is there, and too old
