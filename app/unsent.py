"""Short-lived recovery entries. Keep text out of tray callbacks, labels and logs."""
from dataclasses import dataclass, field
import time


@dataclass(frozen=True)
class Draft:
    number: int
    until: float
    label: str
    text: str = field(repr=False)


def active(c):
    rows = getattr(c, "_unsent", ())
    if not rows:
        return ()
    now = time.monotonic()
    return tuple(row for row in rows if row.until > now)


def remember(c, uncertain=False):
    if not c.last_output or c._last_output_until is None:
        return
    state = "先核对" if uncertain else "未发出"
    label = f"{time.strftime('%H:%M:%S')} · 第 {c._delivery_id} 段 · {state}"
    row = Draft(c._delivery_id, c._last_output_until, label, c.last_output)
    # Timers already scheduled for each result carry deadlines only.
    c._unsent = (row, *(old for old in active(c) if old.number != row.number))[:8]


def discard(c, number):
    c._unsent = tuple(row for row in active(c) if row.number != number)
