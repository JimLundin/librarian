import fcntl
import os
from typing import Final
lazy from collections.abc import Sequence
lazy from pathlib import Path

from ordered.types import FrozenList, FrozenOrderedSet

from librarian.core.indexers import IndexPlan, IndexSource, stale
from librarian.core.scip import IndexMeta
from librarian.shell.application import INDEXER_ENV
from librarian.shell.infrastructure.index import IndexFiles, ProcessIndexer
from tests.support import commit, librarian_at, stage, until

BUILT: Final = IndexMeta("abc", FrozenList(), FrozenList(("index",)))
EMPTY: Final = "sh -c ': > \"$0\"' {output}"


def _files(tmp_path: Path) -> IndexFiles:
    return IndexFiles(tmp_path / "index.scip")


def _source(
    commands: Sequence[str] = ("index",),
    changed: Sequence[str] | None = (),
    staged: Sequence[str] = (),
) -> IndexSource:
    return IndexSource(
        FrozenList(commands),
        FrozenList(changed) if changed is not None else None,
        FrozenList(staged),
    )


def test_no_index_is_stale_when_an_indexer_can_build_one() -> None:
    assert stale(None, _source())


def test_nothing_is_stale_without_an_indexer() -> None:
    assert not stale(None, _source(commands=()))
    assert not stale(BUILT, _source(commands=(), changed=None))


def test_empty_index_without_indexed_changes_is_fresh() -> None:
    assert not BUILT.files
    assert not stale(BUILT, _source(changed=("README.md",)))


def test_index_from_an_unknown_commit_is_stale() -> None:
    assert stale(BUILT, _source(changed=None))


def test_indexed_file_changed_since_the_index_makes_it_stale() -> None:
    assert stale(BUILT, _source(changed=("README.md", "billing.py")))


def test_index_built_by_other_indexers_is_stale() -> None:
    assert stale(BUILT, _source(commands=("index", "other")))


def test_staged_indexed_file_makes_index_stale() -> None:
    assert stale(BUILT, _source(staged=("README.md", "src/app.ts")))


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
    plan = IndexPlan(FrozenList(), FrozenList(("true",)), FrozenList(), None)
    with files.lock_path.open("ab") as other:
        fcntl.flock(other, fcntl.LOCK_EX)
        assert (
            files.build(
                tmp_path, plan, ProcessIndexer.beside(tmp_path), lambda: BUILT
            )
            is None
        )
    assert not files.busy()


def test_a_start_leaves_no_child_behind(repo: Path) -> None:
    files = librarian_at(repo).index
    before = _children()
    assert files.rebuild(repo, {INDEXER_ENV: ""})
    assert _children() == before


def test_reading_the_graph_rebuilds_an_empty_index_built_by_other_indexers(
    repo: Path,
) -> None:
    found = librarian_at(repo, EMPTY)
    index = found.index
    index.path.parent.mkdir(parents=True, exist_ok=True)
    _ = index.path.write_bytes(b"")
    _ = index.write_meta(found.checkout.head_commit(), ("other",), {})
    _ = found.impact(())
    assert until(lambda: index.meta().commands == (EMPTY,))


def test_changes_since_a_commit_come_from_the_diff_of_the_trees(
    repo: Path,
) -> None:
    checkout = librarian_at(repo).checkout
    before = checkout.head_commit()
    _ = (repo / "notes.md").write_text("notes\n")
    stage(repo, "notes.md")
    commit(repo, "notes")
    assert checkout.changed_since(before) == ("notes.md",)
    assert checkout.changed_since(None) is None
    assert checkout.changed_since("0" * 40) is None
