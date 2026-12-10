from shutil import which
from typing import Final
lazy from pathlib import Path

import pytest
from ordered.types import FrozenOrderedDict, FrozenOrderedSet

from librarian.core.symbols import SymbolId
from librarian.shell.application import Librarian
from tests.support import python_package, symbol

MODULE: Final = "src/pkg/__init__.py"
SOURCE: Final = """\
class C:
    @classmethod
    def at(cls) -> C | None:
        return cls()

    def refresh(self) -> None:
        pass


def asserted() -> None:
    found = C.at()
    assert found is not None
    found.refresh()


def matched() -> None:
    match C.at():
        case None:
            pass
        case found:
            found.refresh()
"""
FILES: Final = FrozenOrderedDict[str, str](((MODULE, SOURCE),))


def _sid(qualname: str) -> SymbolId:
    return symbol(f"{MODULE}::{qualname}")


@pytest.fixture(scope="module")
def indexed(tmp_path_factory: pytest.TempPathFactory) -> Librarian:
    root: Path = tmp_path_factory.mktemp("narrowed") / "package"
    python_package(root, FILES)
    found = Librarian.at(root, {})
    assert found is not None
    _ = found.build_index()
    _ = found.refresh()
    return found


NEEDS_INDEXER: Final = pytest.mark.skipif(
    which("npx") is None or which("uv") is None, reason="needs npx and uv"
)


@NEEDS_INDEXER
@pytest.mark.parametrize(
    ("caller", "called"), [("asserted", "C.refresh"), ("matched", "C.refresh")]
)
def test_a_call_on_a_typed_receiver_links_its_method(
    indexed: Librarian, caller: str, called: str
) -> None:
    assert _sid(called) in FrozenOrderedSet(
        edge.dst for edge in indexed.graph.edges_from(_sid(caller))
    )
