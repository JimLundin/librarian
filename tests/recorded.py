from dataclasses import dataclass, replace
from shutil import copytree
from typing import final
lazy from pathlib import Path

from librarian.core.indexers import SEPARATOR, IndexPlan
from librarian.shell.application import INDEXER_ENV, Librarian
from tests.support import commit, init, stage
from tools.record_indexes import REPOS, recorded


@final
@dataclass(frozen=True, slots=True)
class RecordedIndex:
    data: bytes

    def index(self, _root: Path, _plan: IndexPlan, output: Path, /) -> None:
        _ = output.write_bytes(self.data)


def checkout_of(name: str, root: Path) -> Librarian:
    _ = copytree(REPOS / name, root)
    init(root)
    stage(root)
    commit(root, "init")
    found = Librarian.at(root, {INDEXER_ENV: ""})
    assert found is not None
    return found


def with_recorded_index(found: Librarian, name: str) -> Librarian:
    recording = recorded(name)
    indexing = replace(
        found,
        indexer=RecordedIndex(recording.index),
        indexers=SEPARATOR.join(recording.commands),
    )
    _ = indexing.build_index()
    return replace(indexing, indexers="")


def indexed_librarian(name: str, root: Path) -> Librarian:
    return with_recorded_index(checkout_of(name, root), name)


def recorded_librarian(name: str, root: Path) -> Librarian:
    librarian = indexed_librarian(name, root)
    _ = librarian.refresh()
    return librarian
