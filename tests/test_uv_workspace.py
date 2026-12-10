from typing import Final
lazy from pathlib import Path

from ordered.types import FrozenOrderedSet

from librarian.core.edges import EdgeKind
from librarian.core.selection import (
    Exactly,
    Imports,
    Under,
    import_graph,
    select,
)
from librarian.core.tree import FileTree
from librarian.shell.application import Librarian
from tests.support import (
    BUILD,
    NEEDS_INDEXER,
    commit,
    init,
    stage,
    symbol,
    tracked_file,
    write_file,
)

ROOT: Final = '[tool.uv.workspace]\nmembers = ["packages/*"]\n'
ALPHA: Final = f'[project]\nname = "alpha"\nversion = "0.1.0"\nrequires-python = ">=3.12"\n\n{BUILD}'
BETA: Final = f'[project]\nname = "beta"\nversion = "0.1.0"\nrequires-python = ">=3.12"\ndependencies = ["alpha"]\n\n[tool.uv.sources]\nalpha = {{ workspace = true }}\n\n{BUILD}'
TOTAL: Final = "def total(n: int) -> int:\n    return n\n"
REPORT: Final = (
    "from alpha import total\n\n\ndef report() -> int:\n    return total(1)\n"
)
LOCK: Final = """\
version = 1
revision = 5
requires-python = ">=3.12"

[manifest]
members = ["alpha", "beta"]

[[package]]
name = "alpha"
version = "0.1.0"
source = { editable = "packages/alpha" }

[[package]]
name = "beta"
version = "0.1.0"
source = { editable = "packages/beta" }
dependencies = [{ name = "alpha" }]

[package.metadata]
requires-dist = [{ name = "alpha", editable = "packages/alpha" }]
"""
ALPHA_INIT: Final = "packages/alpha/src/alpha/__init__.py"
BETA_INIT: Final = "packages/beta/src/beta/__init__.py"


def _workspace(root: Path) -> None:
    init(root)
    write_file(root, ".gitignore", ".venv/\n")
    write_file(root, "pyproject.toml", ROOT)
    write_file(root, "packages/alpha/pyproject.toml", ALPHA)
    write_file(root, "packages/beta/pyproject.toml", BETA)
    write_file(root, ALPHA_INIT, TOTAL)
    write_file(root, BETA_INIT, REPORT)
    write_file(root, "uv.lock", LOCK)
    stage(root)
    commit(root, "init")


@NEEDS_INDEXER
def test_python_index_links_imports_between_workspace_packages(
    tmp_path: Path,
) -> None:
    root = tmp_path / "workspace"
    _workspace(root)
    found = Librarian.at(root, {})
    assert found is not None
    _ = found.build_index()
    _ = found.refresh()
    imports = found.graph.edges_to(
        symbol(f"{ALPHA_INIT}::total"), (EdgeKind.IMPORT,)
    )
    assert symbol(f"{BETA_INIT}::<toplevel>") in FrozenOrderedSet(
        edge.src for edge in imports
    )


@NEEDS_INDEXER
def test_a_module_imported_from_its_package_links_it_and_its_packages(
    indexed_package: Librarian,
) -> None:
    tree = indexed_package.checkout.tree()
    assert isinstance(tree, FileTree)
    selected = select(
        Imports(Exactly(tracked_file(tree, "tests/t.py")), Under(tree.root)),
        tree,
        import_graph(indexed_package.graph.file_imports(), tree),
    )
    assert FrozenOrderedSet(str(file.path) for file in selected) == (
        FrozenOrderedSet((
            "src/pkg/__init__.py",
            "src/pkg/sub/__init__.py",
            "src/pkg/sub/mod.py",
        ))
    )


@NEEDS_INDEXER
def test_a_module_imported_under_an_alias_links_it(
    indexed_package: Librarian,
) -> None:
    tree = indexed_package.checkout.tree()
    assert isinstance(tree, FileTree)
    selected = select(
        Imports(
            Exactly(tracked_file(tree, "tests/aliased.py")), Under(tree.root)
        ),
        tree,
        import_graph(indexed_package.graph.file_imports(), tree),
    )
    assert "src/pkg/mod.py" in FrozenOrderedSet(
        str(file.path) for file in selected
    )
