from shutil import which
from typing import Final
lazy from pathlib import Path

import pytest
from ordered.types import FrozenOrderedDict, FrozenOrderedSet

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
    commit,
    init,
    python_package,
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


@pytest.mark.skipif(
    which("npx") is None or which("uv") is None, reason="needs npx and uv"
)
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


PACKAGE_FILES: Final = FrozenOrderedDict[str, str]((
    ("src/pkg/__init__.py", "NAME = 'pkg'\n"),
    ("src/pkg/sub/__init__.py", "NAME = 'sub'\n"),
    ("src/pkg/sub/mod.py", "def run() -> int:\n    return 1\n"),
    ("src/pkg/other.py", "def idle() -> int:\n    return 0\n"),
    (
        "tests/t.py",
        "def test_run() -> None:\n    from pkg.sub import mod\n\n    assert mod.run() == 1\n",
    ),
))


@pytest.mark.skipif(
    which("npx") is None or which("uv") is None, reason="needs npx and uv"
)
def test_a_module_imported_from_its_package_links_it_and_its_packages(
    tmp_path: Path,
) -> None:
    root = tmp_path / "package"
    python_package(root, PACKAGE_FILES)
    found = Librarian.at(root, {})
    assert found is not None
    _ = found.build_index()
    _ = found.refresh()
    tree = found.checkout.tree()
    assert isinstance(tree, FileTree)
    selected = select(
        Imports(Exactly(tracked_file(tree, "tests/t.py")), Under(tree.root)),
        tree,
        import_graph(found.graph.file_imports(), tree),
    )
    assert FrozenOrderedSet(str(file.path) for file in selected) == (
        FrozenOrderedSet((
            "src/pkg/__init__.py",
            "src/pkg/sub/__init__.py",
            "src/pkg/sub/mod.py",
        ))
    )


ALIASED_FILES: Final = FrozenOrderedDict[str, str]((
    ("src/pkg/__init__.py", "NAME = 'pkg'\n"),
    ("src/pkg/mod.py", "def run() -> int:\n    return 1\n"),
    ("src/pkg/other.py", "def idle() -> int:\n    return 0\n"),
    (
        "tests/t.py",
        "from pkg import mod as alias\n\n\ndef test_run() -> None:\n    from pkg import mod as inner\n\n    assert alias.run() == inner.run()\n",
    ),
))


@pytest.mark.skipif(
    which("npx") is None or which("uv") is None, reason="needs npx and uv"
)
def test_a_module_imported_under_an_alias_links_it(tmp_path: Path) -> None:
    root = tmp_path / "aliased"
    python_package(root, ALIASED_FILES)
    found = Librarian.at(root, {})
    assert found is not None
    _ = found.build_index()
    _ = found.refresh()
    tree = found.checkout.tree()
    assert isinstance(tree, FileTree)
    selected = select(
        Imports(Exactly(tracked_file(tree, "tests/t.py")), Under(tree.root)),
        tree,
        import_graph(found.graph.file_imports(), tree),
    )
    assert "src/pkg/mod.py" in FrozenOrderedSet(
        str(file.path) for file in selected
    )
