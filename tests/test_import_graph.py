from typing import Final
lazy from pathlib import Path

import pytest
from standards_runtime.collections import FrozenList

from librarian.core.selection import (
    Closure,
    Exactly,
    ImportedBy,
    Imports,
    OfRole,
    Under,
    Union,
)
from librarian.core.tree import File, FileTree, Role
from tests.recorded import RecordedRepo, recorded_repo
from tests.support import tracked_file

LANGUAGES: Final = ("py", "ts", "rs")
RUST: Final = "rs"
CRATE_ROOT: Final = "lib"


def _opened(root: Path, language: str, *, indexed: bool) -> RecordedRepo:
    return recorded_repo(
        f"imports-{language}", root / "graph.db", indexed=indexed
    )


def _files(tree: FileTree, language: str, *names: str) -> FrozenList[File]:
    return FrozenList(
        tracked_file(tree, f"{name}.{language}") for name in names
    )


@pytest.mark.parametrize("language", LANGUAGES)
@pytest.mark.parametrize("indexed", FrozenList((True, False)))
def test_imports_follow_imports_in_every_language(
    tmp_path: Path, language: str, *, indexed: bool
) -> None:
    found = _opened(tmp_path, language, indexed=indexed)
    tree = found.tree
    first = Exactly(file=tracked_file(tree, f"a.{language}"))
    everything = Under(directory=tree.root)
    closure = Union(
        parts=FrozenList((
            first,
            Closure(step=Imports(of=first, within=everything)),
        ))
    )
    roots = (CRATE_ROOT,) if language == RUST else ()
    assert found.selected(closure) == _files(
        tree, language, "a", "b", "c", *roots
    )
    assert found.selected(
        OfRole(
            of=Closure(step=ImportedBy(of=closure, within=everything)),
            role=Role.TEST,
        )
    ) == _files(tree, language, "tests/reach")


def test_a_name_links_only_to_files_the_caller_imports(tmp_path: Path) -> None:
    found = recorded_repo("names", tmp_path / "graph.db", indexed=False)
    tree = found.tree
    assert found.selected(
        Imports(
            of=Exactly(file=tracked_file(tree, "a.py")),
            within=Under(directory=tree.root),
        )
    ) == FrozenList((tracked_file(tree, "b.py"),))
