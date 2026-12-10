from typing import Final
lazy from pathlib import Path

from ordered.types import FrozenList, FrozenOrderedDict, FrozenOrderedSet
from pydantic import TypeAdapter

from librarian.core.codemap import (
    CYTOSCAPE_INTEGRITY,
    CodeMap,
    MapChange,
    MapData,
    MapGroup,
    MapSymbol,
    drawn_edges,
    embedded,
    groups,
    map_data,
    page,
    summary,
)
from librarian.core.diff import Change, ChangeKind
from librarian.core.edges import Edge, EdgeKind, Evidence
from librarian.core.graph import Impact, NamedTarget
from librarian.core.symbols import SymbolKind
from librarian.core.views import Hop, edge_views
from tests.support import (
    BILLING,
    commit,
    librarian_at,
    make_repo,
    repo_path,
    stage,
    symbol,
    symbols,
)

MAP_DATA: Final = TypeAdapter(MapData)
SOURCE: Final = repo_path("a/b.py")
TOTAL: Final = NamedTarget(symbol("a/b.py::total"), SymbolKind.FUNCTION)
TEST: Final = NamedTarget(symbol("tests/t.py::test_total"), SymbolKind.FUNCTION)
CALL: Final = Edge(TEST.id, TOTAL.id, EdgeKind.CALL, repo_path("tests/t.py"))
NAMED: Final = Edge(TOTAL.id, TEST.id, EdgeKind.REF, SOURCE, Evidence.NAME)
STRAY: Final = Edge(TOTAL.id, symbol("c.py::gone"), EdgeKind.CALL, SOURCE)
SELF: Final = Edge(TOTAL.id, TOTAL.id, EdgeKind.CALL, SOURCE)
CHANGED: Final = CodeMap(
    "main",
    FrozenList((TOTAL, TEST)),
    FrozenList((CALL, CALL, NAMED, STRAY, SELF)),
    FrozenList((Change(TOTAL.id, ChangeKind.SIGNATURE, symbol("a/b.py::")),)),
    Impact(FrozenOrderedDict({TEST.id: 1}), FrozenList((TEST.id,))),
)
PLAIN: Final = CodeMap(
    None,
    FrozenList((TOTAL,)),
    FrozenList(),
    FrozenList(),
    Impact(FrozenOrderedDict(), FrozenList()),
)
SIGNATURE_TOTAL: Final = BILLING.replace(
    "def total(items):", "def total(items, rate):"
)


def test_files_are_grouped_under_each_of_their_directories() -> None:
    assert groups(("a/b/c.py", "d.py")) == FrozenList((
        MapGroup(id="a", name="a", parent=None),
        MapGroup(id="a/b", name="b", parent="a"),
        MapGroup(id="a/b/c.py", name="c.py", parent="a/b"),
        MapGroup(id="d.py", name="d.py", parent=None),
    ))


def test_drawn_edges_join_two_mapped_symbols_once() -> None:
    assert drawn_edges(CHANGED.symbols, CHANGED.edges) == FrozenList((
        CALL,
        NAMED,
    ))


def test_map_data_marks_tests_changes_and_impact() -> None:
    assert map_data(CHANGED) == MapData(
        base="main",
        groups=groups(("a/b.py", "tests/t.py")),
        symbols=FrozenList((
            MapSymbol(
                id="a/b.py::total",
                name="total",
                file="a/b.py",
                kind="function",
                test=False,
            ),
            MapSymbol(
                id="tests/t.py::test_total",
                name="test_total",
                file="tests/t.py",
                kind="function",
                test=True,
            ),
        )),
        edges=edge_views((CALL, NAMED)),
        changes=FrozenList((
            MapChange(symbol="a/b.py::total", kind="signature"),
        )),
        dependents=FrozenList((Hop(symbol="tests/t.py::test_total", hops=1),)),
        tests=FrozenList(("tests/t.py::test_total",)),
    )


def test_embedded_data_cannot_close_its_script() -> None:
    hostile = CodeMap(
        "</script><script>alert(1)</script>",
        PLAIN.symbols,
        PLAIN.edges,
        PLAIN.changes,
        PLAIN.impact,
    )
    found = embedded(map_data(hostile))
    assert ("<" in found, MAP_DATA.validate_json(found)) == (
        False,
        map_data(hostile),
    )


def test_the_page_pins_the_renderer_and_embeds_the_map() -> None:
    html = page(CHANGED)
    assert (
        CYTOSCAPE_INTEGRITY in html,
        embedded(map_data(CHANGED)) in html,
    ) == (True, True)


def test_the_summary_lists_changes_dependents_and_tests() -> None:
    assert summary(CHANGED) == (
        "## Codebase map: changes since main\n\n2 symbols in 2 files, 2 edges.\n"
        "\n### Changed symbols\n\n- `a/b.py::total`: signature changed\n"
        "\n### Dependents\n\n- `tests/t.py::test_total` at distance 1\n"
        "\n### Affected tests\n\n- `tests/t.py::test_total`\n"
    )


def test_without_a_base_the_summary_only_counts() -> None:
    assert summary(PLAIN) == (
        "## Codebase map\n\n1 symbols in 1 files, 0 edges.\n"
    )


def test_the_map_marks_committed_changes_and_their_tests(repo: Path) -> None:
    _ = make_repo(repo)
    commit(repo, "callers")
    found = librarian_at(repo)
    base = found.checkout.head_commit()
    assert base is not None
    _ = (repo / "billing.py").write_text(SIGNATURE_TOTAL)
    stage(repo, "billing.py")
    commit(repo, "rate")
    codemap = found.codemap(base)
    assert (
        FrozenList(
            (change.symbol_id, change.kind) for change in codemap.changes
        ),
        codemap.impact.tests,
        symbol("billing.py::Invoice.amount") in codemap.impact.reach,
        FrozenOrderedSet(target.id for target in codemap.symbols)
        >= FrozenOrderedSet(symbols("billing.py::total", "caller.py::report")),
    ) == (
        FrozenList(((symbol("billing.py::total"), ChangeKind.SIGNATURE),)),
        symbols("tests/test_billing.py::test_amount"),
        True,
        True,
    )


def test_the_map_without_a_base_has_no_changes(repo: Path) -> None:
    codemap = librarian_at(make_repo(repo)).codemap()
    assert (codemap.changes, codemap.impact.reach) == (
        FrozenList(),
        FrozenOrderedDict(),
    )
