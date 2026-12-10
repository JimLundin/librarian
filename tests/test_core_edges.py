import pytest
from ordered.types import FrozenList, FrozenOrderedDict, FrozenOrderedSet

from librarian.core.edges import CONTRACT_KINDS, Edge, EdgeKind, of_kinds
from librarian.core.grouping import group
from librarian.core.languages import (
    PYTHON,
    RUST,
    TSX,
    TYPESCRIPT,
    LanguageSpec,
    parse,
    spec_for,
    text,
)
from tests.support import repo_path, symbol


def test_each_edge_kind_reads_as_a_phrase() -> None:
    assert [kind.phrase for kind in EdgeKind] == [
        "calls it",
        "uses its type",
        "uses its fields",
        "imports it",
        "implements it",
        "refers to it",
    ]


def test_every_kind_but_import_is_a_contract() -> None:
    assert (
        FrozenList((
            EdgeKind.CALL,
            EdgeKind.TYPE,
            EdgeKind.MEMBER,
            EdgeKind.IMPLEMENTS,
            EdgeKind.REF,
        ))
        == CONTRACT_KINDS
    )


def test_edges_of_kinds_filter_and_sort_by_source_target_and_kind() -> None:
    a, b = repo_path("a.py"), repo_path("b.py")
    late = Edge(symbol("b.py::b"), symbol("b.py::x"), EdgeKind.CALL, b)
    typed = Edge(symbol("a.py::a"), symbol("b.py::y"), EdgeKind.TYPE, a)
    called = Edge(symbol("a.py::a"), symbol("b.py::y"), EdgeKind.CALL, a)
    imported = Edge(symbol("a.py::a"), symbol("b.py::x"), EdgeKind.IMPORT, a)
    edges = (late, typed, called, imported)
    assert of_kinds(edges, None) == FrozenList((imported, called, typed, late))
    assert of_kinds(edges, (EdgeKind.CALL,)) == FrozenList((called, late))
    assert of_kinds(edges, ()) == FrozenList()


def test_group_keeps_first_seen_order_and_drops_repeats() -> None:
    pairs = (("b", 1), ("a", 2), ("b", 3), ("b", 1))
    assert group(pairs) == FrozenOrderedDict({
        "b": FrozenOrderedSet((1, 3)),
        "a": FrozenOrderedSet((2,)),
    })


def test_a_path_picks_the_language_of_its_suffix() -> None:
    assert spec_for("a/b.py") is PYTHON
    assert spec_for("b.pyi") is PYTHON
    assert spec_for("b.ts") is TYPESCRIPT
    assert spec_for("b.jsx") is TSX
    assert spec_for("b.rs") is RUST
    assert spec_for("Cargo.toml") is None
    assert spec_for("py") is None


@pytest.mark.parametrize(
    ("spec", "source", "root"),
    [
        (PYTHON, b"def f(): pass\n", "module"),
        (TYPESCRIPT, b"let x = <number>y;\n", "program"),
        (TSX, b"const a = <div/>;\n", "program"),
        (RUST, b"fn f() {}\n", "source_file"),
    ],
)
def test_each_language_parses_its_own_grammar(
    spec: LanguageSpec, source: bytes, root: str
) -> None:
    tree = parse(spec, source)
    assert tree.root_node.type == root
    assert not tree.root_node.has_error
    assert text(tree.root_node) == source.decode()
