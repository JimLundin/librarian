from typing import Final
lazy from pathlib import Path

import pytest
from ordered.types import FrozenList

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
from tests.recorded import checkout_of, indexed_librarian
from tests.support import selected_files, tracked_file
lazy from librarian.core.selection import Selection
lazy from librarian.shell.application import Librarian

LANGUAGES: Final = ("py", "ts", "rs")
RUST: Final = "rs"
CRATE_ROOT: Final = "lib"


def _opened(root: Path, language: str, *, indexed: bool) -> Librarian:
    name = f"imports-{language}"
    if indexed:
        return indexed_librarian(name, root / name)
    return checkout_of(name, root / name)


def _files(tree: FileTree, language: str, *names: str) -> FrozenList[File]:
    return FrozenList(
        tracked_file(tree, f"{name}.{language}") for name in names
    )


def _selected(found: Librarian, selection: Selection) -> FrozenList[File]:
    _ = found.refresh()
    return selected_files(found, selection)


@pytest.mark.parametrize("language", LANGUAGES)
@pytest.mark.parametrize("indexed", [True, False])
def test_imports_follow_imports_in_every_language(
    tmp_path: Path, language: str, *, indexed: bool
) -> None:
    found = _opened(tmp_path, language, indexed=indexed)
    tree = found.checkout.tree()
    assert isinstance(tree, FileTree)
    first = Exactly(tracked_file(tree, f"a.{language}"))
    everything = Under(tree.root)
    closure = Union(FrozenList((first, Closure(Imports(first, everything)))))
    roots = (CRATE_ROOT,) if language == RUST else ()
    assert _selected(found, closure) == _files(
        tree, language, "a", "b", "c", *roots
    )
    assert _selected(
        found, OfRole(Closure(ImportedBy(closure, everything)), Role.TEST)
    ) == _files(tree, language, "tests/reach")


def test_a_name_links_only_to_files_the_caller_imports(tmp_path: Path) -> None:
    found = checkout_of("names", tmp_path / "names")
    tree = found.checkout.tree()
    assert isinstance(tree, FileTree)
    assert _selected(
        found, Imports(Exactly(tracked_file(tree, "a.py")), Under(tree.root))
    ) == FrozenList((tracked_file(tree, "b.py"),))
