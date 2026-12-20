"""Inspect only this disposable thread's TSF manager. No activation or edits."""
import ctypes as c
import uuid


def release(interface):
    # IUnknown::Release is the third entry in the COM vtable.
    table = c.cast(interface, c.POINTER(c.POINTER(c.c_void_p))).contents
    c.WINFUNCTYPE(c.c_ulong, c.c_void_p)(table[2])(interface)


def run():
    ole = c.OleDLL("ole32", winmode=0x800)  # LOAD_LIBRARY_SEARCH_SYSTEM32
    tsf = c.WinDLL("msctf", winmode=0x800)
    tsf.TF_GetThreadMgr.argtypes = [c.POINTER(c.c_void_p)]
    ole.CoInitializeEx(None, 2)  # COINIT_APARTMENTTHREADED
    try:
        manager = c.c_void_p()
        for stage in ("before", "after"):
            if stage == "after":
                clsid = uuid.UUID("529a9e6b-6587-4f23-ab9e-9c7d683e3c50").bytes_le
                iid = uuid.UUID("aa80e801-2021-11d2-93e0-0060b067b86e").bytes_le
                ole.CoCreateInstance(clsid, None, 1, iid, c.byref(manager))
            found = c.c_void_p()
            status = tsf.TF_GetThreadMgr(c.byref(found))
            print(stage, f"HRESULT=0x{status & 0xffffffff:08x}", "manager:", bool(found))
            if status >= 0 and found:
                release(found)
    finally:
        if manager:
            release(manager)
        ole.CoUninitialize()


if __name__ == "__main__":
    run()
