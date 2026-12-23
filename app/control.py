"""Windows local control transport and standalone CLI. No application imports."""
import argparse
import ctypes as ct
from ctypes import wintypes as wt
import json
import os
import hashlib
from pathlib import Path
import queue
import secrets
import subprocess
import sys
import threading
import time
import _winapi as win
from multiprocessing.connection import PipeConnection

HOST = None  # build.ps1 substitutes the sibling executable name
VERSION = "cetoura-0.0.10/1"
ACTIONS = ("status", "quit", "load", "release", "wav", "latest", "format")
LIMIT = 40 * 1024 * 1024
kernel = ct.WinDLL("kernel32", use_last_error=True)
security = ct.WinDLL("advapi32", use_last_error=True)
kernel.OpenProcess.restype = kernel.OpenMutexW.restype = wt.HANDLE


def identity(pid):
    """Compare token user SID, authentication LUID, Windows session and elevation."""
    process = wt.HANDLE(kernel.OpenProcess(0x1000, False, pid))
    if not process:
        raise PermissionError()
    token = wt.HANDLE()
    try:
        if not security.OpenProcessToken(process, 8, ct.byref(token)):
            raise PermissionError()

        def info(kind):
            data, size = ct.create_string_buffer(4 if kind == 20 else 1024), wt.DWORD()
            if not security.GetTokenInformation(token, kind, data, len(data), ct.byref(size)):
                raise PermissionError()
            return data

        user = info(1)
        sid = ct.c_void_p.from_buffer(user)
        key = ct.string_at(sid, security.GetLengthSid(sid)) + info(10).raw[8:16] + info(12).raw[:4] + info(20).raw[:4]
        path, size = ct.create_unicode_buffer(32768), wt.DWORD(32768)
        if not kernel.QueryFullProcessImageNameW(process, 0, path, ct.byref(size)):
            raise PermissionError()
        return key.hex(), Path(path.value)
    finally:
        if token:
            kernel.CloseHandle(token)
        kernel.CloseHandle(process)


def address(server=None):
    # Isolate installations before connecting, then independently check the peer.
    key, image = identity(os.getpid())
    target = (server or image) if getattr(sys, "frozen", False) else Path(__file__)
    scope = key + "|" + os.path.normcase(str(target.resolve()))
    user = hashlib.sha256(scope.encode()).hexdigest()[:32]
    return r"\\.\pipe\cetoura-" + user


def peer(conn, server=None):
    query = kernel.GetNamedPipeServerProcessId if server else kernel.GetNamedPipeClientProcessId
    pid = wt.DWORD()
    if not query(wt.HANDLE(conn.fileno()), ct.byref(pid)):
        raise PermissionError()
    key, image = identity(pid.value)
    if key != identity(os.getpid())[0] or (server and image != server):
        raise PermissionError()
    return pid.value


def packet(conn):
    if not conn.poll(3):
        raise TimeoutError()
    row = json.loads(conn.recv_bytes(2048))
    if not isinstance(row, dict) or set(row) != {"v", "id", "action", "deadline"}:
        raise ValueError()
    if row["v"] != VERSION or row["action"] not in ACTIONS:
        raise ValueError()
    ident = row["id"]
    if not isinstance(ident, str) or len(ident) != 32 or not all(x in "0123456789abcdef" for x in ident):
        raise ValueError()
    if type(row["deadline"]) not in (int, float) or not 0 < row["deadline"] - time.monotonic() <= 180:
        raise ValueError()
    body = b""
    if row["action"] in ("wav", "format"):
        if not conn.poll(3):
            raise TimeoutError()
        body = conn.recv_bytes(LIMIT if row["action"] == "wav" else 65536)
    return row, body


def pipe(name, first):
    # Message mode, PIPE_REJECT_REMOTE_CLIENTS and bounded concurrency.
    flags = win.PIPE_ACCESS_DUPLEX | win.FILE_FLAG_OVERLAPPED
    if first:
        flags |= win.FILE_FLAG_FIRST_PIPE_INSTANCE
    return PipeConnection(win.CreateNamedPipe(name, flags, 4 | 2 | 8, 5, 65536, 65536, 0, 0))


def serve(post, name=None):
    name = name or address()
    recent = {}
    lock = threading.Lock()
    slots = threading.BoundedSemaphore(4)

    def respond(conn):
        try:
            with conn:
                peer(conn)
                row, body = packet(conn)
                now = time.monotonic()
                with lock:
                    for key in list(recent):
                        if recent[key] <= now:
                            del recent[key]
                    if row["id"] in recent or len(recent) >= 512:
                        return
                    recent[row["id"]] = row["deadline"]
                reply, done = queue.Queue(1), threading.Event()
                post("cli", (row, body, reply, done))
                try:
                    code, result = reply.get(timeout=max(.01, row["deadline"] - now))
                    conn.send_bytes(json.dumps([row["id"], code, result], ensure_ascii=False).encode())
                    if conn.poll(1):
                        conn.recv_bytes(1)
                finally:
                    done.set()
        except (OSError, ValueError, EOFError, queue.Empty, RecursionError):
            pass
        finally:
            slots.release()

    listener = pipe(name, True)
    while True:
        slots.acquire()
        conn = listener
        try:
            ov = win.ConnectNamedPipe(conn.fileno(), overlapped=True)
            ov.GetOverlappedResult(True)
        except OSError:
            listener = pipe(name, False)
            conn.close()
            slots.release()
            continue
        listener = pipe(name, False)
        threading.Thread(target=respond, args=(conn,), daemon=True).start()


def _exchange(action, body=b"", *, name=None, server=None, timeout=120):
    handle = win.CreateFile(name or address(server), win.GENERIC_READ | win.GENERIC_WRITE, 0, 0,
                            win.OPEN_EXISTING, win.FILE_FLAG_OVERLAPPED | 0x100000 | 0x10000, 0)
    with PipeConnection(handle) as conn:
        win.SetNamedPipeHandleState(handle, win.PIPE_READMODE_MESSAGE, None, None)
        peer(conn, server or identity(os.getpid())[1])
        ident = secrets.token_hex(16)
        conn.send_bytes(json.dumps(dict(v=VERSION, id=ident, action=action,
                                        deadline=time.monotonic() + timeout)).encode())
        if action in ("wav", "format"):
            conn.send_bytes(body)
        if not conn.poll(timeout):
            raise TimeoutError()
        key, code, result = json.loads(conn.recv_bytes(1024 * 1024))
        conn.send_bytes(b"+")
        if key != ident or type(code) is not int:
            raise ValueError()
        return code, result


def request(action, body=b"", *, name=None, server=None, timeout=120):
    # A hung peer must not hold the console indefinitely. Never replay mutations.
    out = queue.Queue(1)

    def run():
        try:
            out.put(_exchange(action, body, name=name, server=server, timeout=timeout))
        except Exception as exc:
            out.put(exc)
    threading.Thread(target=run, daemon=True).start()
    try:
        result = out.get(timeout=timeout + 1)
    except queue.Empty:
        raise TimeoutError() from None
    if isinstance(result, Exception):
        raise result
    return result


def main():
    parser = argparse.ArgumentParser(description="鲸尾本机控制台，format 从 UTF-8 标准输入读取")
    parser.add_argument("action", choices=(*ACTIONS, "start"))
    parser.add_argument("file", nargs="?", type=Path)
    args = parser.parse_args()
    if (args.action == "wav") != bool(args.file):
        parser.error("only wav takes a file")
    host = Path(sys.executable).resolve().with_name(HOST) if HOST else Path(sys.executable)
    expected = host if HOST else identity(os.getpid())[1]
    data = b""
    if args.file:
        with args.file.open("rb") as f:
            data = f.read(LIMIT + 1)
        if not data or len(data) > LIMIT:
            return 2, "invalid WAV size"
    elif args.action == "format":
        data = sys.stdin.buffer.read(65537)
        if not data or len(data) > 65536:
            return 2, "invalid input size"
    if args.action != "start":
        return request(args.action, data, server=expected, timeout=120 if args.action in ("load", "wav") else 8)
    try:
        return request("status", server=expected, timeout=8)
    except FileNotFoundError:
        mutex = kernel.OpenMutexW(0x100000, False, r"Global\cetoura.SingleInstance")
        if mutex or ct.get_last_error() != 2:
            if mutex:
                kernel.CloseHandle(wt.HANDLE(mutex))
            return 3, "existing or incompatible instance"
    command = [str(host)] if HOST else [str(host), "tools/dev.py", "python"]
    proc = subprocess.Popen(command, cwd=host.parent if HOST else Path(__file__).resolve().parents[1],
                            creationflags=subprocess.CREATE_NO_WINDOW, stdin=subprocess.DEVNULL,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for _ in range(150):
        time.sleep(.1)
        if proc.poll() is not None:
            return 3, "startup failed"
        try:
            return request("status", server=expected, timeout=8)
        except FileNotFoundError:
            pass
    raise TimeoutError()


if __name__ == "__main__":
    # argparse may print and exit before main returns, including redirected help.
    for stream in (sys.stdout, sys.stderr):
        if stream is not None:
            stream.reconfigure(encoding="utf-8")
    try:
        code, result = main()
    except FileNotFoundError:
        code, result = 3, "instance or file not found"
    except TimeoutError:
        code, result = 5, "timeout; check status before retrying"
    except (OSError, EOFError, ValueError):
        code, result = 6, "busy, incompatible endpoint or invalid request"
    stream = sys.stderr if code else sys.stdout
    if stream is None:
        sys.exit(code)
    print(result if isinstance(result, str) else json.dumps(result, ensure_ascii=False), file=stream)
    sys.exit(code)
