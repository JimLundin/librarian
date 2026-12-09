import os
from pathlib import Path
lazy from pathlib import PurePath

from ordered.types import FrozenList, FrozenOrderedSet

from librarian.shell import process

DB_ENV = "LIBRARIAN_DB"
UNTRACKED = ("--others", "--exclude-standard")
STAGED = ("diff", "--cached", "--name-only", "--diff-filter=ACMRD", "-z")


def _git(root: Path, *arguments: str) -> process.Completed:
    return process.run("git", "-C", str(root), *arguments)


def _text(result: process.Completed) -> str | None:
    return result.stdout.decode().strip() if result.returncode == 0 else None


def _paths(result: process.Completed) -> FrozenList[str]:
    return FrozenList(
        sorted(
            FrozenOrderedSet(p for p in result.stdout.decode().split("\0") if p)
        )
    )


def find_root(start: Path) -> Path:
    top = _text(_git(start, "rev-parse", "--show-toplevel"))
    return Path(top or start).resolve()


def _shared_dir(root: Path) -> Path:
    common = _text(
        _git(root, "rev-parse", "--path-format=absolute", "--git-common-dir")
    )
    return Path(common) if common else root / ".librarian"


def db_path(root: Path) -> Path:
    override = os.environ.get(DB_ENV)
    path = (
        Path(override)
        if override
        else _shared_dir(root) / "librarian" / "leases.db"
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def relpath(root: Path, path: PurePath) -> str | None:
    try:
        return Path(path).resolve().relative_to(root).as_posix()
    except ValueError:
        return None


def read_revision(root: Path, rel: str, revision: str = "HEAD") -> bytes | None:
    result = _git(root, "show", f"{revision}:{rel}")
    return result.stdout if result.returncode == 0 else None


def read_staged(root: Path, rel: str) -> bytes | None:
    return read_revision(root, rel, "")


def staged_paths(root: Path) -> FrozenList[str]:
    return _paths(_git(root, *STAGED))


def tracked_files(root: Path, *, untracked: bool = False) -> FrozenList[str]:
    result = _git(
        root, "ls-files", "-z", "--cached", *(UNTRACKED if untracked else ())
    )
    if result.returncode != 0:
        return FrozenList(
            sorted(
                path.relative_to(root).as_posix()
                for path in root.rglob("*")
                if path.is_file()
            )
        )
    return _paths(result)


def head_commit(root: Path) -> str | None:
    return _text(_git(root, "rev-parse", "HEAD"))
