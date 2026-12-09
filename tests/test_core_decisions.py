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

F: Final = "a.py::f"
G: Final = "a.py::g"
SCOPE: Final = "a.py::"
HELD: Final = Conflict(F, Mode.BODY, "other", Mode.BODY, "fix")


def lease(agent: str, symbol_id: str) -> Lease:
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
        Edge("b.py::z", F, EdgeKind.CALL, "b.py"),
        Edge("b.py::y", F, EdgeKind.TYPE, "b.py"),
    ))
    change = Change(F, ChangeKind.SIGNATURE, SCOPE)
    assert subjects(change, uses) == FrozenList((F, "b.py::y", "b.py::z"))


def test_holders_of_the_symbol_and_its_users_get_one_message_each() -> None:
    uses = FrozenList((
        Edge("b.py::u", F, EdgeKind.TYPE, "b.py"),
        Edge("b.py::u", F, EdgeKind.CALL, "b.py"),
        Edge("b.py::v", F, EdgeKind.CALL, "b.py"),
        Edge("b.py::w", F, EdgeKind.CALL, "b.py"),
    ))
    holders = FrozenOrderedDict({
        F: FrozenList((lease("x", F), lease("me", F))),
        "b.py::u": FrozenList((lease("x", "b.py::u"),)),
        "b.py::v": FrozenList((lease("y", "b.py::v"),)),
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
