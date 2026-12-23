"""Optional versioned Win64 bridge. Never search PATH or the working directory."""
import ctypes as ct
from pathlib import Path
import sys


def load(folder):
    try:
        dll = ct.CDLL(str(Path(folder).resolve() / "cetoura_native.dll"))
        if dll.cetoura_abi() != 8:
            return None
        dll.meter_callback.restype = ct.c_int
        dll.meter_free.restype = None
        dll.meter_new.restype = ct.c_void_p
        dll.meter_read.argtypes = dll.meter_free.argtypes = [ct.c_void_p]
        dll.meter_read.restype = ct.c_uint64
        dll.editor_identity.argtypes = [ct.c_void_p, ct.POINTER(ct.c_int), ct.POINTER(ct.c_bool)]
        dll.current_target.argtypes = [ct.POINTER(ct.c_size_t)]
        dll.current_target.restype = ct.c_bool
        dll.edit_message.argtypes = [ct.c_void_p, ct.c_uint, ct.c_size_t, ct.c_ssize_t, ct.POINTER(ct.c_size_t)]
        dll.edit_message.restype = ct.c_bool
        dll.emit.argtypes = [ct.c_void_p, ct.c_uint]
        dll.emit.restype = ct.c_uint
        dll.clip_open.argtypes = [ct.c_void_p]
        dll.clip_publish.argtypes = [ct.c_void_p, ct.c_uint]
        return dll
    except (OSError, AttributeError):
        return None


lib = load(sys._MEIPASS) if getattr(sys, "frozen", False) else None
