from shutil import which
from typing import Final
lazy from pathlib import Path

import pytest
from ordered.types import FrozenOrderedSet

from librarian.core.edges import EdgeKind
from librarian.shell.application import Librarian
from tests.support import commit, init, stage

ROOT: Final = '[tool.uv.workspace]\nmembers = ["packages/*"]\n'
BUILD: Final = (
    '[build-system]\nrequires = ["uv_build"]\nbuild-backend = "uv_build"\n'
)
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


def _write(root: Path, path: str, text: str) -> None:
    target = root / path
    target.parent.mkdir(parents=True, exist_ok=True)
    _ = target.write_text(text)


def _workspace(root: Path) -> None:
    init(root)
    _write(root, ".gitignore", ".venv/\n")
    _write(root, "pyproject.toml", ROOT)
    _write(root, "packages/alpha/pyproject.toml", ALPHA)
    _write(root, "packages/beta/pyproject.toml", BETA)
    _write(root, ALPHA_INIT, TOTAL)
    _write(root, BETA_INIT, REPORT)
    _write(root, "uv.lock", LOCK)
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
    imports = found.graph.edges_to(f"{ALPHA_INIT}::total", (EdgeKind.IMPORT,))
    assert f"{BETA_INIT}::<toplevel>" in FrozenOrderedSet(
        edge.src for edge in imports
    )
