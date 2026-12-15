"""手动同步两份个人词库。保留每侧原有的注释、顺序和冲突规则。"""

from pathlib import Path
from tempfile import NamedTemporaryFile

from .lexicon import merge_entries


def _snapshot(path: Path) -> bytes | None:
    try:
        return path.read_bytes()
    except FileNotFoundError:
        return None


def _replace(path: Path, before: bytes | None, after: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, suffix=".tmp", delete=False) as f:
        temp = Path(f.name)
    try:
        temp.write_bytes(after)
        if _snapshot(path) != before:
            raise ValueError("词库已被修改，请重新打开词库后再试。")
        if before is None:
            temp.rename(path)  # Windows 上目标已存在时会失败
        else:
            temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


class DictionaryMerge:
    def __init__(self, current: Path, target: Path):
        self.paths = (current, target)
        self.before = tuple(_snapshot(path) for path in self.paths)
        first, second = (merge_entries(data or b"") for data in self.before)
        conflicts = {k for k in first.keys() | second.keys()
                     if len(first.get(k, {}).keys() | second.get(k, {}).keys()) > 1}
        self.conflicts = len(conflicts)

        def missing(source, dest):
            return [next(iter(values.values())) for k, values in source.items()
                    if k not in dest and k not in conflicts]

        self.additions = (missing(second, first), missing(first, second))

    def apply(self) -> None:
        if tuple(_snapshot(p) for p in self.paths) != self.before:
            raise ValueError("词库已被修改，请重新检查后再合并。")
        written = []
        try:
            for path, before, lines in zip(self.paths, self.before, self.additions):
                if not lines:
                    continue
                data = before or b""
                if data and not data.endswith((b"\n", b"\r")):
                    data += b"\n"
                data += ("\n".join(lines) + "\n").encode("utf-8")
                _replace(path, before, data)
                written.append((path, before, data))
        except (OSError, ValueError):
            for path, before, data in written:
                if before is not None:
                    _replace(path, data, before)
            raise
