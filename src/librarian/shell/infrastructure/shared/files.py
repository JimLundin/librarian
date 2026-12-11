lazy from os import stat_result
lazy from pathlib import Path


def read_optional(path: Path) -> bytes | None:
    try:
        return path.read_bytes()
    except OSError:
        return None


def stat_optional(path: Path) -> stat_result | None:
    try:
        return path.stat()
    except OSError:
        return None


def lstat_optional(path: Path) -> stat_result | None:
    try:
        return path.lstat()
    except OSError:
        return None
