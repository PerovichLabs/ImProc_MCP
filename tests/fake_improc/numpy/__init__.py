"""Stand-in for NumPy: the server asks only whether a small calculation comes to its end with the right result.
FAKE_IMPROC_NUMPY: "missing" (not installed), "crash" (its libraries are not found: the process is ended at the first
product of matrices, not before), "wrong" (its result), "openmp" (its library for threads ends the process, with exit
code 3 as on Windows)."""
import os
import sys

import improc

KIND = os.environ.get("FAKE_IMPROC_NUMPY")
if KIND == "missing":
    raise ModuleNotFoundError("No module named 'numpy'")


class Value:
    """Whatever is done with it gives it again; it is smaller than anything, unless the result is to be wrong."""

    def __call__(self, *args):
        return self

    def __matmul__(self, other):
        if KIND == "crash":
            improc.end_by_a_fault()
        if KIND == "openmp":
            print("OMP: Error #15: a copy is already initialized.\nOMP: Hint Not supported.", file=sys.stderr, flush=True)
            os._exit(3)
        return self

    def __getattr__(self, name):
        return self

    def __lt__(self, other):
        return KIND != "wrong"

    __add__ = __sub__ = __rmul__ = __call__

    def __abs__(self):
        return self


arange = eye = ones = linalg = Value()
