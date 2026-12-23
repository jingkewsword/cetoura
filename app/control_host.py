"""Control requests are admitted only on the Controller queue."""
import io
import threading
import time

from . import cleanup, online_asr
from .segments import chunks
from .text_pipeline import prepare_text


def status(c):
    engine = c.engine
    worker = engine.gpu or engine._standby
    poller = getattr(c, "_hotkey_poller", None)
    return dict(state=c.state, task=c._cli_job is not None, loaded=engine.loaded,
                hotkey=bool(poller and poller._thread and poller._thread.is_alive()),
                cuda="retiring" if engine._retiring else worker.state if worker else "off",
                game=engine.game_mode, loading=bool(c._loading and c._loading.is_alive()))


def blocked(c):
    return (c.stopping or c.state != "idle" or c.capturing_key or c._cli_job is not None
            or c.game.pending or c.game._switching or c._temporary is not None
            or c._retry_audio is not None or c._partial_busy
            or (c._loading and c._loading.is_alive())
            or any(host.process is not None or host.busy for host in (c.native_settings, c.workbench)))


def dispatch(c, row, body, reply, done):
    action = row["action"]
    if time.monotonic() >= row["deadline"]:
        reply.put((5, "expired"))
    elif action == "status":
        reply.put((0, status(c)))
    elif action == "latest":
        if not c.stopping and c.state == "idle" and c.can_copy_last():
            reply.put((0, c.last_output))
        else:
            reply.put((4, "no eligible recent result"))
    elif blocked(c) or (action in ("quit", "release") and c._has_last_output()):
        reply.put((4, "busy or unsaved work"))
    elif action == "quit":
        try:
            c.quit()
            reply.put((4, "CUDA still retiring") if c.engine._retiring else (0, "stopped"))
        except Exception:
            reply.put((6, "shutdown failed"))
        done.wait(2)
    elif action in ("load", "release", "wav", "format"):
        cancel = c._cli_job = threading.Event()

        def work():
            try:
                result = execute(c, action, body, cancel, row["deadline"])
            except (Exception, SystemExit):
                result = (6, "local task failed")
            c.post("cli_done", (cancel, reply, result))
        threading.Thread(target=work, daemon=True, name="local-task").start()
    else:
        reply.put((2, "unknown action"))


def execute(c, action, body, cancel, deadline):
    from .main import decode_wav
    engine = c.engine

    def expired():
        return cancel.is_set() or time.monotonic() >= deadline

    if expired():
        return 5, "expired"
    if action == "release":
        engine.close()
        return (4, "CUDA still retiring") if engine._retiring else (0, "released")
    if action == "format":
        raw = body.decode("utf-8-sig").strip()
        if not raw or len(raw) > 4096 or "\0" in raw:
            return 2, "invalid input"
        profile = dict(online_asr.active(c.cfg))
        options = cleanup.options(profile)
        profile.update(edit_mode="local", clean_pauses=options["pauses"], clean_repeats=options["repeats"])
        prepared = prepare_text(raw, c.cfg, profile, c.lexicon)
        output = cleanup.trim_ending(prepared.text) if prepared.trim else prepared.text
        return 0, output or raw
    if action == "wav":
        samples = decode_wav(io.BytesIO(body), bounded=True)
    engine.load()
    worker = engine.gpu
    if worker and worker.state == "loading":
        while not expired() and not worker.started.wait(.1):
            pass
    if expired():
        return 5, "cancelled or expired"
    if action == "load":
        return 0, "loaded"
    parts = []
    for block in chunks(samples):
        if expired():
            return 5, "cancelled or expired"
        parts.append(engine.decode_segment(block))
    return 0, " ".join(filter(None, parts))
