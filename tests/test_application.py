from typing import Final
lazy from pathlib import Path

from ordered.types import FrozenList, FrozenOrderedDict

from librarian.core.edges import EdgeKind
from librarian.core.holds import AgentName, Aspect
from librarian.core.views import claim_view
from tests.support import (
    BILLING,
    claim,
    commit,
    dependents,
    edit,
    librarian_at,
    make_repo,
    read,
    stage,
    symbol,
)
lazy from librarian.core.claims import ClaimResult
lazy from librarian.shell.application import Librarian

P: Final = "billing.py"
TOTAL: Final = symbol("billing.py::total")
AMOUNT: Final = symbol("billing.py::Invoice.amount")
VAT: Final = symbol("billing.py::Invoice.vat")
INVOICE: Final = symbol("billing.py::Invoice")
REPORT: Final = symbol("caller.py::report")
TOPLEVEL: Final = symbol("caller.py::<toplevel>")
MODULE: Final = symbol("billing.py::")
AGENT_A: Final = AgentName("a")
AGENT_B: Final = AgentName("b")
SRC: Final = BILLING.encode()
BODY_EDIT: Final = BILLING.replace("sum(i.price", "math.fsum(i.price").encode()
SIG_EDIT: Final = BILLING.replace(
    "def total(items):", "def total(items, discount=0):"
).encode()


def _conflicts(result: ClaimResult) -> FrozenList[str]:
    return claim_view(result)["conflicts"]


def test_free_symbol_is_auto_claimed(librarian: Librarian) -> None:
    assert edit(librarian, "a", P, SRC, BODY_EDIT).allowed
    assert [
        (held.agent, [edit.aspect for edit in held.terms.edits])
        for held in librarian.who_owns(TOTAL)
    ] == [("a", [Aspect.BODY])]


def test_an_edit_the_writer_holds_claims_nothing_more(repo: Path) -> None:
    found = librarian_at(repo)
    assert claim(found, "a", Aspect.SIGNATURE, TOTAL).ok
    _ = (repo / P).write_bytes(BODY_EDIT)
    stage(repo, P)
    assert found.gate(AGENT_A, notify=False).allowed
    assert len(found.held(AGENT_A)) == 1


def test_held_symbol_blocks_other_agent(librarian: Librarian) -> None:
    assert edit(librarian, "a", P, SRC, BODY_EDIT).allowed
    decision = edit(librarian, "b", P, SRC, BODY_EDIT)
    assert not decision.allowed
    assert "billing.py::total: you write its body, a writes its body" in (
        decision.message
    )


def test_parallel_adds_do_not_conflict(librarian: Librarian) -> None:
    add_a = BILLING + "\n\ndef refund(x):\n    return -x\n"
    add_b = BILLING + "\n\ndef credit(x):\n    return x\n"
    assert edit(librarian, "a", P, SRC, add_a.encode()).allowed
    assert edit(librarian, "b", P, SRC, add_b.encode()).allowed


def test_same_new_name_conflicts(librarian: Librarian) -> None:
    add = (BILLING + "\n\ndef refund(x):\n    return -x\n").encode()
    assert edit(librarian, "a", P, SRC, add).allowed
    assert not edit(librarian, "b", P, SRC, add).allowed


def test_a_signature_change_under_a_dependent_hold_is_refused(
    repo: Path,
) -> None:
    found = librarian_at(repo)
    assert AMOUNT in dependents(found, TOTAL)
    assert claim(found, "b", Aspect.BODY, AMOUNT).ok
    _ = (repo / P).write_bytes(SIG_EDIT)
    stage(repo, P)
    decision = found.gate(AGENT_A, notify=True)
    assert not decision.allowed
    assert "billing.py::total: you change its signature, which b reads" in (
        decision.message
    )


def test_a_commit_notifies_holds_whose_reads_drifted(repo: Path) -> None:
    found = librarian_at(repo)
    assert read(found, "b", MODULE).ok
    _ = (repo / P).write_bytes(BODY_EDIT)
    stage(repo, P)
    assert found.gate(AGENT_A, notify=True).allowed
    (notice,) = found.notices(AGENT_B)
    assert notice.message.startswith("a changed code. Your hold ")
    assert not found.notices(AGENT_B)


def test_head_moving_notifies_holds_whose_reads_drifted(repo: Path) -> None:
    found = librarian_at(repo)
    assert claim(found, "b", Aspect.BODY, AMOUNT).ok
    assert not found.notices(AGENT_B)
    _ = (repo / P).write_bytes(SIG_EDIT)
    stage(repo, P)
    commit(repo, "change total")
    head = found.checkout.head_commit()
    (notice,) = found.notices(AGENT_B)
    assert notice.message.startswith(f"HEAD moved to {head}. Your hold ")
    assert not found.notices(AGENT_B)


def test_gate_checks_staged_changes(repo: Path) -> None:
    _ = (repo / P).write_bytes(SIG_EDIT)
    stage(repo, P)
    found = librarian_at(repo)
    assert read(found, "reader", TOTAL).ok
    decision = found.gate(AGENT_A, notify=True)
    assert not decision.allowed
    assert "you change its signature, which reader reads" in decision.message


def test_gate_claims_for_the_agent(repo: Path) -> None:
    found = librarian_at(repo)
    _ = (repo / P).write_bytes(BODY_EDIT)
    stage(repo, P)
    assert found.gate(AGENT_B, notify=True).allowed
    assert [
        (held.agent, [edit.aspect for edit in held.terms.edits])
        for held in found.who_owns(TOTAL)
    ] == [("b", [Aspect.BODY])]


def test_gate_without_notify_posts_nothing(repo: Path) -> None:
    found = librarian_at(repo)
    assert read(found, "b", MODULE).ok
    _ = (repo / P).write_bytes(SIG_EDIT)
    stage(repo, P)
    assert found.gate(AGENT_A, notify=False).allowed
    assert not found.notices(AGENT_B)


def test_a_codemap_since_a_base_marks_its_changes(repo: Path) -> None:
    found = librarian_at(repo)
    assert found.codemap("HEAD") != found.codemap()


def test_bodies_of_a_caller_and_its_callee_do_not_conflict(repo: Path) -> None:
    found = librarian_at(make_repo(repo))
    assert claim(found, "a", Aspect.BODY, REPORT).ok
    assert claim(found, "b", Aspect.BODY, TOTAL).ok


def test_two_body_writes_conflict(repo: Path) -> None:
    found = librarian_at(make_repo(repo))
    assert claim(found, "a", Aspect.BODY, TOTAL).ok
    assert _conflicts(claim(found, "b", Aspect.BODY, TOTAL)) == FrozenList((
        f"{TOTAL}: you write its body, a writes its body",
    ))


def test_members_clash_with_a_signature_but_not_a_body(repo: Path) -> None:
    found = librarian_at(make_repo(repo))
    assert claim(found, "a", Aspect.BODY, INVOICE).ok
    assert claim(found, "b", Aspect.MEMBERS, INVOICE).ok
    assert _conflicts(claim(found, "c", Aspect.SIGNATURE, INVOICE)) == (
        FrozenList((
            f"{INVOICE}: you write its signature, a writes its body",
            f"{INVOICE}: you write its signature, b writes its members",
        ))
    )


def test_a_signature_change_conflicts_with_a_hold_that_uses_it(
    repo: Path,
) -> None:
    found = librarian_at(make_repo(repo))
    assert claim(found, "a", Aspect.BODY, REPORT).ok
    assert _conflicts(claim(found, "b", Aspect.SIGNATURE, TOTAL)) == (
        FrozenList((f"{TOTAL}: you change its signature, which a reads",))
    )
    assert claim(found, "c", Aspect.BODY, AMOUNT).ok
    assert _conflicts(claim(found, "d", Aspect.BODY, REPORT)) == FrozenList((
        f"{REPORT}: you write its body, a writes its body",
    ))


def test_widened_reads_conflict_with_signature_writes(repo: Path) -> None:
    found = librarian_at(make_repo(repo))
    assert read(found, "a", VAT).ok
    assert _conflicts(claim(found, "b", Aspect.SIGNATURE, VAT)) == FrozenList((
        f"{VAT}: you change its signature, which a reads",
    ))
    assert claim(found, "b", Aspect.SIGNATURE, TOTAL).ok
    assert _conflicts(claim(found, "a", Aspect.BODY, VAT, AMOUNT)) == (
        FrozenList((f"{TOTAL}: b changes its signature, which you read",))
    )


def test_an_aspect_the_kind_lacks_is_refused(repo: Path) -> None:
    found = librarian_at(make_repo(repo))
    assert claim(found, "a", Aspect.MEMBERS, TOTAL).error == (
        f"{TOTAL} is a function and has no members to write"
    )
    assert claim(found, "a", Aspect.SIGNATURE, TOPLEVEL).error == (
        f"{TOPLEVEL} is a toplevel and has no signature to write"
    )
    assert not found.held(AGENT_A)


def test_unknown_symbols_are_refused(repo: Path) -> None:
    missing = symbol("billing.py::missing")
    assert str(
        librarian_at(make_repo(repo)).resolve(FrozenList((missing,)))
    ) == (
        f"{missing} is not a symbol; to add it, claim the members of its scope"
    )


def test_notices_are_read_once(repo: Path) -> None:
    found = librarian_at(make_repo(repo))
    commit(repo, "callers")
    assert claim(found, "b", Aspect.BODY, AMOUNT).ok
    _ = (repo / P).write_bytes(SIG_EDIT)
    stage(repo, P)
    commit(repo, "discount")
    (notice,) = found.notices(AGENT_B)
    assert notice.message.startswith("HEAD moved to ")
    assert not found.notices(AGENT_B)


def test_edge_kinds_filter_the_graph(repo: Path) -> None:
    found = librarian_at(make_repo(repo))
    assert [
        (edge.src, edge.dst, edge.kind)
        for edge in found.dependencies(REPORT, [EdgeKind.CALL])
    ] == [(REPORT, TOTAL, EdgeKind.CALL)]
    assert found.dependents(TOTAL)
    assert not found.dependents(TOTAL, [EdgeKind.TYPE])


def test_impact_honours_depth(repo: Path) -> None:
    impact = librarian_at(make_repo(repo)).impact(FrozenList((TOTAL,)), 1)
    assert impact.reach == FrozenOrderedDict(((AMOUNT, 1), (REPORT, 1)))
    assert not impact.tests


def test_a_diff_lists_the_changed_symbols(repo: Path) -> None:
    found = librarian_at(make_repo(repo))
    _ = (repo / P).write_bytes(BODY_EDIT)
    assert [str(change) for change in found.diff(P)] == [f"body      {TOTAL}"]
