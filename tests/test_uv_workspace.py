from typing import Final
lazy from pathlib import Path

from ordered.types import FrozenOrderedSet

from librarian.core.edges import EdgeKind
from librarian.core.selection import Exactly, Imports, Under
from librarian.core.tree import FileTree
from librarian.shell.application import Librarian
from tests.recorded import recorded_librarian
from tests.support import selected_files, symbol, tracked_file

ALPHA_INIT: Final = "packages/alpha/src/alpha/__init__.py"
BETA_INIT: Final = "packages/beta/src/beta/__init__.py"


def test_python_index_links_calls_between_workspace_packages(
    tmp_path: Path,
) -> None:
    found = recorded_librarian("workspace", tmp_path / "workspace")
    calls = found.graph.edges_to(
        symbol(f"{ALPHA_INIT}::total"), (EdgeKind.CALL,)
    )
    assert symbol(f"{BETA_INIT}::report") in FrozenOrderedSet(
        edge.src for edge in calls
    )


def test_a_module_imported_from_its_package_links_it_and_its_packages(
    indexed_package: Librarian,
) -> None:
    tree = indexed_package.checkout.tree()
    assert isinstance(tree, FileTree)
    selected = selected_files(
        indexed_package,
        Imports(Exactly(tracked_file(tree, "tests/t.py")), Under(tree.root)),
    )
    assert FrozenOrderedSet(str(file.path) for file in selected) == (
        FrozenOrderedSet((
            "src/pkg/__init__.py",
            "src/pkg/sub/__init__.py",
            "src/pkg/sub/mod.py",
        ))
    )


def test_a_module_imported_under_an_alias_links_it(
    indexed_package: Librarian,
) -> None:
    tree = indexed_package.checkout.tree()
    assert isinstance(tree, FileTree)
    selected = selected_files(
        indexed_package,
        Imports(
            Exactly(tracked_file(tree, "tests/aliased.py")), Under(tree.root)
        ),
    )
    assert "src/pkg/mod.py" in FrozenOrderedSet(
        str(file.path) for file in selected
    )
