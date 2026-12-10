from typing import Final

from ordered.types import FrozenList

from librarian.core.check import (
    BLOCKED,
    OPTIONS,
    Decision,
    Proposed,
    combined,
    decide,
    format_conflicts,
    proposed,
)
from librarian.core.claims import ClaimResult, Edit, Module, target_id
from librarian.core.diff import Change, ChangeKind
from librarian.core.holds import (
    Agent,
    AgentName,
    Aspect,
    BothWrite,
    Claim,
    Hold,
    HoldId,
    Intent,
)
from librarian.core.keys import Key
from librarian.core.notices import committed, contract_changes
from librarian.core.selection import Union
from tests.support import repo_path, symbol

A: Final = repo_path("a.py")
F: Final = symbol("a.py::f")
SCOPE: Final = symbol("a.py::")
SOURCE: Final = b"def f():\n    return 1\n\n\nclass C:\n    def m(self):\n        return 1\n"
OTHER: Final = Hold(
    HoldId(1),
    Claim(
        Agent(AgentName("other")),
        FrozenList(),
        Union(FrozenList()),
        Intent("fix"),
    ),
    Key("k"),
    None,
)


def _edits(new: bytes) -> FrozenList[tuple[str, Aspect]]:
    return FrozenList(
        (str(target_id(edit.target)), edit.aspect)
        for edit in proposed(A, SOURCE, new).edits
    )


def test_a_body_change_needs_a_body_write() -> None:
    assert _edits(
        SOURCE.replace(b"return 1\n\n", b"return 2\n\n", 1)
    ) == FrozenList((("a.py::f", Aspect.BODY),))


def test_a_signature_change_needs_a_signature_write() -> None:
    assert _edits(SOURCE.replace(b"def f():", b"def f(x):")) == FrozenList((
        ("a.py::f", Aspect.SIGNATURE),
    ))


def test_a_removal_needs_a_signature_write() -> None:
    assert _edits(
        SOURCE.replace(b"def f():\n    return 1\n\n\n", b"")
    ) == FrozenList((("a.py::f", Aspect.SIGNATURE),))


def test_an_addition_needs_its_scope_members_and_its_signature() -> None:
    top = SOURCE + b"\n\ndef g():\n    pass\n"
    assert _edits(top) == FrozenList((
        ("a.py::", Aspect.MEMBERS),
        ("a.py::g", Aspect.SIGNATURE),
    ))
    method = SOURCE + b"\n    def n(self):\n        pass\n"
    assert _edits(method) == FrozenList((
        ("a.py::C", Aspect.MEMBERS),
        ("a.py::C.n", Aspect.SIGNATURE),
    ))


def test_a_new_file_needs_its_module_members_and_its_body() -> None:
    notes = repo_path("notes.yaml")
    assert FrozenList(
        (str(target_id(edit.target)), edit.aspect)
        for edit in proposed(notes, None, b"a: 1\n").edits
    ) == FrozenList((
        ("notes.yaml::", Aspect.MEMBERS),
        ("notes.yaml::*", Aspect.BODY),
    ))


def test_an_unchanged_source_proposes_nothing() -> None:
    assert proposed(A, SOURCE, SOURCE) == Proposed(FrozenList(), FrozenList())


def test_combined_proposals_keep_each_edit_once() -> None:
    edit = Edit(Module(A), Aspect.MEMBERS)
    change = Change(F, ChangeKind.BODY, SCOPE)
    part = Proposed(FrozenList((change,)), FrozenList((edit,)))
    assert combined((part, part)) == Proposed(
        FrozenList((change, change)), FrozenList((edit,))
    )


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
    conflicts = FrozenList((BothWrite(OTHER, F, Aspect.BODY, Aspect.BODY),))
    decision = decide(changes, ClaimResult(FrozenList(), conflicts, error=None))
    assert decision == Decision(
        allowed=False,
        changes=changes,
        conflicts=conflicts,
        message=format_conflicts(conflicts),
    )
    assert (
        format_conflicts(conflicts)
        == f"{BLOCKED}\n  - a.py::f: you write its body, other writes its body (intent: 'fix')\n{OPTIONS}"
    )


def test_only_signature_and_removal_are_contract_changes() -> None:
    changes = FrozenList(Change(F, kind, SCOPE) for kind in ChangeKind)
    assert contract_changes(changes) == FrozenList((
        Change(F, ChangeKind.REMOVED, SCOPE),
        Change(F, ChangeKind.SIGNATURE, SCOPE),
    ))


def test_a_commit_names_its_contract_changes() -> None:
    me = AgentName("me")
    changes = FrozenList(Change(F, kind, SCOPE) for kind in ChangeKind)
    assert committed(me, changes) == (
        f"me removed {F}; changed the signature of {F}"
    )
    body = FrozenList((Change(F, ChangeKind.BODY, SCOPE),))
    assert committed(me, body) == "me changed code"
