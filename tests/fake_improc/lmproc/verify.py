"""Stand-in for lmproc/verify.py: which package decodes a format a second time. FAKE_IMPROC_READERS: ".czi=name,.ims=name"."""
import os

SECOND_DECODERS = dict(pair.split("=") for pair in os.environ.get("FAKE_IMPROC_READERS", "").split(",") if pair)
