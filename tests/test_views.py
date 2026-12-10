from typing import Final

from ordered.types import FrozenList, FrozenOrderedDict

from librarian.core.claims import (
    ClaimResult,
    Edit,
    Held,
    Module,
    Terms,
    describe,
)
from librarian.core.digests import Digest
from librarian.core.edges import Edge, EdgeKind, Evidence
from librarian.core.graph import Impact
from librarian.core.holds import (
    Agent,
    AgentName,
    Aspect,
    BothWrite,
    Claim,
    Commit,
    Hold,
    HoldId,
    Intent,
    WhileUnchanged,
)
from librarian.core.keys import Key
from librarian.core.selection import Union
from librarian.core.symbols import Position, Span, Symbol, SymbolKind
from librarian.core.views import (
    HoldView,
    Hop,
    WriteView,
    claim_view,
    hold_views,
    impact_view,
    symbol_views,
)
from tests.support import repo_path, symbol, symbols

REACH: Final = FrozenOrderedDict({
    symbol("b.py::g"): 2,
    symbol("a.py::f"): 1,
    symbol("a.py::e"): 2,
})
TESTS: Final = symbols("tests/t.py::test_f")
IMPACT: Final = Impact(REACH, TESTS)
CALL: Final = Edge(
    symbol("a.py::f"), symbol("b.py::g"), EdgeKind.CALL, repo_path("a.py")
)
NAMED: Final = Edge(
    symbol("a.py::f"),
    symbol("b.py::h"),
    EdgeKind.REF,
    repo_path("a.py"),
    Evidence.NAME,
)


def _symbol_of(kind: SymbolKind) -> Symbol:
    return Symbol(
        id=symbol("a.py::f"),
        kind=kind,
        parent=None,
        span=Span(Position(2, 0), Position(4, 8)),
        name_at=None,
        signature=Digest("h"),
        body=Digest("b"),
    )


def test_a_claim_view_carries_the_result() -> None:
    assert claim_view(REFUSED) == {
        "ok": False,
        "granted": FrozenList(),
        "conflicts": FrozenList((describe(CONFLICT),)),
        "error": "capped",
    }


def test_a_hold_view_names_every_field() -> None:
    assert hold_views((HELD,)) == FrozenList((
        HoldView(
            id=7,
            agent="ann",
            writes=FrozenList((
                WriteView(symbol="a.py::f", aspect="body"),
                WriteView(symbol="a.py::", aspect="members"),
            )),
            reads=FrozenList(("b.py::",)),
            intent="fix",
            base="abc",
            expires_at=5.0,
        ),
    ))


HELD: Final = Held(
    HoldId(7),
    AgentName("ann"),
    Terms(
        FrozenList((
            Edit(_symbol_of(SymbolKind.FUNCTION), Aspect.BODY),
            Edit(Module(repo_path("a.py")), Aspect.MEMBERS),
        )),
        FrozenList((Module(repo_path("b.py")),)),
        Intent("fix"),
    ),
    Key("k"),
    Commit("abc"),
    5.0,
)
BOB: Final = Hold(
    HoldId(1),
    Claim(
        Agent(AgentName("bob")), FrozenList(), Union(FrozenList()), Intent("")
    ),
    Key("k"),
    None,
    WhileUnchanged(),
)
CONFLICT: Final = BothWrite(
    BOB, symbol("a.py::g"), Aspect.BODY, Aspect.SIGNATURE
)
REFUSED: Final = ClaimResult(FrozenList(), FrozenList((CONFLICT,)), "capped")


def test_symbol_views_list_declarations_only() -> None:
    found = symbol_views((
        _symbol_of(SymbolKind.FUNCTION),
        _symbol_of(SymbolKind.TOPLEVEL),
    ))
    assert found == FrozenList((
        {"id": "a.py::f", "kind": "function", "lines": (2, 4)},
    ))


def test_impact_lists_hops_nearest_first_and_its_tests() -> None:
    assert impact_view(IMPACT, tests_only=False) == {
        "affected": FrozenList((
            Hop(symbol="a.py::f", hops=1),
            Hop(symbol="a.py::e", hops=2),
            Hop(symbol="b.py::g", hops=2),
        )),
        "tests": FrozenList(("tests/t.py::test_f",)),
    }
    assert impact_view(IMPACT, tests_only=True) == {
        "tests": FrozenList(("tests/t.py::test_f",))
    }
