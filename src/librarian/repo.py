"""Git helpers. Paths in Librarian are always repo-relative POSIX paths."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path


def _git(
    root: Path, *args: str, check: bool = True
) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(
        ["git", "-C", str(root), *args], capture_output=True, check=check
    )


def find_root(start: str | Path) -> Path:
    proc = subprocess.run(
        ["git", "-C", str(start), "rev-parse", "--show-toplevel"],
        capture_output=True,
    )
    if proc.returncode != 0:
        return Path(start).resolve()
    return Path(proc.stdout.decode().strip()).resolve()


def db_path(root: Path) -> Path:
    """Shared lease DB. Lives in the git *common* dir so every worktree of the
    same repository (one per agent) sees the same leases."""
    override = os.environ.get("LIBRARIAN_DB")
    if override:
        path = Path(override)
    else:
        proc = _git(
            root,
            "rev-parse",
            "--path-format=absolute",
            "--git-common-dir",
            check=False,
        )
        base = (
            Path(proc.stdout.decode().strip())
            if proc.returncode == 0
            else root / ".librarian"
        )
        path = base / "librarian" / "leases.db"
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def relpath(root: Path, path: str | Path) -> str | None:
    p = Path(path)
    if not p.is_absolute():
        p = Path.cwd() / p
    try:
        return p.resolve().relative_to(root).as_posix()
    except ValueError:
        return None  # outside the repository


def read_head(root: Path, rel: str, rev: str = "HEAD") -> bytes | None:
    proc = _git(root, "show", f"{rev}:{rel}", check=False)
    return proc.stdout if proc.returncode == 0 else None


def read_staged(root: Path, rel: str) -> bytes | None:
    proc = _git(root, "show", f":{rel}", check=False)
    return proc.stdout if proc.returncode == 0 else None


def staged_paths(root: Path) -> list[str]:
    proc = _git(
        root, "diff", "--cached", "--name-only", "--diff-filter=ACMRD", "-z"
    )
    return [p for p in proc.stdout.decode().split("\0") if p]


def tracked_files(root: Path, untracked: bool = False) -> list[str]:
    """Files git knows about; with ``untracked``, also new files not yet added
    (but never ignored ones), which is what agents are working on."""
    args = ["ls-files", "-z", "--cached"] + (
        ["--others", "--exclude-standard"] if untracked else []
    )
    proc = _git(root, *args, check=False)
    if proc.returncode != 0:
        return [
            p.relative_to(root).as_posix()
            for p in root.rglob("*")
            if p.is_file()
        ]
    return sorted({p for p in proc.stdout.decode().split("\0") if p})


def head_commit(root: Path) -> str | None:
    proc = _git(root, "rev-parse", "HEAD", check=False)
    return proc.stdout.decode().strip() if proc.returncode == 0 else None
