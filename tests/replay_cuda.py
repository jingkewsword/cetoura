"""Optional local integration test. No input device, real paste, or cloud service."""

import argparse
import os
from pathlib import Path
import tempfile
import time
from unittest.mock import patch

from app import config, gpu, paths
from app.main import Controller, read_wav
from app.model_storage import check_output


def run(models, component, sample, directory, backends=("cuda06", "cuda17")):
    audio = read_wav(sample)
    if not 0 < len(audio) <= 12 * 16000:
        raise ValueError("Choose a non-silent short test sentence")
    with patch.dict(os.environ, CETOURA_MODEL_ROOT=str(models)), \
            patch.object(paths, "base_dir", return_value=directory), \
            patch.object(paths, "models_dir", return_value=models), \
            patch.object(gpu, "component", return_value=component):
        config.save(dict(config.DEFAULTS, qwen_final=True, stream_preview=True,
                         model_dir=str(models), num_threads=4))
        c = Controller(demo=True)
        c.register_hotkeys = lambda: None
        try:
            c.engine.load()
            assert c.engine.streaming and c.engine._final is not None
            c.after(10, c.poll)
            settings = c.native_settings
            settings.devices = [("系统默认", None)]
            preview = c.engine._online
            for name in backends:
                draft = dict(settings._snapshot(), backend=name, llm_task="light",
                             cleanup="local", pauses=True)
                assert settings._apply(draft)["ok"]
                assert config.load()["final_backend"] == name
                assert config.load()["llm_task"] == "light"
                assert config.load()["asr_profiles"][0]["clean_pauses"]
                assert c.engine._online is preview
                worker = c.engine.gpu
                assert worker is not None
                t0 = time.perf_counter()
                assert c.engine.decode_segment(audio) and c.engine.last_backend == "cpu"
                while not worker.started.is_set() and time.perf_counter()-t0 < 100:
                    c.timers.run(blocking=False)
                    time.sleep(.03)
                assert worker.ready, c.engine.final_status
                print(name, "warmup seconds", round(time.perf_counter()-t0, 2), flush=True)
                delivered = []
                c.paste = lambda text, target: delivered.append(text)
                with patch("sounddevice.InputStream") as mic, patch("app.main.tray_mod.set_state"):
                    c.start_recording()
                    send = mic.call_args.kwargs["callback"]
                    for i in range(0, len(audio), 512):
                        send(audio[i:i+512, None], 512, None, None)
                    c.stop_recording()
                    t0 = time.perf_counter()
                    while c.state != "idle" and time.perf_counter()-t0 < 15:
                        c.timers.run(blocking=False)
                        time.sleep(.01)
                    assert len(delivered) == 1 and c.engine.last_backend == name
                    print(name, "mock delivery ms", round((time.perf_counter()-t0)*1000), flush=True)
                if name == backends[-1]:
                    worker._process.kill()
                    worker._process.wait(5)
                    assert c.engine.decode_segment(audio) and c.engine.last_backend == "cpu"
                previous = worker
                assert settings._apply(dict(settings._snapshot(), backend="cpu"))["ok"]
                assert previous.state == "closed" and c.engine.gpu is None
        finally:
            c.quit()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("models", type=Path)
    parser.add_argument("component", type=Path)
    parser.add_argument("sample", type=Path)
    parser.add_argument("--backend", choices=("cuda06", "cuda17"),
                        help="Only test this worker if there is limited free VRAM")
    args = parser.parse_args()
    work = Path(__file__).resolve().parents[1] / ".tmp-run" / "cuda-replay"
    check_output(work, [args.models, args.component])
    work.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=work) as tmp:
        run(args.models.resolve(), args.component.resolve(), args.sample, Path(tmp),
            [args.backend] if args.backend else ["cuda06", "cuda17"])
