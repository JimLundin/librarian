from hashlib import sha256
from typing import Final

from ordered.types import FrozenList, FrozenOrderedDict

from librarian.core.diff import Change, ChangeKind, diff_symbols
from librarian.core.digests import Digest
from librarian.core.edges import Edge, EdgeKind, Evidence
from librarian.core.graph import NameUse, edges_to
from librarian.core.indexers import IndexPlan, given
from librarian.core.keys import (
    CheckName,
    InputName,
    Part,
    Reads,
    Scope,
    Tool,
    Version,
    content_key,
)
from librarian.core.leases import Lease, Mode, Request, plan_claim
from librarian.core.selection import Under
from librarian.core.symbols import Position, Span, Symbol, SymbolId, SymbolKind
from librarian.core.tree import ROOT, Directory
from librarian.core.views import LeaseView, lease_views
from tests.support import repo_path, symbol

F: Final = symbol("a.py::f")
G: Final = symbol("a.py::g")
U: Final = symbol("b.py::u")
OLD: Final = symbol("a.py::Old")
GONE: Final = symbol("a.py::Gone")
NEW: Final = symbol("a.py::New")


def _symbol(sid: SymbolId, parent: SymbolId, body: str) -> Symbol:
    return Symbol(
        id=sid,
        kind=SymbolKind.FUNCTION,
        parent=parent,
        span=Span(Position(1, 0), Position(2, 0)),
        name_at=None,
        signature=Digest("h"),
        body=Digest(body),
    )


def lease(agent: str, mode: Mode) -> Lease:
    return Lease(1, agent, F, mode, "", "abc", 5.0)


def test_changes_carry_the_parent_of_their_symbol() -> None:
    old = FrozenOrderedDict({F: _symbol(F, OLD, "1"), G: _symbol(G, GONE, "1")})
    new = FrozenOrderedDict({F: _symbol(F, NEW, "2")})
    assert diff_symbols(old, new) == FrozenList((
        Change(F, ChangeKind.BODY, NEW),
        Change(G, ChangeKind.REMOVED, GONE),
    ))


def test_name_uses_point_at_the_symbol_from_their_path() -> None:
    uses = FrozenList((
        NameUse(U, repo_path("b.py")),
        NameUse(F, repo_path("a.py")),
    ))
    assert edges_to(F, (), uses, SymbolKind.FUNCTION, None) == FrozenList((
        Edge(U, F, EdgeKind.CALL, repo_path("b.py"), Evidence.NAME),
    ))


def test_an_agent_upgrading_its_own_lease_does_not_conflict() -> None:
    held = FrozenList((lease("a", Mode.READ),))
    request = Request(F, Mode.SIGNATURE)
    claim = plan_claim("a", (request,), held, held=1, cap=2)
    assert claim.inserts == FrozenList((request,))
    assert claim.conflicts == FrozenList()
    assert claim.error is None


def test_the_cap_admits_exactly_its_count_and_refuses_one_more() -> None:
    requests = FrozenList((Request(F, Mode.BODY), Request(G, Mode.BODY)))
    assert plan_claim("a", requests, (), held=1, cap=3).inserts == requests
    refused = plan_claim("a", requests, (), held=2, cap=3)
    assert refused.inserts == FrozenList()
    assert refused.conflicts == FrozenList()
    assert refused.error == "lease cap reached: 2 held + 2 requested > 3"


def test_given_commands_make_a_plan_with_nothing_else() -> None:
    assert given(("a", "b")) == IndexPlan(
        FrozenList(), FrozenList(("a", "b")), FrozenList(), None
    )


def test_a_lease_view_keeps_its_base_commit() -> None:
    assert lease_views((lease("a", Mode.BODY),)) == FrozenList((
        LeaseView(
            id=1,
            agent="a",
            symbol=str(F),
            mode="body",
            intent="",
            base_commit="abc",
            expires_at=5.0,
        ),
    ))


def test_a_content_key_hashes_one_canonical_document() -> None:
    document = '{"check":"lint","scope":{"path":"src","part":""},"pins":[["ruff","1"]],"inputs":[["schema","d"]],"files":[["a.py","1a"]]}'
    expected = sha256(document.encode()).hexdigest()
    key = content_key(
        CheckName("lint"),
        Scope(repo_path("src"), Part(ROOT)),
        FrozenOrderedDict(((repo_path("a.py"), Digest("1a")),)),
        Reads(
            Under(Directory(ROOT, FrozenList())),
            FrozenOrderedDict(((Tool("ruff"), Version("1")),)),
            FrozenOrderedDict(((InputName("schema"), Digest("d")),)),
        ),
    )
    assert key == expected
