from fcntl import LOCK_EX, flock
from typing import Final
lazy from collections.abc import Sequence
lazy from pathlib import Path

from std.collections import FrozenList

from librarian.core.indexers import IndexPlan, IndexSource, stale
from librarian.core.scip import IndexMeta
from librarian.shell.infrastructure.index import IndexFiles
from tests.fakes import EMPTY_INDEX

BUILT: Final = IndexMeta(
    commit="abc", files=FrozenList(), commands=FrozenList(("index",))
)


def _files(tmp_path: Path) -> IndexFiles:
    return IndexFiles(path=tmp_path / "index.scip")


def _source(
    commands: Sequence[str] = ("index",),
    changed: Sequence[str] | None = (),
    staged: Sequence[str] = (),
) -> IndexSource:
    return IndexSource(
        commands=FrozenList(commands),
        changed=FrozenList(changed) if changed is not None else None,
        staged=FrozenList(staged),
    )


def test_no_index_is_stale_when_an_indexer_can_build_one() -> None:
    assert stale(None, source=_source())


def test_nothing_is_stale_without_an_indexer() -> None:
    assert not stale(None, source=_source(commands=()))
    assert not stale(BUILT, source=_source(commands=(), changed=None))


def test_empty_index_without_indexed_changes_is_fresh() -> None:
    assert not BUILT.files
    assert not stale(BUILT, source=_source(changed=("README.md",)))


def test_index_from_an_unknown_commit_is_stale() -> None:
    assert stale(BUILT, source=_source(changed=None))


def test_indexed_file_changed_since_the_index_makes_it_stale() -> None:
    assert stale(BUILT, source=_source(changed=("README.md", "billing.py")))


def test_index_built_by_other_indexers_is_stale() -> None:
    assert stale(BUILT, source=_source(commands=("index", "other")))


def test_staged_indexed_file_makes_index_stale() -> None:
    assert stale(BUILT, source=_source(staged=("README.md", "src/app.ts")))


def test_a_held_lock_starts_nothing(tmp_path: Path) -> None:
    files = _files(tmp_path)
    spawned = list[str]()
    with files.lock_path.open("ab") as other:
        flock(other, LOCK_EX)
        assert not files.start(lambda: spawned.append("held"))
    assert files.start(lambda: spawned.append("free"))
    assert spawned == ["free"]


def test_a_build_that_finds_the_lock_held_builds_nothing(
    tmp_path: Path,
) -> None:
    files = _files(tmp_path)
    plan = IndexPlan(
        setup=FrozenList(),
        commands=FrozenList(("true",)),
        missing=FrozenList(),
        environment=None,
        tsconfig=None,
    )
    with files.lock_path.open("ab") as other:
        flock(other, LOCK_EX)
        assert (
            files.build(
                tmp_path, plan=plan, indexer=EMPTY_INDEX, record=lambda: BUILT
            )
            is None
        )
    assert not files.busy()
