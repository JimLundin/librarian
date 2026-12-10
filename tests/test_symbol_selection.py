from dataclasses import replace
from typing import Final
lazy from collections.abc import Sequence
lazy from pathlib import Path

from hypothesis import given
from hypothesis import strategies as st
from ordered.types import FrozenList, FrozenOrderedSet
lazy from ordered.types import OrderedSet

from librarian.core.digests import Digest
from librarian.core.edges import Edge, EdgeKind
from librarian.core.selection import (
    Closure,
    DefinedIn,
    Defines,
    Exactly,
    Graph,
    One,
    Selection,
    Under,
    Union,
    UsedBy,
    Uses,
    files_of,
    import_graph,
    select,
    symbols_of,
)
from librarian.core.symbols import (
    Position,
    Span,
    Symbol,
    SymbolId,
    SymbolKind,
    extract,
)
from librarian.core.tree import File, InvalidPath, file_tree
from tests.support import (
    init,
    librarian_at,
    repo_path,
    stage,
    symbol,
    tracked_directory,
    tracked_file,
)

TREE: Final = file_tree(
    FrozenList(
        repo_path(text)
        for text in ("src/a.py", "src/b.py", "lib/c.py", "tests/test_a.py")
    )
)
CALLS: Final = FrozenOrderedSet((EdgeKind.CALL,))
CALLS_AND_TYPES: Final = FrozenOrderedSet((EdgeKind.CALL, EdgeKind.TYPE))


def _symbol(text: str) -> Symbol:
    return Symbol(
        id=symbol(text),
        kind=SymbolKind.FUNCTION,
        parent=None,
        span=Span(Position(1, 0), Position(2, 0)),
        name_at=None,
        signature=Digest("s"),
        body=Digest("b"),
    )


RUN: Final = _symbol("src/a.py::run")
HELPER: Final = _symbol("src/b.py::helper")
LEAF: Final = _symbol("lib/c.py::leaf")
MODEL: Final = _symbol("lib/c.py::Model")
TEST_RUN: Final = _symbol("tests/test_a.py::test_run")


def _edge(src: Symbol, dst: Symbol, kind: EdgeKind) -> Edge:
    return Edge(src.id, dst.id, kind, src.id.path)


GRAPH: Final = Graph.of(
    import_graph((), TREE),
    (RUN, HELPER, LEAF, MODEL, TEST_RUN),
    (
        _edge(RUN, HELPER, EdgeKind.CALL),
        _edge(HELPER, LEAF, EdgeKind.CALL),
        _edge(HELPER, MODEL, EdgeKind.TYPE),
        _edge(TEST_RUN, RUN, EdgeKind.CALL),
    ),
)
EVERYTHING: Final = Defines(Under(TREE.root))


def _selected(selection: Selection) -> FrozenList[File | Symbol]:
    return FrozenList(select(selection, TREE, GRAPH))


def _file(text: str) -> File:
    return tracked_file(TREE, text)


def test_one_selects_the_symbol() -> None:
    assert _selected(One(HELPER)) == FrozenList((HELPER,))


def test_one_selects_the_current_symbol_with_its_id() -> None:
    stale = replace(HELPER, body=Digest("old"))
    assert _selected(One(stale)) == FrozenList((HELPER,))


def test_defines_selects_the_symbols_of_the_files() -> None:
    assert _selected(Defines(Exactly(_file("lib/c.py")))) == FrozenList((
        LEAF,
        MODEL,
    ))


def test_defined_in_selects_the_files_of_the_symbols() -> None:
    assert _selected(
        DefinedIn(Union(FrozenList((One(RUN), One(LEAF)))))
    ) == FrozenList((_file("lib/c.py"), _file("src/a.py")))


def test_uses_takes_one_step() -> None:
    assert _selected(Uses(One(RUN), EVERYTHING, CALLS)) == FrozenList((HELPER,))


def test_a_closure_of_uses_follows_edges_of_the_kinds_transitively() -> None:
    assert _selected(Closure(Uses(One(RUN), EVERYTHING, CALLS))) == (
        FrozenList((HELPER, LEAF))
    )
    assert _selected(Closure(Uses(One(RUN), EVERYTHING, CALLS_AND_TYPES))) == (
        FrozenList((HELPER, LEAF, MODEL))
    )


def test_a_closure_of_uses_stays_inside_within() -> None:
    within = Defines(Under(tracked_directory(TREE, "src")))
    assert _selected(Closure(Uses(One(TEST_RUN), within, CALLS))) == (
        FrozenList((RUN, HELPER))
    )


def test_used_by_takes_one_step() -> None:
    assert _selected(UsedBy(One(LEAF), EVERYTHING, CALLS)) == FrozenList((
        HELPER,
    ))


def test_a_closure_of_used_by_follows_edges_backwards() -> None:
    assert _selected(Closure(UsedBy(One(LEAF), EVERYTHING, CALLS))) == (
        FrozenList((RUN, HELPER, TEST_RUN))
    )
    assert _selected(Closure(UsedBy(One(MODEL), EVERYTHING, CALLS))) == (
        FrozenList()
    )


SYMBOLS: Final = FrozenList((RUN, HELPER, LEAF, MODEL, TEST_RUN))
type SymbolStep = Uses | UsedBy
STEPS: Final[Sequence[type[SymbolStep]]] = (Uses, UsedBy)
RANDOM_GRAPHS: Final = st.lists(
    st.builds(
        _edge,
        st.sampled_from(SYMBOLS),
        st.sampled_from(SYMBOLS),
        st.sampled_from(EdgeKind),
    )
).map(lambda edges: Graph.of(import_graph((), TREE), SYMBOLS, edges))


def _of_symbols(symbols: OrderedSet[File | Symbol]) -> Selection:
    return Union(FrozenList(One(found) for found in symbols_of(symbols)))


def _repeated(
    reached: OrderedSet[File | Symbol], step: type[SymbolStep], graph: Graph
) -> FrozenOrderedSet[File | Symbol]:
    grown = select(
        Union(
            FrozenList((
                _of_symbols(reached),
                step(_of_symbols(reached), EVERYTHING, CALLS_AND_TYPES),
            ))
        ),
        TREE,
        graph,
    )
    if grown == FrozenOrderedSet(reached):
        return grown
    return _repeated(grown, step, graph)


@given(
    RANDOM_GRAPHS,
    st.lists(st.sampled_from(SYMBOLS), min_size=1),
    st.sampled_from(STEPS),
)
def test_a_closure_repeats_its_step_to_a_fixed_point(
    graph: Graph, seeds: Sequence[Symbol], step: type[SymbolStep]
) -> None:
    once = step(
        Union(FrozenList(One(seed) for seed in seeds)),
        EVERYTHING,
        CALLS_AND_TYPES,
    )
    assert select(Closure(once), TREE, graph) == _repeated(
        select(once, TREE, graph), step, graph
    )


FILES: Final = FrozenList(
    node for node in TREE.nodes.values() if isinstance(node, File)
)
DEFINED: Final = Graph.of(
    import_graph((), TREE),
    FrozenList(
        found for file in FILES for found in extract(file.path, b"").values()
    ),
    (),
)


@given(st.lists(st.sampled_from(FILES)))
def test_defined_in_defines_gives_back_the_files(
    chosen: Sequence[File],
) -> None:
    files = Union(FrozenList(Exactly(file) for file in chosen))
    assert select(DefinedIn(Defines(files)), TREE, DEFINED) == select(
        files, TREE, DEFINED
    )


def _ids(nodes: OrderedSet[File | Symbol]) -> FrozenList[SymbolId]:
    return FrozenList(found.id for found in symbols_of(nodes))


def test_a_refreshed_repo_selects_what_its_functions_call(
    tmp_path: Path,
) -> None:
    root = tmp_path / "repo"
    root.mkdir()
    init(root)
    sources = (
        ("a.py", "from b import helper\n\n\ndef run():\n    return helper()\n"),
        ("b.py", "def helper():\n    return 1\n"),
    )
    for name, source in sources:
        _ = (root / name).write_text(source, encoding="utf-8")
    stage(root)
    found = librarian_at(root)
    _ = found.refresh()
    session = found.keys()
    assert not isinstance(session, InvalidPath)
    tree = session.tree
    uses = Uses(
        Defines(Exactly(tracked_file(tree, "a.py"))),
        Defines(Under(tree.root)),
        CALLS,
    )
    used = select(uses, tree, session.graph)
    assert _ids(used) == FrozenList((symbol("b.py::helper"),))
    assert files_of(select(DefinedIn(uses), tree, session.graph)) == (
        FrozenOrderedSet((tracked_file(tree, "b.py"),))
    )
