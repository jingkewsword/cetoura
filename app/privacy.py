"""仅操作当前实例管理的文件。确认范围由主进程确定，不接收界面传来的路径。"""
from __future__ import annotations

import os
from pathlib import Path
import stat
from tempfile import NamedTemporaryFile
from typing import NamedTuple

from . import paths


def _check_entry(info: os.stat_result) -> None:
    if (stat.S_ISLNK(info.st_mode)
            or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
            or (stat.S_ISREG(info.st_mode) and info.st_nlink != 1)):
        raise ValueError("目标包含链接或重解析点，为保护其他文件，已停止操作。")


def ensure_safe(path: Path) -> None:
    """逐级检查原路径，不能先 resolve 后再判断目录联接。允许目标尚未创建。"""
    if not path.is_absolute() or ".." in path.parts:
        raise ValueError("无法确认数据目录，请检查路径。")
    for entry in (*reversed(path.parents), path):
        try:
            info = entry.lstat()
        except FileNotFoundError:
            break
        _check_entry(info)
        if not (stat.S_ISDIR(info.st_mode) or (entry == path and stat.S_ISREG(info.st_mode))):
            raise ValueError("数据目录或文件类型异常。")


class FileStamp(NamedTuple):
    identity: tuple[int, int]
    size: int
    modified_ns: int


def file_stamp(path: Path) -> FileStamp | None:
    """父目录已核对时，检查直接子文件。用于确认前后的变更检查。"""
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    _check_entry(info)
    if not stat.S_ISREG(info.st_mode):
        raise ValueError("预期的文件位置存在其他类型的对象。")
    return FileStamp((info.st_dev, info.st_ino), info.st_size, info.st_mtime_ns)


def replace_file(path: Path, data: bytes, expected: FileStamp | None) -> FileStamp:
    """先把新内容完整写入同目录，再替换仍是原版本的目标。"""
    ensure_safe(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    stream = NamedTemporaryFile(dir=path.parent, delete=False)
    temp = Path(stream.name)
    try:
        with stream:
            stream.write(data)
        ensure_safe(path)
        staged = file_stamp(temp)
        if staged is None or file_stamp(path) != expected:
            raise ValueError("文件已变更，请重新操作。")
        if expected is None:
            temp.rename(path)  # Windows 上不覆盖刚出现的同名文件。
        else:
            temp.replace(path)
        return staged
    except BaseException:
        temp.unlink(missing_ok=True)
        raise


def clear_keys(answer=None) -> str:
    from . import envfile
    from .settings_tools import Question

    target = envfile.env_path()
    ensure_safe(target)
    scope = (target, file_stamp(target))
    if answer is None:
        raise Question(
            f"将移除本应用保存的听写和整理服务密钥，无法撤销。\n{target}\n"
            "共用此文件的其他版本也会受影响。窗口中未应用的更改将丢失。\n"
            "保留旧版或手填的通用密钥、其他字段、环境变量和 DSH 凭据，服务可能仍可用。",
            "清除密钥", scope)
    if answer != scope:
        raise ValueError("密钥文件已变更，请重新确认。")
    count = envfile.clear_saved_keys(target, scope[1])
    return f"已移除 {count} 个本应用密钥。旧版或手填的通用密钥仍保留。"


def clear_records(archive, answer=None) -> str:
    from .settings_tools import Question

    directory = archive.base_dir
    if directory != paths.settings_dir() / "debug-sessions":
        raise ValueError("归档位置已变更，请重新打开设置。")
    # 不调用会创建日志目录的 log_path()，也不搜索旧版本或其他安装目录。
    log = paths.settings_dir() / "logs" / "app.log"
    ensure_safe(log)
    stamp = file_stamp(log)
    # 运行日志在确认期间可能追加诊断行，只核对文件身份。
    files = archive.managed_files()
    scope = (directory, files, log, stamp and stamp.identity)
    if answer is None:
        raise Question(
            f"将删除本应用的录音、识别文字和导出清单，无法撤销。\n{directory}\n"
            f"旧日志可能含听写原文，将清空整个日志（含诊断信息）。\n{log}\n"
            "共用以上目录的其他版本也会受影响。保留耗时统计及其他目录中的文件。\n"
            "同时清除上一段手动整理缓存，保留系统剪贴板和已输入的内容。",
            "清除输入记录", scope)
    if answer != scope:
        raise ValueError("输入记录已变更，请重新确认。")
    try:
        if stamp is not None:
            with log.open("r+b") as stream:
                info = os.fstat(stream.fileno())
                _check_entry(info)
                if (info.st_dev, info.st_ino) != stamp.identity:
                    raise ValueError("日志已变更，请重新确认。")
                stream.truncate(0)
        count = archive.purge(expected=files)
    except OSError:
        raise ValueError("清理未完成，部分记录或日志可能已清除。请关闭占用文件的程序，检查目录权限后重试。") from None
    except ValueError:
        raise ValueError("文件已变更或包含链接，已停止清理。部分记录或日志可能已清除，请检查后重试。") from None
    return f"已移除 {count} 个归档文件。" + ("已清空当前运行日志。" if stamp else "")
