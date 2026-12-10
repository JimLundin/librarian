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


def recorded_librarian(name: str, root: Path) -> Librarian:
    found = recorded(name)
    _ = copytree(REPOS / name, root)
    init(root)
    stage(root)
    commit(root, "init")
    opened = Librarian.at(root, {INDEXER_ENV: SEPARATOR.join(found.commands)})
    assert opened is not None
    librarian = replace(opened, indexer=RecordedIndex(found.index))
    _ = librarian.build_index()
    _ = librarian.refresh()
    return librarian
