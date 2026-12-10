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
from dataclasses import dataclass


class Plain:
    def __init__(self, n: int) -> None:
        self.n = n

    def __str__(self) -> str:
        return "p"

    def __repr__(self) -> str:
        return "r"

    @property
    def size(self) -> int:
        return self.n


@dataclass
class Data:
    n: int

    def __post_init__(self) -> None:
        self.n += 0


class Child(Plain):
    pass


class Shown:
    def __repr__(self) -> str:
        return "s"


def build() -> Plain:
    return Plain(1)


def make() -> Data:
    return Data(2)


def inherited() -> Child:
    return Child(3)


def show() -> str:
    found = build()
    return str(found)


def rep() -> str:
    found = build()
    return repr(found)


def fmt() -> str:
    found = build()
    return f"{found}"


def fmt_repr() -> str:
    found = build()
    return f"{found!r}"


def fallback() -> str:
    found = Shown()
    return str(found)


def constructed() -> str:
    return str(Plain(4))


def measure(p: Plain) -> int:
    return p.size
"""
FILES: Final = FrozenOrderedDict[str, str](((MODULE, SOURCE),))


def _sid(qualname: str) -> SymbolId:
    return symbol(f"{MODULE}::{qualname}")


@pytest.fixture(scope="module")
def indexed(tmp_path_factory: pytest.TempPathFactory) -> Librarian:
    root: Path = tmp_path_factory.mktemp("implicit") / "package"
    python_package(root, FILES)
    found = Librarian.at(root, {})
    assert found is not None
    _ = found.build_index()
    _ = found.refresh()
    return found


def _uses(found: Librarian, qualname: str) -> FrozenOrderedSet[SymbolId]:
    return FrozenOrderedSet(
        edge.dst for edge in found.graph.edges_from(_sid(qualname))
    )


NEEDS_INDEXER: Final = pytest.mark.skipif(
    which("npx") is None or which("uv") is None, reason="needs npx and uv"
)


@NEEDS_INDEXER
@pytest.mark.parametrize(
    ("caller", "implicit"),
    [
        ("build", "Plain.__init__"),
        ("make", "Data.__post_init__"),
        ("inherited", "Plain.__init__"),
        ("show", "Plain.__str__"),
        ("rep", "Plain.__repr__"),
        ("fmt", "Plain.__str__"),
        ("fmt_repr", "Plain.__repr__"),
        ("fallback", "Shown.__repr__"),
        ("constructed", "Plain.__str__"),
        ("measure", "Plain.size"),
    ],
)
def test_an_implicit_call_links_its_caller_to_the_implementation(
    indexed: Librarian, caller: str, implicit: str
) -> None:
    assert _sid(implicit) in _uses(indexed, caller)


@NEEDS_INDEXER
def test_a_conversion_links_only_the_dunder_python_calls(
    indexed: Librarian,
) -> None:
    assert _sid("Plain.__repr__") not in _uses(indexed, "show")
