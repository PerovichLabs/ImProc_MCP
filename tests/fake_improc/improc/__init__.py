"""A stand-in for ImProc, for the tests of improc-mcp only: the same command lines, records and exit codes,
and no microscopy in it. It is never installed."""
import os
import signal

__version__ = os.environ.get("FAKE_IMPROC_VERSION", "1.4.2")


def end_by_a_fault():
    """End this process as the operating system does it: on Windows with the code for a function that is not found in a
    library when it is needed first, elsewhere with the signal for a wrong access to memory."""
    if os.name == "nt":
        os._exit(0xC06D007F - (1 << 32))              # os._exit takes a signed number
    signal.signal(signal.SIGSEGV, signal.SIG_DFL)
    os.kill(os.getpid(), signal.SIGSEGV)


def end_by_java(memory=False, at=None):
    """End this process as Java does it on Windows, for an error in itself or because the memory of the computer ran out."""
    print("#\n# " + ("There is insufficient memory for the Java Runtime Environment to continue." if memory else
                     "A fatal error has been detected by the Java Runtime Environment:") + "\n#"
          + (f"\n# Problematic frame:\n# C  [{at}]" if at else ""), flush=True)
    os._exit(1)
