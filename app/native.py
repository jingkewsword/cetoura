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
        ptr, size = ct.c_void_p, ct.c_uint32
        dll.capture_callback.restype = ct.c_int
        dll.capture_register.argtypes, dll.capture_register.restype = [ptr], ptr
        dll.capture_detach.argtypes, dll.capture_detach.restype = [ptr, ct.c_bool], None
        dll.capture_new.argtypes, dll.capture_new.restype = [size], ptr
        for method in (dll.capture_len, dll.capture_failed):
            method.argtypes, method.restype = [ptr], size
        for method in (dll.capture_free, dll.capture_wait, dll.capture_wake):
            method.argtypes, method.restype = [ptr], None
        dll.capture_copy.argtypes, dll.capture_copy.restype = [ptr, size, size, ptr], ct.c_bool
        dll.capture_level.argtypes, dll.capture_level.restype = [ptr], ct.c_float
        dll.capture_final.argtypes, dll.capture_final.restype = [ptr, ptr], None
        return dll
    except (OSError, AttributeError):
        return None


lib = load(sys._MEIPASS) if getattr(sys, "frozen", False) else None
