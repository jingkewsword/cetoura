"""Conservative validators for already bounded in-memory clipboard payloads.

These are never rendered, decoded as instructions or fetched. Only complete
text envelopes are admitted. Preserve payload bytes, never repair input.
"""
import re


def html(data):
    # CF_HTML offsets refer to bytes from the header start, not code points.
    data = data.rstrip(b"\0")
    if b"\0" in data or not data.startswith((b"Version:0.9", b"Version:1.0")):
        return False
    match = re.search(rb"(?m)^StartHTML:[ \t]*(\d{1,10})[ \t]*\r?$", data[:16384])
    if not match:
        return False
    start = int(match[1])
    if not match.end() < start <= min(len(data), 16384):
        return False
    fields = {}
    for line in data[:start].splitlines():
        if not line.strip():
            continue
        key, sep, value = line.partition(b":")
        if not sep or key in fields:
            return False
        if key == b"Version":
            if value.strip() not in (b"0.9", b"1.0"):
                return False
        elif key != b"SourceURL":
            if not re.fullmatch(rb"\d{1,10}", value.strip()):
                return False
            value = int(value)
        fields[key] = value
    try:
        end = fields[b"EndHTML"]
        left, right = fields[b"StartFragment"], fields[b"EndFragment"]
        if not start <= left <= right <= end <= len(data) or data[end:].strip():
            return False
        if not data[start:left].rstrip().endswith((b"<!--StartFragment-->", b"<!--StartFragment -->")):
            return False
        if not data[right:end].lstrip().startswith((b"<!--EndFragment-->", b"<!--EndFragment -->")):
            return False
        if b"StartSelection" in fields or b"EndSelection" in fields:
            a, b = fields[b"StartSelection"], fields[b"EndSelection"]
            if not left <= a <= b <= right:
                return False
            data[a:b].decode("utf-8")
        data[:start].decode("ascii")
        data[start:].decode("utf-8")
        return True
    except (KeyError, UnicodeError):
        return False


def rtf(data):
    # Plain RTF only. Exclude binary runs, embedded objects and pictures.
    data = data.rstrip(b"\0").rstrip(b"\r\n ")
    if (not data.startswith(b"{\\rtf1") or data[6:7].isdigit()
            or re.search(rb"[\x00-\x08\x0b\x0c\x0e-\x1f]|\\(?:bin|object|objdata|pict|filetbl|field)", data, re.I)):
        return False
    depth = 0
    escaped = False
    for index, byte in enumerate(data):
        if escaped:
            escaped = False
        elif byte == 92:
            escaped = True
        elif byte == 123:
            depth += 1
            if depth > 128:
                return False
        elif byte == 125:
            depth -= 1
            if depth <= 0:
                return depth == 0 and index == len(data) - 1
    return False
