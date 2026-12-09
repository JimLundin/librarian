from typing import Final

from ordered.types import FrozenList, FrozenOrderedDict

from librarian.core.edges import Edge, EdgeKind, Evidence
from librarian.core.graph import Impact, reads_to_claim
from librarian.core.leases import ClaimResult, Conflict, Lease, Mode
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
REACH: Final = FrozenOrderedDict({"b.py::g": 2, "a.py::f": 1, "a.py::e": 2})
TESTS: Final = FrozenList(("tests/t.py::test_f",))
IMPACT: Final = Impact(REACH, TESTS)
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
