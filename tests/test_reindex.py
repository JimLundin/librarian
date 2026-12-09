import os
import sys
from typing import Final
lazy from pathlib import Path

from ordered.types import FrozenList

from librarian.core.indexers import holder, stale
from librarian.core.scip import IndexMeta
from librarian.shell.effects import process
from librarian.shell.store.index import IndexFiles

BUILT: Final = IndexMeta("abc", FrozenList())


def _files(tmp_path: Path) -> IndexFiles:
    return IndexFiles(tmp_path / "index.scip", tmp_path / "indexers")


def _dead_pid(tmp_path: Path) -> int:
    pid = process.detach(sys.executable, "-c", "", log=tmp_path / "child.log")
    _ = os.waitpid(pid, 0)
    return pid


def test_no_index_is_never_stale() -> None:
    assert not stale(None, "def", ("billing.py",))


def test_index_at_head_without_indexed_changes_is_fresh() -> None:
    assert not stale(BUILT, "abc", ("README.md",))


def test_index_behind_head_is_stale() -> None:
    assert stale(BUILT, "def", ())


def test_staged_indexed_file_makes_index_stale() -> None:
    assert stale(BUILT, "abc", ("README.md", "src/app.ts"))


def test_lock_holder_reads_a_positive_pid() -> None:
    assert holder(b"42\n") == 42
    assert holder(b"0") is None
    assert holder(b"pid") is None
    assert holder(None) is None


def test_two_starts_spawn_one_rebuild(tmp_path: Path) -> None:
    files = _files(tmp_path)
    spawned = list[int]()

    def spawn() -> int:
        spawned.append(os.getpid())
        return os.getpid()

    assert files.start(spawn)
    assert not files.start(spawn)
    assert spawned == [os.getpid()]


def test_lock_of_a_finished_rebuild_is_free(tmp_path: Path) -> None:
    files = _files(tmp_path)
    _ = files.lock_path.write_text(str(_dead_pid(tmp_path)))
    assert files.start(os.getpid)
    assert files.lock_path.read_text() == str(os.getpid())
