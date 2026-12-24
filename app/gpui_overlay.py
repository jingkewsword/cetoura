"""与本机 GPUI 胶囊通信。只传显示所需的文本尾部、音量、状态和按钮序号。"""
import json
import os
import queue
import subprocess
import threading
import time

from . import paths


class GpuiOverlay:
    def __init__(self, cfg, post):
        self.cfg, self.post = cfg, post
        self.process = None
        self.commands = queue.Queue(maxsize=64)
        self.ready = threading.Event()
        self.closed = False
        self.generation = 0
        self.expires = None
        self.stage = None

    def start(self):
        exe = paths.program_dir() / "cetoura-gpui-overlay.exe"
        if not exe.is_file():
            return False
        env = {k: v for k, v in os.environ.items() if k.upper() in {
            "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "APPDATA", "LOCALAPPDATA", "USERPROFILE",
            "SYSTEMDRIVE", "PROGRAMDATA", "PATH", "PROGRAMFILES", "PROGRAMFILES(X86)",
        }}
        self.process = subprocess.Popen(
            [str(exe), "--live"], cwd=exe.parent, env=env, creationflags=subprocess.CREATE_NO_WINDOW,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            text=True, encoding="utf-8",
        )
        threading.Thread(target=self._read, daemon=True).start()
        if not self.ready.wait(3) or self.process.poll() is not None:
            self.destroy()
            return False
        threading.Thread(target=self._write, daemon=True).start()
        return True

    def _read(self):
        try:
            with self.process.stdout as stream:
                if stream.readline().strip() != "ready":
                    return
                self.ready.set()
                last_action, last_at = None, 0.0
                for line in stream:
                    action, _, ident = line.strip().partition(" ")
                    if action in ("confirm", "cancel", "retry_audio", "review", "copy", "keyboard", "paste") and ident.isdecimal():
                        # A physical double click may straddle two generations.
                        now = time.monotonic()
                        if action in ("keyboard", "paste", "copy") and action == last_action and now - last_at < .35:
                            continue
                        last_action, last_at = action, now
                        self.post("overlay_click", (self, int(ident), action))
        except (OSError, ValueError):
            pass
        finally:
            if not self.closed:
                self.post("overlay_exit", self)

    def _write(self):
        try:
            with self.process.stdin as stream:
                while not self.closed:
                    command = self.commands.get()
                    if command is None:
                        return
                    stream.write(json.dumps(command, ensure_ascii=False) + "\n")
                    stream.flush()
        except (OSError, ValueError):
            if not self.closed:
                self.post("overlay_exit", self)

    def _send(self, op, **fields):
        if not self.closed:
            try:
                self.commands.put_nowait(dict(op=op, **fields))
            except queue.Full:
                # The renderer stopped reading. Never block the recorder or tray thread.
                self.post("overlay_exit", self)

    def _show(self, stage, text, *, start=False):
        if not self.cfg.get("overlay_enabled", True) and stage not in ("receipt", "confirm", "flash", "recovery", "copied", "keys", "copy_only", "paste_only", "review_failure", "review_keys", "audio_retry"):
            self.hide_now()
            return
        if start or self.stage != stage or stage == "flash":
            self.generation += 1
        self.expires = None
        self.stage = stage
        tail = " ".join(text[-256:].split())
        self._send("show", id=self.generation, stage=stage, text=tail, start=start)

    def start_listening(self):
        self._show("listening", "正在听…", start=True)

    def set_text(self, text, final=False, state="listening"):
        self._show("final" if state == "idle" or final else state, text)

    def set_level(self, level):
        if self.stage == "listening":
            self._send("level", level=float(level))

    def show_busy(self):
        self._show("busy", "识别中…")

    def show_confirm(self, text):
        self._show("confirm", text)

    def audio_retry(self):
        self._show("audio_retry", "本地识别失败，录音暂存 3 分钟", start=True)
        self.hide_after(15)

    def review_failure(self, text, allow_copy):
        self._show("review_failure" if allow_copy else "review_keys", text, start=True)
        self.hide_after(14)

    def accepts(self, generation):
        return (generation == self.generation and self.stage not in (None, "receipt", "working")
                and (self.expires is None or time.monotonic() < self.expires))

    def receipt(self):
        self._show("receipt", "已复制定稿")
        self.hide_after(.65)

    def working(self, action):
        self.generation += 1
        self.stage = "working"
        self._send("show", id=self.generation, stage="receipt",
                   text="正在复制…" if action == "copy" else "正在核对目标…", start=False)

    def recovery(self, text, *, copied=False, keyboard=False, brief=False, blocked=False, multiline=False):
        stage = "keys" if keyboard else "copied" if copied else "recovery"
        if blocked or multiline:
            if keyboard:
                self.flash(text)
                return
            stage = "copy_only" if blocked else "paste_only"
        self.generation += 1
        self._show(stage, text)
        self.hide_after(4 if brief else 10)

    def flash(self, text):
        self._show("flash", text)
        self.hide_after(1.6)

    def hide_after(self, seconds):
        self.expires = time.monotonic() + max(0, seconds - .08)
        self._send("hide", ms=max(0, round(seconds * 1000)))

    def hide_now(self):
        self.stage = None
        self.generation += 1
        self.hide_after(0)

    def destroy(self):
        self.closed = True
        try:
            self.commands.put_nowait(None)
        except queue.Full:
            pass
        proc = self.process
        if proc is not None:
            try:
                proc.wait(timeout=.3)
            except subprocess.TimeoutExpired:
                proc.terminate()
                proc.wait(timeout=1)
            if not self.ready.is_set():
                proc.stdin.close()
