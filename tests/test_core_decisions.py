from typing import Final

from ordered.types import FrozenList, FrozenOrderedDict

from librarian.core.check import (
    BLOCKED,
    OPTIONS,
    Decision,
    decide,
    format_conflicts,
    needed,
    required,
)
from librarian.core.diff import Change, ChangeKind
from librarian.core.edges import Edge, EdgeKind
from librarian.core.leases import ClaimResult, Conflict, Lease, Mode, Request
from librarian.core.notices import contract_changes, messages, subjects
from librarian.core.symbols import SymbolId
from tests.support import repo_path, symbol

F: Final = symbol("a.py::f")
G: Final = symbol("a.py::g")
SCOPE: Final = symbol("a.py::")
B: Final = repo_path("b.py")
U: Final = symbol("b.py::u")
V: Final = symbol("b.py::v")
W: Final = symbol("b.py::w")
Y: Final = symbol("b.py::y")
Z: Final = symbol("b.py::z")
HELD: Final = Conflict(F, Mode.BODY, "other", Mode.BODY, "fix")


def lease(agent: str, symbol_id: SymbolId) -> Lease:
    return Lease(1, agent, symbol_id, Mode.READ, "", None, 0.0)


def test_each_change_kind_requires_its_leases() -> None:
    assert required(Change(F, ChangeKind.BODY, SCOPE)) == FrozenList((
        Request(F, Mode.BODY),
    ))
    assert required(Change(F, ChangeKind.SIGNATURE, SCOPE)) == FrozenList((
        Request(F, Mode.SIGNATURE),
    ))
    assert required(Change(F, ChangeKind.REMOVED, SCOPE)) == FrozenList((
        Request(F, Mode.SIGNATURE),
    ))
    assert required(Change(F, ChangeKind.ADDED, SCOPE)) == FrozenList((
        Request(SCOPE, Mode.ADD),
        Request(F, Mode.SIGNATURE),
    ))


def test_needed_requests_are_unique_and_ordered() -> None:
    changes = FrozenList((
        Change(G, ChangeKind.ADDED, SCOPE),
        Change(F, ChangeKind.ADDED, SCOPE),
    ))
    assert needed(changes) == FrozenList((
        Request(SCOPE, Mode.ADD),
        Request(G, Mode.SIGNATURE),
        Request(F, Mode.SIGNATURE),
    ))


def test_a_granted_claim_allows_the_changes() -> None:
    changes = FrozenList((Change(F, ChangeKind.BODY, SCOPE),))
    decision = decide(
        changes, ClaimResult(FrozenList(), FrozenList(), error=None)
    )
    assert decision == Decision(
        allowed=True, changes=changes, conflicts=FrozenList(), message=""
    )


def test_an_error_blocks_with_the_error() -> None:
    decision = decide(
        (), ClaimResult(FrozenList(), FrozenList(), error="cap reached")
    )
    assert decision == Decision(
        allowed=False,
        changes=FrozenList(),
        conflicts=FrozenList(),
        message="Librarian: cap reached",
    )


def test_conflicts_block_with_each_holder_listed() -> None:
    changes = FrozenList((Change(F, ChangeKind.BODY, SCOPE),))
    conflicts = FrozenList((HELD,))
    decision = decide(changes, ClaimResult(FrozenList(), conflicts, error=None))
    assert decision == Decision(
        allowed=False,
        changes=changes,
        conflicts=conflicts,
        message=format_conflicts(conflicts),
    )
    assert (
        format_conflicts(conflicts)
        == f"{BLOCKED}\n  - a.py::f: you need body, other holds body (intent: 'fix')\n{OPTIONS}"
    )


def test_only_signature_and_removal_are_contract_changes() -> None:
    changes = FrozenList(Change(F, kind, SCOPE) for kind in ChangeKind)
    assert contract_changes(changes) == FrozenList((
        Change(F, ChangeKind.REMOVED, SCOPE),
        Change(F, ChangeKind.SIGNATURE, SCOPE),
    ))


def test_subjects_are_the_symbol_then_its_users_in_order() -> None:
    uses = FrozenList((
        Edge(Z, F, EdgeKind.CALL, B),
        Edge(Y, F, EdgeKind.TYPE, B),
    ))
    change = Change(F, ChangeKind.SIGNATURE, SCOPE)
    assert subjects(change, uses) == FrozenList((F, Y, Z))


def test_holders_of_the_symbol_and_its_users_get_one_message_each() -> None:
    uses = FrozenList((
        Edge(U, F, EdgeKind.TYPE, B),
        Edge(U, F, EdgeKind.CALL, B),
        Edge(V, F, EdgeKind.CALL, B),
        Edge(W, F, EdgeKind.CALL, B),
    ))
    holders = FrozenOrderedDict({
        F: FrozenList((lease("x", F), lease("me", F))),
        U: FrozenList((lease("x", U),)),
        V: FrozenList((lease("y", V),)),
    })
    change = Change(F, ChangeKind.SIGNATURE, SCOPE)
    sent = messages("me", change, uses, holders)
    tail = "Re-read it before relying on the old contract."
    assert [(m.agent, m.symbol_id, m.text) for m in sent] == [
        (
            "x",
            F,
            f"me changed the signature of {F}. Your leased code depends on it: {F} (you hold it); b.py::u (calls it, uses its type). {tail}",
        ),
        (
            "y",
            F,
            f"me changed the signature of {F}. Your leased code depends on it: b.py::v (calls it). {tail}",
        ),
    ]


def test_a_removal_says_removed() -> None:
    holders = FrozenOrderedDict({F: FrozenList((lease("x", F),))})
    change = Change(F, ChangeKind.REMOVED, SCOPE)
    (sent,) = messages("me", change, (), holders)
    assert sent.text.startswith(f"me removed {F}. ")
