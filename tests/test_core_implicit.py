from typing import Final
lazy from collections.abc import Sequence

import pytest
from ordered.types import FrozenList, FrozenOrderedDict, FrozenOrderedSet

from librarian.core.implicit import (
    Construction,
    Conversion,
    ImplicitCall,
    Named,
    Rendering,
    TypedParameter,
    implicit_calls,
    typed_parameters,
)
from librarian.core.scip import (
    Classes,
    Occurrence,
    Sites,
    Target,
    implemented,
    parameter_classes,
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


def sites(callee: str, local: str = "", parameter: str = "") -> Sites:
    return Sites(
        FrozenOrderedDict({CALLEE: callee, LOCAL: "local 0"}),
        FrozenOrderedDict({"local 0": local}),
        FrozenOrderedDict({"local 0": parameter} if parameter else {}),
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


def test_a_parameter_receiver_has_its_declared_class() -> None:
    call = Conversion(Rendering.STR, Named(LOCAL))
    assert ids(call, sites(FUNCTION, parameter=CHILD)) == symbols(
        "a.py::Base.__repr__"
    )


def typed(source: bytes) -> FrozenList[TypedParameter]:
    return typed_parameters(repo_path("a.py"), source)


def test_an_annotated_parameter_is_typed_by_its_annotation_name() -> None:
    source = b'def f(a: C, b: m.D = 1, c: "E") -> None: pass\n'
    assert typed(source) == FrozenList((
        TypedParameter(span(1, 6, 7), span(1, 9, 10)),
        TypedParameter(span(1, 12, 13), span(1, 17, 18)),
        TypedParameter(span(1, 24, 25), span(1, 28, 29)),
    ))


@pytest.mark.parametrize(
    "parameters",
    [b"a", b"a=C()", b"*a: C", b"**a: C", b"a: C | None", b"a: list[C]"],
)
def test_a_parameter_without_one_class_name_is_untyped(
    parameters: bytes,
) -> None:
    assert typed(b"def f(" + parameters + b") -> None: pass\n") == FrozenList()


def test_the_first_parameter_of_a_method_is_typed_by_its_class() -> None:
    source = b"class C:\n    @property\n    def f(this, a): pass\n"
    assert typed(source) == FrozenList((
        TypedParameter(span(3, 10, 14), span(1, 6, 7)),
    ))


@pytest.mark.parametrize(
    "method",
    [
        b"    @staticmethod\n    def f(a): pass\n",
        b"    @classmethod\n    def f(cls): pass\n",
        b"    def __new__(cls): pass\n",
        b"    def __init_subclass__(cls): pass\n",
        b"    def f(*a): pass\n",
        b"    def f(): pass\n",
    ],
)
def test_a_parameter_python_binds_to_no_instance_is_untyped(
    method: bytes,
) -> None:
    assert typed(b"class C:\n" + method) == FrozenList()


def test_a_function_inside_a_method_binds_no_instance() -> None:
    source = b"class C:\n    def f(self):\n        def g(a): pass\n"
    assert typed(source) == FrozenList((
        TypedParameter(span(2, 10, 14), span(1, 6, 7)),
    ))


def test_only_python_types_parameters() -> None:
    assert typed_parameters(repo_path("a.rs"), b"fn f(a: C) {}\n") == (
        FrozenList()
    )


def occurrence_at(found: Span, symbol: str, roles: int) -> Occurrence:
    return Occurrence(symbol, roles, found.start, found.end)


PARAMETER: Final = span(2, 6, 7)
ANNOTATION: Final = span(2, 9, 13)
TYPED: Final = (TypedParameter(PARAMETER, ANNOTATION),)


def classes_of(parameter_roles: int, annotation: Occurrence) -> FrozenList[str]:
    occurrences = (
        occurrence_at(PARAMETER, "build().(a)", parameter_roles),
        annotation,
    )
    return FrozenList(
        f"{parameter} {cls}"
        for parameter, cls in parameter_classes(
            TYPED, occurrences, CLASSES
        ).items()
    )


@pytest.mark.parametrize(
    ("annotation", "classes"),
    [
        (occurrence_at(ANNOTATION, BASE, 0), (f"build().(a) {BASE}",)),
        (occurrence_at(ANNOTATION, BASE, 1), (f"build().(a) {BASE}",)),
        (occurrence_at(ANNOTATION, FUNCTION, 0), ()),
        (occurrence_at(ANNOTATION, "external/C#", 0), ()),
        (occurrence_at(LOCAL, BASE, 0), ()),
    ],
)
def test_a_typed_parameter_takes_the_class_scip_resolves_its_type_name_to(
    annotation: Occurrence, classes: Sequence[str]
) -> None:
    assert classes_of(1, annotation) == classes


def test_a_parameter_scip_does_not_define_is_untyped() -> None:
    assert classes_of(0, occurrence_at(ANNOTATION, BASE, 0)) == FrozenList()
