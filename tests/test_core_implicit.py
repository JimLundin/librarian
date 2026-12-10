from typing import Final

import pytest
from ordered.types import FrozenList, FrozenOrderedDict, FrozenOrderedSet

from librarian.core.implicit import (
    Construction,
    Conversion,
    ImplicitCall,
    Named,
    Rendering,
    implicit_calls,
)
from librarian.core.scip import (
    Classes,
    Sites,
    Target,
    implemented,
    qualified_class,
)
from librarian.core.symbols import Position, Span, SymbolId, SymbolKind
from tests.support import repo_path, symbol, symbols


def span(line: int, start: int, end: int) -> Span:
    return Span(Position(line, start), Position(line, end))


def conversions(source: bytes) -> FrozenList[ImplicitCall]:
    return FrozenList(
        call
        for call in implicit_calls(repo_path("a.py"), source)
        if isinstance(call, Conversion)
    )


def test_a_call_is_a_construction_at_its_callee_name() -> None:
    assert implicit_calls(repo_path("a.py"), b"C(1)\nm.D(2)\n") == FrozenList((
        Construction(span(1, 0, 1)),
        Construction(span(2, 2, 3)),
    ))


def test_str_and_repr_convert_their_one_argument() -> None:
    assert conversions(b"str(x)\nrepr(C())\n") == FrozenList((
        Conversion(Rendering.STR, Named(span(1, 4, 5))),
        Conversion(Rendering.REPR, Construction(span(2, 5, 6))),
    ))


@pytest.mark.parametrize(
    "source",
    [b"str(x, y)", b"str(*x)", b"str(x=1)", b"o.str(x)", b"str(o.x)", b"str()"],
)
def test_other_calls_named_str_convert_nothing(source: bytes) -> None:
    assert conversions(source) == FrozenList()


def test_an_interpolation_converts_by_its_conversion() -> None:
    source = b'f"{a} {b!s} {c!r} {d!a} {e=} {f:>3} {g.h}"\n'
    assert conversions(source) == FrozenList((
        Conversion(Rendering.STR, Named(span(1, 3, 4))),
        Conversion(Rendering.STR, Named(span(1, 7, 8))),
        Conversion(Rendering.REPR, Named(span(1, 13, 14))),
        Conversion(Rendering.REPR, Named(span(1, 19, 20))),
        Conversion(Rendering.REPR, Named(span(1, 25, 26))),
    ))


def test_only_python_records_implicit_calls() -> None:
    assert (
        implicit_calls(repo_path("a.rs"), b"fn f() { C(1); }\n") == FrozenList()
    )


PACKAGE: Final = "scip-python python pkg 0.1.0 "
BASE: Final = f"{PACKAGE}`src.pkg`/Base#"
CHILD: Final = f"{PACKAGE}`src.pkg`/Child#"
FUNCTION: Final = f"{PACKAGE}`src.pkg`/build()."
CALLEE: Final = span(9, 4, 9)
LOCAL: Final = span(9, 12, 15)


def target(name: str, kind: SymbolKind = SymbolKind.FUNCTION) -> Target:
    return Target(symbol(f"a.py::{name}"), kind, own=True)


CLASSES: Final = Classes(
    FrozenOrderedDict({
        BASE: target("Base", SymbolKind.CLASS),
        f"{BASE}__init__().": target("Base.__init__"),
        f"{BASE}__repr__().": target("Base.__repr__"),
        CHILD: target("Child", SymbolKind.CLASS),
        f"{CHILD}__post_init__().": target("Child.__post_init__"),
        FUNCTION: target("build"),
    }),
    FrozenOrderedDict({CHILD: FrozenOrderedSet((BASE,))}),
    FrozenOrderedDict({"src.pkg.Base": BASE, "src.pkg.Child": CHILD}),
)


def sites(callee: str, local: str = "") -> Sites:
    return Sites(
        FrozenOrderedDict({CALLEE: callee, LOCAL: "local 0"}),
        FrozenOrderedDict({"local 0": local}),
    )


def ids(call: ImplicitCall, found: Sites) -> FrozenList[SymbolId]:
    return FrozenList(each.id for each in implemented(call, found, CLASSES))


def test_a_construction_uses_init_and_post_init_through_the_bases() -> None:
    assert ids(Construction(CALLEE), sites(CHILD)) == symbols(
        "a.py::Base.__init__", "a.py::Child.__post_init__"
    )


def test_a_call_of_a_function_constructs_nothing() -> None:
    assert ids(Construction(CALLEE), sites(FUNCTION)) == FrozenList()


def test_str_falls_back_to_repr_on_the_receivers_type() -> None:
    call = Conversion(Rendering.STR, Named(LOCAL))
    assert ids(call, sites(FUNCTION, "src.pkg.Child")) == symbols(
        "a.py::Base.__repr__"
    )


def test_a_constructed_receiver_has_the_constructed_type() -> None:
    call = Conversion(Rendering.REPR, Construction(CALLEE))
    assert ids(call, sites(BASE)) == symbols("a.py::Base.__repr__")


@pytest.mark.parametrize("local", ["", "builtins.str", "Child"])
def test_a_receiver_without_a_known_type_uses_nothing(local: str) -> None:
    call = Conversion(Rendering.STR, Named(LOCAL))
    assert ids(call, sites(FUNCTION, local)) == FrozenList()


@pytest.mark.parametrize(
    ("symbol", "name"),
    [
        (BASE, "src.pkg.Base"),
        (f"{PACKAGE}pkg/Outer#Inner#", "pkg.Outer.Inner"),
        (FUNCTION, None),
        (f"{BASE}__init__().", None),
        ("rust-analyzer cargo a 0.1.0 b/C#", None),
    ],
)
def test_a_python_class_symbol_has_its_dotted_name(
    symbol: str, name: str | None
) -> None:
    assert qualified_class(symbol) == name
