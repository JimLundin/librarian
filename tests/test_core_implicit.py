from re import finditer
from typing import Final
lazy from collections.abc import Sequence

import pytest
from ordered.types import FrozenList, FrozenOrderedDict, FrozenOrderedSet
from pydantic import TypeAdapter

from librarian.core.implicit import (
    NO_DISPATCH,
    Access,
    Construction,
    Conversion,
    Declared,
    DeclaredType,
    Dispatch,
    Element,
    Elements,
    ImplicitCall,
    Iteration,
    Named,
    Rendering,
    TypeAlias,
    TypeRef,
    dispatch,
    implicit_calls,
)
from librarian.core.scip import (
    Classes,
    Document,
    Names,
    Occurrence,
    Resolved,
    Target,
    Types,
    declared_types,
    dispatched,
    implemented,
    module_name,
    names_of,
    of_refs,
    qualified_class,
)
from librarian.core.symbols import Position, Span, SymbolId
from tests.support import class_named, function_named, repo_path, symbols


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
    [
        b"str(x, y)",
        b"str(*x)",
        b"str(x=1)",
        b"o.str(x)",
        b"str(o[x])",
        b"str()",
    ],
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
        Conversion(Rendering.STR, Named(span(1, 39, 40))),
    ))


def test_an_attribute_receiver_is_named_by_its_attribute() -> None:
    assert conversions(b"str(o.x)\nrepr(a.b.c)\n") == FrozenList((
        Conversion(Rendering.STR, Named(span(1, 6, 7))),
        Conversion(Rendering.REPR, Named(span(2, 9, 10))),
    ))


def test_raising_a_name_constructs_it_and_its_cause() -> None:
    source = b"raise C\nraise m.D from E\nraise\nraise F from None\n"
    assert implicit_calls(repo_path("a.py"), source) == FrozenList((
        Construction(span(1, 6, 7)),
        Construction(span(2, 8, 9)),
        Construction(span(2, 15, 16)),
        Construction(span(4, 6, 7)),
    ))


def test_raising_a_call_constructs_only_its_callee() -> None:
    assert implicit_calls(repo_path("a.py"), b"raise C()\n") == FrozenList((
        Construction(span(1, 6, 7)),
    ))


def test_only_python_records_implicit_calls() -> None:
    assert (
        implicit_calls(repo_path("a.rs"), b"fn f() { C(1); }\n") == FrozenList()
    )


PACKAGE: Final = "scip-python python pkg 0.1.0 "
SOURCE_MODULE: Final = f"{PACKAGE}`src.pkg`/"
BASE: Final = f"{SOURCE_MODULE}Base#"
CHILD: Final = f"{SOURCE_MODULE}Child#"
LABEL: Final = f"{SOURCE_MODULE}Label#"
NOTE: Final = f"{SOURCE_MODULE}Note#"
FUNCTION: Final = f"{SOURCE_MODULE}build()."
CALLEE: Final = span(9, 4, 9)
LOCAL: Final = span(9, 12, 15)


def target(name: str) -> Target:
    return Target(function_named(f"a.py::{name}"), own=True)


def class_target(name: str) -> Target:
    return Target(class_named(f"a.py::{name}"), own=True)


CLASSES: Final = Classes(
    FrozenOrderedDict({
        BASE: class_target("Base"),
        f"{BASE}__init__().": target("Base.__init__"),
        f"{BASE}__repr__().": target("Base.__repr__"),
        CHILD: class_target("Child"),
        f"{CHILD}__post_init__().": target("Child.__post_init__"),
        LABEL: class_target("Label"),
        f"{LABEL}__str__().": target("Label.__str__"),
        NOTE: class_target("Note"),
        f"{NOTE}__str__().": target("Note.__str__"),
        f"{NOTE}__repr__().": target("Note.__repr__"),
        FUNCTION: target("build"),
    }),
    FrozenOrderedDict({CHILD: FrozenOrderedSet((BASE,))}),
)
NO_TYPES: Final = Types(
    FrozenOrderedDict(), FrozenOrderedDict(), FrozenOrderedDict()
)


def resolved(*members: str) -> Resolved:
    return of_refs(*members)


def declared_as(*members: str) -> Types:
    return Types(
        FrozenOrderedDict({"local 0": resolved(*members)}),
        FrozenOrderedDict(),
        FrozenOrderedDict(),
    )


def ids(
    call: ImplicitCall, callee: str, types: Types = NO_TYPES
) -> FrozenList[SymbolId]:
    names = Names(
        FrozenOrderedDict(),
        FrozenOrderedDict({CALLEE: callee, LOCAL: "local 0"}),
    )
    return FrozenList(
        each.id for each in implemented(call, names, types, CLASSES)
    )


def test_a_construction_uses_init_and_post_init_through_the_bases() -> None:
    assert ids(Construction(CALLEE), CHILD) == symbols(
        "a.py::Base.__init__", "a.py::Child.__post_init__"
    )


def test_a_call_of_a_function_constructs_nothing() -> None:
    assert ids(Construction(CALLEE), FUNCTION) == FrozenList()


def test_str_falls_back_to_repr_on_the_declared_class() -> None:
    call = Conversion(Rendering.STR, Named(LOCAL))
    assert ids(call, FUNCTION, declared_as(CHILD)) == symbols(
        "a.py::Base.__repr__"
    )


def test_a_constructed_receiver_has_the_constructed_class() -> None:
    call = Conversion(Rendering.REPR, Construction(CALLEE))
    assert ids(call, BASE) == symbols("a.py::Base.__repr__")


def test_a_called_receiver_has_the_classes_its_callee_returns() -> None:
    types = Types(
        FrozenOrderedDict(),
        FrozenOrderedDict(),
        FrozenOrderedDict({FUNCTION: resolved(LABEL, NOTE)}),
    )
    call = Conversion(Rendering.STR, Construction(CALLEE))
    assert ids(call, FUNCTION, types) == symbols(
        "a.py::Label.__str__", "a.py::Note.__str__"
    )


def test_a_converter_in_annotated_metadata_renders_the_annotated_type() -> None:
    source = (
        b"type W = Annotated[S, Serializer(str)]\nx: Annotated[S, str(y)]\n"
    )
    assert conversions(source) == FrozenList((
        Conversion(Rendering.STR, Construction(span(1, 19, 20))),
        Conversion(Rendering.STR, Named(span(2, 20, 21))),
    ))


def test_str_of_a_union_links_every_members_str() -> None:
    call = Conversion(Rendering.STR, Named(LOCAL))
    assert ids(call, FUNCTION, declared_as(LABEL, NOTE)) == symbols(
        "a.py::Label.__str__", "a.py::Note.__str__"
    )


@pytest.mark.parametrize(
    "types", [NO_TYPES, declared_as(), declared_as(FUNCTION, "src.pkg.Other")]
)
def test_a_receiver_without_a_declared_class_uses_nothing(types: Types) -> None:
    call = Conversion(Rendering.STR, Named(LOCAL))
    assert ids(call, FUNCTION, types) == FrozenList()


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


def dispatch_of(source: bytes) -> Dispatch:
    return dispatch(repo_path("a.py"), source)


def naming(*members: TypeRef) -> DeclaredType:
    return DeclaredType(FrozenList(members), FrozenList(), FrozenList())


def holding(*elements: Elements) -> DeclaredType:
    return DeclaredType(FrozenList(), FrozenList(elements), FrozenList())


def returned_by(*calls: Span) -> DeclaredType:
    return DeclaredType(
        FrozenList(), FrozenList(), FrozenList(map(Construction, calls))
    )


def declared_at(name: Span, *members: TypeRef) -> Declared:
    return Declared(name, naming(*members))


def shown(declared: DeclaredType) -> str:
    return " | ".join((
        *(ref.text for ref in declared.members),
        *(
            f"{each.form.text}[{', '.join(filter(None, map(shown, each.arguments)))}]"
            for each in declared.elements
        ),
    ))


def test_an_annotated_parameter_declares_its_annotation() -> None:
    source = b'def f(a: C, b: m.D = 1, c: "E") -> None: pass\n'
    assert dispatch_of(source).declared == FrozenList((
        declared_at(span(1, 6, 7), TypeRef(span(1, 9, 10), "C")),
        declared_at(span(1, 12, 13), TypeRef(span(1, 17, 18), "D")),
        declared_at(span(1, 24, 25), TypeRef(span(1, 28, 29), "E")),
    ))


@pytest.mark.parametrize(
    "parameters", [b"a", b"a=C()", b"*a: C", b"**a: C", b"a: None"]
)
def test_a_parameter_without_a_declared_type_declares_nothing(
    parameters: bytes,
) -> None:
    source = b"def f(" + parameters + b") -> None: pass\n"
    assert dispatch_of(source).declared == FrozenList()


def test_the_first_parameter_of_a_method_is_declared_its_class() -> None:
    source = b"class C:\n    @property\n    def f(this, a): pass\n"
    assert dispatch_of(source).declared == FrozenList((
        declared_at(span(3, 10, 14), TypeRef(span(1, 6, 7), "C")),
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
def test_a_parameter_python_binds_to_no_instance_declares_nothing(
    method: bytes,
) -> None:
    assert dispatch_of(b"class C:\n" + method).declared == FrozenList()


def test_a_function_inside_a_method_binds_no_instance() -> None:
    source = b"class C:\n    def f(self):\n        def g(a): pass\n"
    assert dispatch_of(source).declared == FrozenList((
        declared_at(span(2, 10, 14), TypeRef(span(1, 6, 7), "C")),
    ))


def test_an_annotated_assignment_declares_its_annotation() -> None:
    source = (
        b"class C:\n    x: D\n    y: m.E = 1\nz.w: F = 2\nv: list[G] = []\n"
    )
    assert dispatch_of(source).declared == FrozenList((
        declared_at(span(2, 4, 5), TypeRef(span(2, 7, 8), "D")),
        declared_at(span(3, 4, 5), TypeRef(span(3, 9, 10), "E")),
        declared_at(span(4, 2, 3), TypeRef(span(4, 5, 6), "F")),
        Declared(
            span(5, 0, 1),
            holding(
                Elements(
                    TypeRef(span(5, 3, 7), "list"),
                    FrozenList((naming(TypeRef(span(5, 8, 9), "G")),)),
                )
            ),
        ),
    ))


def test_an_unannotated_assignment_declares_the_call_it_assigns() -> None:
    source = (
        b"a = f()\nb: Final = m.g(1)\nc: Final[C] = f()\nd: D = f()\n"
        b"e = h\ng: Final = 1\nk = f().x\n"
    )
    assert dispatch_of(source).declared == FrozenList((
        Declared(span(1, 0, 1), returned_by(span(1, 4, 5))),
        Declared(span(2, 0, 1), returned_by(span(2, 13, 14))),
        declared_at(span(3, 0, 1), TypeRef(span(3, 9, 10), "C")),
        declared_at(span(4, 0, 1), TypeRef(span(4, 3, 4), "D")),
    ))


def test_a_function_declares_its_return_annotation() -> None:
    source = b"def f() -> C: pass\ndef g(): pass\ndef h() -> A | None: pass\n"
    assert dispatch_of(source).returns == FrozenList((
        declared_at(span(1, 4, 5), TypeRef(span(1, 11, 12), "C")),
        declared_at(span(3, 4, 5), TypeRef(span(3, 11, 12), "A")),
    ))


def test_a_property_declares_its_return_annotation() -> None:
    source = (
        b"class C:\n    @property\n    def p(self) -> D: pass\n"
        b"    def q(self) -> E: pass\n"
    )
    assert dispatch_of(source).declared == FrozenList((
        declared_at(span(3, 10, 14), TypeRef(span(1, 6, 7), "C")),
        declared_at(span(3, 8, 9), TypeRef(span(3, 19, 20), "D")),
        declared_at(span(4, 10, 14), TypeRef(span(1, 6, 7), "C")),
    ))


@pytest.mark.parametrize(
    ("annotation", "declared"),
    [
        (b"A | B | None", "A | B"),
        (b"None | A", "A"),
        (b"typing.Optional[A]", "A"),
        (b"Union[A, m.B]", "A | B"),
        (b"Annotated[A | B, F()]", "A | B"),
        (b"Sequence[A]", "Sequence[A]"),
        (b"tuple[A, ...]", "tuple[A]"),
        (b"FrozenList[A | B] | None", "FrozenList[A | B]"),
        (b"Optional[list[A]]", "list[A]"),
        (b"Annotated[Sequence[A], F()]", "Sequence[A]"),
        (b"A | dict[B, C]", "A | dict[B, C]"),
        (b"list[list[A]]", "list[list[A]]"),
    ],
)
def test_an_annotation_declares_its_union_members_and_element_types(
    annotation: bytes, declared: str
) -> None:
    found = dispatch_of(b"x: " + annotation + b" = f()\n").declared
    assert FrozenList(shown(each.declared) for each in found) == (
        FrozenList((declared,))
    )


@pytest.mark.parametrize("annotation", [b"A & B", b"None"])
def test_an_annotation_of_no_type_declares_nothing(annotation: bytes) -> None:
    source = b"x: " + annotation + b" = f()\n"
    assert dispatch_of(source).declared == FrozenList()


def test_an_attribute_is_declared_at_its_name() -> None:
    source = (
        b"class H:\n    item: A | B\n    def g(self):\n        self.n: A = 1\n"
    )
    assert FrozenList(
        each.name for each in dispatch_of(source).declared
    ) == FrozenList((span(2, 4, 8), span(3, 10, 14), span(4, 13, 14)))


def test_a_type_alias_declares_its_parameters_members_and_element_types() -> (
    None
):
    source = b"type E = A | B\ntype G[T] = list[T]\ntype N = list[A]\n"
    assert FrozenList(
        (alias.alias, shown(alias.aliased), alias.parameters)
        for alias in dispatch_of(source).aliases
    ) == FrozenList((
        (TypeRef(span(1, 5, 6), "E"), "A | B", FrozenList()),
        (TypeRef(span(2, 5, 6), "G"), "list[T]", FrozenList(("T",))),
        (TypeRef(span(3, 5, 6), "N"), "list[A]", FrozenList()),
    ))


def test_an_iteration_pairs_its_variable_with_its_iterable() -> None:
    source = (
        b"[str(e) for e in items]\n{x for x in self.held}\n"
        b"for y in ys: pass\n[a for a, b in pairs]\n[c for c in f()]\n"
    )
    assert dispatch_of(source).iterations == FrozenList((
        Iteration(span(1, 12, 13), Element(Named(span(1, 17, 22)))),
        Iteration(span(2, 7, 8), Element(Named(span(2, 17, 21)))),
        Iteration(span(3, 4, 5), Element(Named(span(3, 9, 11)))),
        Iteration(span(5, 7, 8), Element(Construction(span(5, 12, 13)))),
    ))


def test_an_access_pairs_the_receiver_name_with_the_member() -> None:
    assert dispatch_of(b"self.item.run()\nf().x\n").accesses == FrozenList((
        Access(span(1, 5, 9), span(1, 10, 13)),
        Access(span(1, 0, 4), span(1, 5, 9)),
    ))


def test_only_python_records_dispatch() -> None:
    assert dispatch(repo_path("a.rs"), b"fn f(a: A) {}\n") == NO_DISPATCH


RUNNER: Final = f"{SOURCE_MODULE}Runner#"
HOOK: Final = f"{SOURCE_MODULE}Hook#"
GATE: Final = f"{SOURCE_MODULE}Gate#"
QUIET: Final = f"{SOURCE_MODULE}Quiet#"
SEQUENCE: Final = "scip-python python python-stdlib 3.12 typing/Sequence#"
UNION_CLASSES: Final = Classes(
    FrozenOrderedDict({
        RUNNER: class_target("Runner"),
        f"{RUNNER}run().": target("Runner.run"),
        HOOK: class_target("Hook"),
        f"{HOOK}run().": target("Hook.run"),
        GATE: class_target("Gate"),
        f"{GATE}name().": target("Gate.name"),
        QUIET: class_target("Quiet"),
        FUNCTION: target("build"),
    }),
    FrozenOrderedDict({GATE: FrozenOrderedSet((RUNNER,))}),
)


def dispatched_ids(
    member: str, receivers: Sequence[str]
) -> FrozenList[SymbolId]:
    return FrozenList(
        found.id
        for found in dispatched(
            member, FrozenOrderedSet(receivers), UNION_CLASSES
        )
    )


def test_an_access_links_the_method_on_every_member_that_has_it() -> None:
    assert dispatched_ids(f"{HOOK}run().", (HOOK, GATE, QUIET)) == symbols(
        "a.py::Hook.run", "a.py::Runner.run"
    )


def test_an_access_links_a_property_where_a_member_declares_a_field() -> None:
    assert dispatched_ids(f"{HOOK}name.", (HOOK, GATE)) == symbols(
        "a.py::Gate.name"
    )


@pytest.mark.parametrize("member", ["", "local 3", HOOK, FUNCTION])
def test_an_access_of_no_class_member_links_nothing(member: str) -> None:
    assert dispatched_ids(member, (HOOK, GATE)) == FrozenList()


def test_an_alias_expands_to_the_classes_it_names() -> None:
    types = Types(
        FrozenOrderedDict(),
        FrozenOrderedDict({
            "src.pkg.Site": resolved(GATE, "src.pkg.Inner"),
            "src.pkg.Inner": resolved(QUIET, "src.pkg.Site"),
        }),
        FrozenOrderedDict(),
    )
    assert types.classes(
        of_refs(HOOK, "src.pkg.Site", FUNCTION, "src.pkg.Other"), UNION_CLASSES
    ) == FrozenOrderedSet((HOOK, GATE, QUIET))


@pytest.mark.parametrize(
    ("symbol", "classes"),
    [("f().(x)", (HOOK, GATE, QUIET)), ("f().(y)", ()), ("local 0", ())],
)
def test_a_receiver_takes_the_classes_its_declared_type_names(
    symbol: str, classes: Sequence[str]
) -> None:
    types = Types(
        FrozenOrderedDict({
            "f().(x)": resolved(HOOK, "src.pkg.Site"),
            "f().(y)": resolved(FUNCTION),
        }),
        FrozenOrderedDict({"src.pkg.Site": resolved(GATE, QUIET)}),
        FrozenOrderedDict(),
    )
    assert types.classes_of(symbol, UNION_CLASSES) == FrozenOrderedSet(classes)


def occurrence_at(found: Span, symbol: str, roles: int) -> Occurrence:
    return Occurrence(symbol, roles, found.start, found.end)


def document_of(path: str, *occurrences: Occurrence) -> Document:
    return Document(path, FrozenList(occurrences), FrozenList())


def types_of(
    found: Dispatch, occurrences: Sequence[Occurrence], classes: Classes
) -> Types:
    return declared_types(
        ((found, names_of(document_of("a.py", *occurrences))),), classes
    )


def declaring(*declared: Declared) -> Dispatch:
    return Dispatch(
        FrozenList(declared),
        FrozenList(),
        FrozenList(),
        FrozenList(),
        FrozenList(),
    )


PARAMETER: Final = span(2, 6, 7)
ANNOTATION: Final = span(2, 9, 13)


def classes_of(parameter_roles: int, annotation: Occurrence) -> FrozenList[str]:
    occurrences = (
        occurrence_at(PARAMETER, "build().(a)", parameter_roles),
        annotation,
    )
    found = declaring(declared_at(PARAMETER, TypeRef(ANNOTATION, "Base")))
    return FrozenList(
        types_of(found, occurrences, CLASSES).classes_of("build().(a)", CLASSES)
    )


@pytest.mark.parametrize(
    ("annotation", "classes"),
    [
        (occurrence_at(ANNOTATION, BASE, 0), (BASE,)),
        (occurrence_at(ANNOTATION, BASE, 1), (BASE,)),
        (occurrence_at(ANNOTATION, FUNCTION, 0), ()),
        (occurrence_at(ANNOTATION, "external/C#", 0), ()),
        (occurrence_at(LOCAL, BASE, 0), ()),
    ],
)
def test_a_declared_name_takes_the_class_scip_resolves_its_type_to(
    annotation: Occurrence, classes: Sequence[str]
) -> None:
    assert classes_of(1, annotation) == classes


def test_a_name_scip_does_not_define_is_undeclared() -> None:
    assert classes_of(0, occurrence_at(ANNOTATION, BASE, 0)) == FrozenList()


def test_declared_types_resolve_names_through_scip() -> None:
    declared = declared_at(
        span(3, 6, 7),
        TypeRef(span(3, 9, 13), "Hook"),
        TypeRef(span(3, 16, 20), "Site"),
        TypeRef(span(3, 23, 26), "int"),
    )
    alias = TypeAlias(
        TypeRef(span(1, 5, 9), "Site"),
        naming(TypeRef(span(1, 12, 16), "Gate")),
        FrozenList(),
    )
    occurrences = FrozenList((
        occurrence_at(span(1, 5, 9), SOURCE_MODULE, 1),
        occurrence_at(span(1, 12, 16), GATE, 0),
        occurrence_at(span(3, 6, 7), "f().(x)", 1),
        occurrence_at(span(3, 9, 13), HOOK, 0),
        occurrence_at(span(3, 16, 20), SOURCE_MODULE, 0),
        occurrence_at(span(3, 23, 26), "builtins/int#", 0),
    ))
    found = Dispatch(
        FrozenList((declared,)),
        FrozenList(),
        FrozenList((alias,)),
        FrozenList(),
        FrozenList(),
    )
    assert types_of(found, occurrences, UNION_CLASSES) == Types(
        FrozenOrderedDict({"f().(x)": resolved(HOOK, "src.pkg.Site")}),
        FrozenOrderedDict({"src.pkg.Site": resolved(GATE)}),
        FrozenOrderedDict(),
    )


ITEMS: Final = span(1, 6, 11)
FORM: Final = span(1, 13, 21)
ELEMENT: Final = span(1, 22, 26)
ALIAS: Final = span(2, 5, 10)
VARIABLE: Final = span(3, 12, 16)
ITERABLE: Final = span(3, 20, 25)


def iterated(declared: DeclaredType, form: str) -> FrozenOrderedSet[str]:
    found = Dispatch(
        FrozenList((Declared(ITEMS, declared),)),
        FrozenList(),
        FrozenList((
            TypeAlias(
                TypeRef(ALIAS, "Hooks"),
                holding(
                    Elements(
                        TypeRef(FORM, "Sequence"),
                        FrozenList((naming(TypeRef(ELEMENT, "Hook")),)),
                    )
                ),
                FrozenList(),
            ),
        )),
        FrozenList((Iteration(VARIABLE, Element(Named(ITERABLE))),)),
        FrozenList(),
    )
    occurrences = (
        occurrence_at(ITEMS, "f().(items)", 1),
        occurrence_at(FORM, form, 0),
        occurrence_at(ELEMENT, HOOK, 0),
        occurrence_at(ALIAS, SOURCE_MODULE, 1),
        occurrence_at(VARIABLE, "local 0", 1),
        occurrence_at(ITERABLE, "f().(items)", 0),
    )
    types = types_of(found, occurrences, UNION_CLASSES)
    return types.classes_of("local 0 a.py", UNION_CLASSES)


def test_a_local_name_takes_the_type_declared_in_its_own_file() -> None:
    found = declaring(Declared(ITEMS, naming(TypeRef(ELEMENT, "T"))))
    files = FrozenList(
        names_of(
            document_of(
                path,
                occurrence_at(ITEMS, "local 0", 1),
                occurrence_at(ELEMENT, declared, 0),
                occurrence_at(ITERABLE, "local 0", 0),
            )
        )
        for path, declared in (("a.py", HOOK), ("b.py", GATE))
    )
    types = declared_types(
        FrozenList((found, names) for names in files), UNION_CLASSES
    )
    assert FrozenList(
        types.classes_of(names.symbol_at(ITERABLE), UNION_CLASSES)
        for names in files
    ) == FrozenList((FrozenOrderedSet((HOOK,)), FrozenOrderedSet((GATE,))))


SEQUENCE_OF_HOOKS: Final = holding(
    Elements(
        TypeRef(FORM, "Sequence"),
        FrozenList((naming(TypeRef(ELEMENT, "Hook")),)),
    )
)


@pytest.mark.parametrize(
    "declared", [SEQUENCE_OF_HOOKS, naming(TypeRef(ALIAS, "Hooks"))]
)
def test_a_variable_takes_the_element_type_its_iterable_declares(
    declared: DeclaredType,
) -> None:
    assert iterated(declared, SEQUENCE) == FrozenOrderedSet((HOOK,))


def test_a_variable_over_a_call_takes_the_element_type_it_returns() -> None:
    found = Dispatch(
        FrozenList(),
        FrozenList((Declared(ITEMS, SEQUENCE_OF_HOOKS),)),
        FrozenList(),
        FrozenList((Iteration(VARIABLE, Element(Construction(ITERABLE))),)),
        FrozenList(),
    )
    occurrences = (
        occurrence_at(ITEMS, FUNCTION, 1),
        occurrence_at(FORM, SEQUENCE, 0),
        occurrence_at(ELEMENT, HOOK, 0),
        occurrence_at(VARIABLE, "local 0", 1),
        occurrence_at(ITERABLE, FUNCTION, 0),
    )
    types = types_of(found, occurrences, UNION_CLASSES)
    assert types.classes_of("local 0 a.py", UNION_CLASSES) == (
        FrozenOrderedSet((HOOK,))
    )


@pytest.mark.parametrize(
    ("declared", "form"),
    [
        (SEQUENCE_OF_HOOKS, GATE),
        (SEQUENCE_OF_HOOKS, ""),
        (naming(TypeRef(ELEMENT, "Hook")), SEQUENCE),
    ],
)
def test_a_variable_over_no_declared_element_type_is_undeclared(
    declared: DeclaredType, form: str
) -> None:
    assert iterated(declared, form) == FrozenOrderedSet()


@pytest.mark.parametrize(
    ("symbol", "name"),
    [
        (SOURCE_MODULE, "src.pkg"),
        (f"{PACKAGE}pkg/", "pkg"),
        (f"{SOURCE_MODULE}__init__:", None),
        (BASE, None),
        ("rust-analyzer cargo a 0.1.0 b/", None),
    ],
)
def test_a_python_module_symbol_has_its_dotted_name(
    symbol: str, name: str | None
) -> None:
    assert module_name(symbol) == name


CALL: Final = span(1, 4, 9)
RETURN: Final = span(2, 11, 15)
BOUND: Final = span(1, 0, 1)
BUILD: Final = span(2, 4, 9)


def assigned(callee: str, returned: str) -> FrozenOrderedSet[str]:
    found = Dispatch(
        FrozenList((Declared(BOUND, returned_by(CALL)),)),
        FrozenList((declared_at(BUILD, TypeRef(RETURN, "Hook")),)),
        FrozenList(),
        FrozenList(),
        FrozenList(),
    )
    occurrences = (
        occurrence_at(BOUND, "local 0", 1),
        occurrence_at(CALL, callee, 0),
        occurrence_at(BUILD, FUNCTION, 1),
        occurrence_at(RETURN, returned, 0),
    )
    types = types_of(found, occurrences, UNION_CLASSES)
    return types.classes_of("local 0 a.py", UNION_CLASSES)


@pytest.mark.parametrize(
    ("callee", "returned", "classes"),
    [
        (FUNCTION, HOOK, (HOOK,)),
        (GATE, HOOK, (GATE,)),
        (FUNCTION, "build().[T]", ()),
        (f"{SOURCE_MODULE}other().", HOOK, ()),
        ("", HOOK, ()),
    ],
)
def test_a_name_assigned_a_call_takes_the_type_the_callee_declares(
    callee: str, returned: str, classes: Sequence[str]
) -> None:
    assert assigned(callee, returned) == FrozenOrderedSet(classes)


GENERIC_ALIASES: Final = (
    b"type Held[T] = Sequence[T]\n"
    b"type Keyed[T] = Mapping[str, T]\n"
    b"def f(items: Held[Hook], keyed: Keyed[Hook]):\n"
    b"    return [str(x) for x in items], [str(y) for y in keyed]\n"
)
MAPPING: Final = "scip-python python python-stdlib 3.12 typing/Mapping#"


def generic_iteration(variable: Span) -> FrozenOrderedSet[str]:
    occurrences = (
        occurrence_at(span(1, 5, 9), SOURCE_MODULE, 1),
        occurrence_at(span(1, 15, 23), SEQUENCE, 0),
        occurrence_at(span(2, 5, 10), SOURCE_MODULE, 1),
        occurrence_at(span(2, 16, 23), MAPPING, 0),
        occurrence_at(span(3, 6, 11), "f().(items)", 1),
        occurrence_at(span(3, 13, 17), SOURCE_MODULE, 0),
        occurrence_at(span(3, 18, 22), HOOK, 0),
        occurrence_at(span(3, 25, 30), "f().(keyed)", 1),
        occurrence_at(span(3, 32, 37), SOURCE_MODULE, 0),
        occurrence_at(span(3, 38, 42), HOOK, 0),
        occurrence_at(span(4, 23, 24), "local 0", 1),
        occurrence_at(span(4, 28, 33), "f().(items)", 0),
        occurrence_at(span(4, 48, 49), "local 1", 1),
        occurrence_at(span(4, 53, 58), "f().(keyed)", 0),
    )
    names = names_of(document_of("a.py", *occurrences))
    types = types_of(dispatch_of(GENERIC_ALIASES), occurrences, UNION_CLASSES)
    return types.classes_of(names.defined.get(variable, ""), UNION_CLASSES)


def test_a_variable_over_a_generic_alias_takes_the_element_it_holds() -> None:
    assert generic_iteration(span(4, 23, 24)) == FrozenOrderedSet((HOOK,))


def test_a_generic_alias_that_holds_another_type_declares_no_element() -> None:
    assert generic_iteration(span(4, 48, 49)) == FrozenOrderedSet()


CONTAINERS: Final = (
    b"def make(h: Hook) -> Quiet: ...\n"
    b"def f(m: Mapping[Gate, Hook], n: Mapping[Gate, Sequence[Hook]],"
    b" hooks: list[Hook]):\n"
    b"    [str(a) for a in n.get(k, d)]\n"
    b"    [str(b) for b in m.values()]\n"
    b"    [str(c) for c in m.keys()]\n"
    b"    [str(e) for e in sorted(hooks)]\n"
    b"    g = next(filter(None, map(make, hooks)), None)\n"
    b"    v = m.get(k)\n"
)
CONTAINER_SYMBOLS: Final = FrozenOrderedDict({
    "make": FUNCTION,
    "Hook": HOOK,
    "Quiet": QUIET,
    "Gate": GATE,
    "Mapping": MAPPING,
    "Sequence": SEQUENCE,
    "list": "scip-python python python-stdlib 3.12 builtins/list#",
    "m": "f().(m)",
    "n": "f().(n)",
    "hooks": "f().(hooks)",
    "h": "make().(h)",
    **{name: f"f().({name})" for name in "abcegv"},
})
DEFINED: Final = FrozenOrderedSet(("make", "h", "m", "n", "hooks", "g", "v"))


def container_words() -> FrozenList[tuple[Span, str, bool]]:
    return FrozenList(
        (
            span(line, word.start(), word.end()),
            word.group(),
            row[: word.start()].endswith("for "),
        )
        for line, row in enumerate(CONTAINERS.decode().splitlines(), start=1)
        for word in finditer(r"[A-Za-z_]\w*", row)
        if word.group() in CONTAINER_SYMBOLS
    )


def container_occurrences() -> FrozenList[Occurrence]:
    words = container_words()
    first = FrozenOrderedDict((name, at) for at, name, _ in reversed(words))
    return FrozenList(
        occurrence_at(
            at,
            CONTAINER_SYMBOLS.get(name, ""),
            int(looped or (name in DEFINED and first.get(name) == at)),
        )
        for at, name, looped in words
    )


@pytest.mark.parametrize(
    ("variable", "classes"),
    [
        ("a", (HOOK,)),
        ("b", (HOOK,)),
        ("c", (GATE,)),
        ("e", (HOOK,)),
        ("g", (QUIET,)),
        ("v", (HOOK,)),
    ],
)
def test_a_container_builtin_or_mapping_method_yields_its_declared_part(
    variable: str, classes: Sequence[str]
) -> None:
    types = types_of(
        dispatch_of(CONTAINERS), container_occurrences(), UNION_CLASSES
    )
    assert types.classes_of(f"f().({variable})", UNION_CLASSES) == (
        FrozenOrderedSet(classes)
    )


def test_a_dispatch_reads_back_as_it_was_written() -> None:
    found = dispatch_of(CONTAINERS)
    adapter = TypeAdapter(Dispatch)
    assert adapter.validate_json(adapter.dump_json(found)) == found
