"""A stand-in for ImProc, for the tests of improc-mcp only: the same command lines, records and exit codes,
and no microscopy in it. It is never installed."""
import os

__version__ = os.environ.get("FAKE_IMPROC_VERSION", "1.3.1")