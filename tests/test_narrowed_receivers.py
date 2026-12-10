from typing import Final
lazy from pathlib import Path

import pytest
from ordered.types import FrozenOrderedSet

from librarian.core.symbols import SymbolId
from librarian.shell.application import Librarian
from tests.recorded import recorded_librarian
from tests.support import symbol

MODULE: Final = "src/pkg/__init__.py"


def _sid(qualname: str) -> SymbolId:
    return symbol(f"{MODULE}::{qualname}")


@pytest.fixture(scope="module")
def indexed(tmp_path_factory: pytest.TempPathFactory) -> Librarian:
    root: Path = tmp_path_factory.mktemp("narrowed") / "narrowed"
    return recorded_librarian("narrowed", root)


@pytest.mark.parametrize(
    ("caller", "called"), [("asserted", "C.refresh"), ("matched", "C.refresh")]
)
def test_a_call_on_a_typed_receiver_links_its_method(
    indexed: Librarian, caller: str, called: str
) -> None:
    assert _sid(called) in FrozenOrderedSet(
        edge.dst for edge in indexed.graph.edges_from(_sid(caller))
    )
