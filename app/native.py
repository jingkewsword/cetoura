"""Optional versioned Win64 bridge. Never search PATH or the working directory."""
import ctypes as ct
from pathlib import Path
import sys


def load(folder):
    try:
        dll = ct.CDLL(str(Path(folder).resolve() / "cetoura_native.dll"))
        if dll.cetoura_abi() != 8:
            return None
        dll.meter_new.restype = ct.c_void_p
        dll.meter_read.argtypes = dll.meter_free.argtypes = [ct.c_void_p]
        dll.meter_read.restype = ct.c_uint64
        return dll
    except (OSError, AttributeError):
        return None


lib = load(sys._MEIPASS) if getattr(sys, "frozen", False) else None
