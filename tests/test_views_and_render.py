from typing import Final

from ordered.types import FrozenList, FrozenOrderedDict

from librarian.core import render
from librarian.core.edges import Edge, EdgeKind, Evidence
from librarian.core.graph import GraphStats, Impact, reads_to_claim
from librarian.core.leases import ClaimResult, Conflict, Lease, Mode
from librarian.core.scip import IndexMeta, Snapshot
from librarian.core.symbols import Position, Symbol, SymbolKind
from librarian.core.views import (
    Hop,
    LeaseView,
    ReadSuggestion,
    claim_view,
    impact_view,
    lease_views,
    read_suggestions,
    symbol_views,
)

LEASE: Final = Lease(7, "ann", "a.py::f", Mode.BODY, "fix", None, 0.0)
CONFLICT: Final = Conflict("a.py::g", Mode.BODY, "bob", Mode.SIGNATURE, "")
REFUSED: Final = ClaimResult(FrozenList(), FrozenList((CONFLICT,)), "capped")
GRANTED: Final = ClaimResult(FrozenList((LEASE,)), FrozenList(), None)
REACH: Final = FrozenOrderedDict({"b.py::g": 2, "a.py::f": 1, "a.py::e": 2})
TESTS: Final = FrozenList(("tests/t.py::test_f",))
IMPACT: Final = Impact(REACH, TESTS)
SNAPSHOTS: Final = FrozenList((
    Snapshot("a.py", "h", FrozenList(), FrozenList()),
    Snapshot("b.py", "h", FrozenList(), FrozenList()),
))
STATS: Final = GraphStats(
    files=3, symbols=10, exact_symbols=4, scip_edges=5, named_files=1
)
CALL: Final = Edge("a.py::f", "b.py::g", EdgeKind.CALL, "a.py")
NAMED: Final = Edge("a.py::f", "b.py::h", EdgeKind.REF, "a.py", Evidence.NAME)


def symbol(kind: SymbolKind) -> Symbol:
    return Symbol(
        id="a.py::f",
        path="a.py",
        qualname="f",
        kind=kind,
        parent="a.py::",
        start=Position(2, 0),
        end=Position(4, 8),
        name_at=None,
        header_hash="h",
        body_hash="b",
    )


def test_a_claim_view_carries_the_result() -> None:
    assert claim_view(REFUSED) == {
        "ok": False,
        "granted": FrozenList(),
        "conflicts": FrozenList((str(CONFLICT),)),
        "error": "capped",
    }


def test_a_lease_view_names_every_field() -> None:
    assert lease_views((LEASE,)) == FrozenList((
        LeaseView(
            id=7,
            agent="ann",
            symbol="a.py::f",
            mode="body",
            intent="fix",
            base_commit=None,
            expires_at=0.0,
        ),
    ))


def test_symbol_views_list_declarations_only() -> None:
    found = symbol_views((
        symbol(SymbolKind.FUNCTION),
        symbol(SymbolKind.TOPLEVEL),
    ))
    assert found == FrozenList((
        {"id": "a.py::f", "kind": "function", "lines": (2, 4)},
    ))


def test_reads_suggest_dependencies_not_held_or_claimed() -> None:
    dependencies = (
        CALL,
        NAMED,
        Edge("a.py::f", "a.py::f", EdgeKind.CALL, "a.py"),
    )
    found = reads_to_claim(("a.py::f",), dependencies, ("b.py::h",))
    assert found == FrozenList(("b.py::g",))
    assert read_suggestions(found) == FrozenList((
        ReadSuggestion(symbol="b.py::g", mode="read"),
    ))


def test_impact_lists_hops_nearest_first_and_its_tests() -> None:
    assert impact_view(IMPACT, tests_only=False) == {
        "affected": FrozenList((
            Hop(symbol="a.py::f", hops=1),
            Hop(symbol="a.py::e", hops=2),
            Hop(symbol="b.py::g", hops=2),
        )),
        "tests": TESTS,
    }
    assert impact_view(IMPACT, tests_only=True) == {"tests": TESTS}


def test_render_symbol_and_claim() -> None:
    assert render.symbol(symbol(SymbolKind.FUNCTION)) == (
        "function      2-4     a.py::f  hdr=h body=b"
    )
    assert render.claim(GRANTED) == "granted  body      a.py::f  (lease 7)\n"
    assert render.claim(REFUSED) == f"conflict {CONFLICT}\nerror    capped\n"


def test_render_status() -> None:
    assert render.status(()) == "no active leases\n"
    assert (
        render.status((LEASE,)) == "ann              body      a.py::f  fix\n"
    )


def test_render_graph_lines() -> None:
    assert render.graph_header(STATS) == (
        "# graph: 3 files, SCIP, 4/10 symbols exact, 1 files by name\n"
    )
    names_only = GraphStats(
        files=1, symbols=2, exact_symbols=0, scip_edges=0, named_files=1
    )
    assert render.graph_header(names_only) == (
        "# graph: 1 files, names only (run `librarian index` for exact edges)\n"
    )
    assert render.edge("b.py::g", CALL, dependencies=False) == (
        "b.py::g <- a.py::f  [call]"
    )
    assert render.edge("a.py::f", NAMED, dependencies=True) == (
        "a.py::f -> b.py::h  [ref]  ~name"
    )


def test_render_impact_and_index() -> None:
    assert render.impact(IMPACT) == (
        "1  a.py::f\n2  a.py::e\n2  b.py::g\n# 3 affected, 1 tests\n"
        "test  tests/t.py::test_f\n"
    )
    assert render.indexed(
        IndexMeta("0123456789abcdef", SNAPSHOTS), STATS, "idx"
    ) == ("indexed 2 files at 0123456789ab: 10 symbols, 5 edges -> idx\n")
    assert render.indexed(IndexMeta(None, SNAPSHOTS), STATS, "idx") == (
        "indexed 2 files at no commit: 10 symbols, 5 edges -> idx\n"
    )
