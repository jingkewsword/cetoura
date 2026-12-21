"""短促的双音，音量随时间衰减。"""
import io
import math
import struct
import threading
import wave
import winsound


def _play():
    data = io.BytesIO()
    with wave.open(data, "wb") as sound:
        sound.setparams((1, 2, 24000, 0, "NONE", ""))
        for i in range(4800):
            t = i / 24000
            value = sum(math.sin(math.tau * f * t) for f in (880, 1320))
            envelope = min(t * 120, 1, (0.2 - t) * 40) * math.exp(-15 * t)
            sound.writeframesraw(struct.pack("<h", round(2200 * value * envelope)))
    try:
        winsound.PlaySound(data.getvalue(), winsound.SND_MEMORY | winsound.SND_NODEFAULT)
    except RuntimeError:
        pass


def play():
    threading.Thread(target=_play, daemon=True).start()
