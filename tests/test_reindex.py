import fcntl
import os
from typing import Final
lazy from pathlib import Path

from ordered.types import FrozenList, FrozenOrderedSet

from librarian.core.indexers import IndexPlan, stale
from librarian.core.scip import IndexMeta
from librarian.shell.application import INDEXER_ENV
from librarian.shell.infrastructure.index import IndexFiles
from tests.support import librarian_at

BUILT: Final = IndexMeta("abc", FrozenList())


def _files(tmp_path: Path) -> IndexFiles:
    return IndexFiles(tmp_path / "index.scip", tmp_path / "indexers")


def test_no_index_is_never_stale() -> None:
    assert not stale(None, "def", ("billing.py",))


def test_index_at_head_without_indexed_changes_is_fresh() -> None:
    assert not stale(BUILT, "abc", ("README.md",))


def test_index_behind_head_is_stale() -> None:
    assert stale(BUILT, "def", ())


def test_staged_indexed_file_makes_index_stale() -> None:
    assert stale(BUILT, "abc", ("README.md", "src/app.ts"))


def _children() -> FrozenOrderedSet[bytes]:
    found = Path(f"/proc/self/task/{os.getpid()}/children").read_bytes()
    return FrozenOrderedSet(found.split())


def test_a_held_lock_starts_nothing(tmp_path: Path) -> None:
    files = _files(tmp_path)
    spawned = list[str]()
    with files.lock_path.open("ab") as other:
        fcntl.flock(other, fcntl.LOCK_EX)
        assert not files.start(lambda: spawned.append("held"))
    assert files.start(lambda: spawned.append("free"))
    assert spawned == ["free"]


def test_a_build_that_finds_the_lock_held_builds_nothing(
    tmp_path: Path,
) -> None:
    files = _files(tmp_path)
    plan = IndexPlan(FrozenList(), FrozenList(("true",)), FrozenList())
    with files.lock_path.open("ab") as other:
        fcntl.flock(other, fcntl.LOCK_EX)
        assert files.build(tmp_path, plan, lambda: BUILT) is None
    assert not files.busy()


def test_a_start_leaves_no_child_behind(repo: Path) -> None:
    files = librarian_at(repo).index
    before = _children()
    assert files.rebuild(repo, {INDEXER_ENV: ""})
    assert _children() == before
