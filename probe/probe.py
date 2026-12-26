"""Which calculations of ImProc's conda environment work when it is started by the path of its python.exe, not activated."""
import os, shutil, subprocess, sys
PY = sys.argv[1]
ENV = os.path.dirname(PY)
OPS = {
 "import numpy": "import numpy",
 "matmul 2": "import numpy as np; a = np.ones((2, 2)); a @ a",
 "matmul 8": "import numpy as np; a = np.ones((8, 8)); a @ a",
 "matmul 200": "import numpy as np; a = np.ones((200, 200)); a @ a",
 "matvec 3": "import numpy as np; np.ones((3, 3)) @ np.ones(3)",
 "dot 5": "import numpy as np; np.ones(5) @ np.ones(5)",
 "solve 3": "import numpy as np; np.linalg.solve(np.eye(3) * 2, np.ones(3))",
 "inv 3": "import numpy as np; np.linalg.inv(np.eye(3) * 2)",
 "polyfit": "import numpy as np; np.polyfit(np.arange(9.), np.arange(9.), 1)",
 "svd 50": "import numpy as np; np.linalg.svd(np.random.rand(50, 50))",
 "fft": "import numpy as np; np.fft.fft2(np.random.rand(64, 64))",
 "scipy solve": "import numpy as np, scipy.linalg as l; l.solve(np.eye(50) * 2, np.ones(50))",
 "scipy nnls": "import numpy as np; from scipy.optimize import nnls; nnls(np.random.rand(20, 3), np.ones(20))",
 "scipy.special": "from scipy.special import erfcx; erfcx(1.0)",
 "skimage": "import numpy as np, skimage.filters as f; f.threshold_otsu(np.random.rand(20, 20)); f.gaussian(np.random.rand(20, 20))",
 "sklearn": "import numpy as np; from sklearn.cluster import KMeans; KMeans(3, n_init=1).fit(np.random.rand(200, 3))",
 "phasorpy": "import phasorpy.phasor, phasorpy.cluster",
 "matplotlib": "import matplotlib; matplotlib.use('Agg'); import matplotlib.pyplot as p, io; p.plot([1, 2]); p.savefig(io.BytesIO(), format='png'); p.savefig(io.BytesIO(), format='pdf')",
 "pillow": "from PIL import Image, features; import io; i = Image.new('RGB', (9, 9)); [i.save(io.BytesIO(), f) for f in ('PNG', 'JPEG', 'TIFF', 'WEBP')]",
 "imagecodecs": "import numpy as np, imagecodecs as c; a = np.arange(6400, dtype='u1').reshape(80, 80); [getattr(c, n + '_decode')(getattr(c, n + '_encode')(a)) for n in ('zlib', 'zstd', 'lzw', 'jpeg8', 'jpegxr', 'jpeg2k', 'png', 'lz4', 'blosc')]",
 "tifffile": "import numpy as np, tifffile, io; tifffile.imwrite(io.BytesIO(), np.zeros((9, 9), 'u2'), compression='zlib')",
 "h5py": "import h5py, numpy as np; f = h5py.File('p.h5', 'w'); f['a'] = np.arange(9); f.create_dataset('b', data=np.arange(99), compression='gzip'); f.close()",
 "nd2": "import nd2", "liffile": "import liffile", "pandas": "import pandas as pd; pd.DataFrame({'a': [1, 2]}).describe()",
 "ssl": "import ssl; ssl.create_default_context()", "sqlite": "import sqlite3; sqlite3.connect(':memory:')",
 "jvm": "from lmproc import bf; bf.start_jvm(); print(bf.environment_versions() if hasattr(bf, 'environment_versions') else '')",
}
FOLDERS = [ENV, *(os.path.join(ENV, *f.split("/")) for f in ("Library/mingw-w64/bin", "Library/usr/bin", "Library/bin", "Scripts", "bin"))]
other = os.path.abspath("other"); os.makedirs(other, exist_ok=True)
shutil.copy(os.path.join(os.environ["SystemRoot"], "System32", "version.dll"), os.path.join(other, "libiomp5md.dll"))
P = os.environ["PATH"]; sep = os.pathsep
shutil.copy(os.path.join(os.environ["SystemRoot"], "System32", "version.dll"), os.path.join(other, "libomp.dll"))
print("libomp.dll on the PATH of the runner:", [d for d in P.split(sep) if os.path.isfile(os.path.join(d, "libomp.dll"))])
N = sep.join(d for d in P.split(sep) if not os.path.isfile(os.path.join(d, "libomp.dll")))      # as on a computer without LLVM
PATHS = {"as it is": P, "no libomp": N, "no libomp, activated": sep.join(FOLDERS) + sep + N, "no libomp, env last": N + sep + sep.join(FOLDERS),
         "another libomp": other + sep + N, "another libomp, activated": sep.join(FOLDERS) + sep + other + sep + N,
         "another libomp, env last": other + sep + N + sep + sep.join(FOLDERS)}
print("libiomp5md.dll on the PATH of the runner:", [d for d in P.split(sep) if os.path.isfile(os.path.join(d, "libiomp5md.dll"))])
print("in System32:", os.path.isfile(os.path.join(os.environ["SystemRoot"], "System32", "libiomp5md.dll")))
print("in the environment:", [os.path.join(f, n) for f, _, ns in os.walk(ENV) for n in ns if "iomp5" in n.lower() or n.lower().startswith("mkl_rt") or "mkl_intel_thread" in n.lower()])
print("CONDA variables:", {k: v for k, v in os.environ.items() if "CONDA" in k or "JAVA" in k or "MAMBA" in k})
print("activate.d:", os.listdir(os.path.join(ENV, "etc", "conda", "activate.d")) if os.path.isdir(os.path.join(ENV, "etc", "conda", "activate.d")) else None)
print("bare python PATH:", subprocess.run([PY, "-c", "import os; print(os.environ['PATH'][:600])"], capture_output=True, text=True).stdout)

import pefile
for n in ("mkl_intel_thread.3.dll", "mkl_rt.3.dll", "mkl_core.3.dll", "libiomp5md.dll", "libomp.dll"):
    f = os.path.join(ENV, "Library", "bin", n)
    if not os.path.isfile(f):
        print(n, "is not there"); continue
    pe = pefile.PE(f, fast_load=True); pe.parse_data_directories()
    v = [e.entries.get(b"FileVersion") for i in getattr(pe, "FileInfo", []) for x in i if hasattr(x, "StringTable") for e in x.StringTable]
    print(n, os.path.getsize(f), v, "imports", [i.dll.decode() for i in getattr(pe, "DIRECTORY_ENTRY_IMPORT", [])],
          "delay", [(i.dll.decode(), len(i.imports)) for i in getattr(pe, "DIRECTORY_ENTRY_DELAY_IMPORT", [])])
    if n == "libiomp5md.dll":
        e = pe.DIRECTORY_ENTRY_EXPORT.symbols
        print("   exports", len(e), "forwarded", sum(1 for x in e if x.forwarder), [(x.name, x.forwarder) for x in e][:4])
LOADED = r"""
import ctypes, os, sys
from ctypes import wintypes as w
k = ctypes.WinDLL("kernel32"); p = ctypes.WinDLL("psapi")
k.GetCurrentProcess.restype = w.HANDLE
p.EnumProcessModules.argtypes = (w.HANDLE, ctypes.POINTER(w.HMODULE), w.DWORD, ctypes.POINTER(w.DWORD))
k.GetModuleFileNameW.argtypes = (w.HMODULE, w.LPWSTR, w.DWORD)
def loaded():
    a = (w.HMODULE * 2048)(); n = w.DWORD()
    p.EnumProcessModules(k.GetCurrentProcess(), a, ctypes.sizeof(a), ctypes.byref(n)); b = ctypes.create_unicode_buffer(1000); out = []
    for m in a[:n.value // ctypes.sizeof(w.HMODULE)]:
        k.GetModuleFileNameW(m, b, 1000); out.append(b.value)
    return [x for x in out if any(s in x.lower() for s in ("omp", "mkl", "blas", "tbb"))]
import numpy as np
print("after import:", loaded()); sys.stdout.flush()
a = np.ones((200, 200)); a @ a
print("after matmul:", loaded())
"""
for name, path in PATHS.items():
    r = subprocess.run([PY, "-c", LOADED], env=dict(os.environ, PATH=path), capture_output=True, text=True)
    print("##", name, hex(r.returncode), r.stdout, r.stderr[-300:])
r = subprocess.run([PY, "-c", "import numpy, os; print(numpy.__file__); numpy.show_config(); print(open(os.path.join(os.path.dirname(numpy.__file__), '_distributor_init.py')).read()); import threadpoolctl; print(threadpoolctl.threadpool_info())"], capture_output=True, text=True)
print(r.stdout, r.stderr[-500:])
print("CPU:", os.environ.get("PROCESSOR_IDENTIFIER"), os.cpu_count())
codes = {}
for op, code in OPS.items():
    row = []
    for name, path in PATHS.items():
        r = subprocess.run([PY, "-c", code], env=dict(os.environ, PATH=path), capture_output=True, text=True, timeout=600)
        row.append("ok" if r.returncode == 0 else f"{r.returncode:#x}")
        if r.returncode: codes[(op, name)] = (r.stderr or r.stdout).strip()[-400:]
    print(f"{op:16}", *(f"{v:>12}" for v in row), flush=True)
print("columns:", list(PATHS))
for key, text in codes.items():
    if text: print(key, "::", text)
