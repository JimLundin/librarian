import io
import json
from typing import Final
lazy from collections.abc import Mapping
lazy from pathlib import Path

from ordered.types import FrozenOrderedDict

from librarian.core.holds import AgentName, Aspect
from librarian.core.writes import ALLOWED, BLOCKED
from librarian.shell.interfaces import hook
from tests.support import (
    BILLING,
    claim,
    commit,
    dependents,
    edit,
    librarian_at,
    read,
    stage,
    symbol,
)
lazy from librarian.shell.application import Librarian

P: Final = "billing.py"
TOTAL: Final = symbol("billing.py::total")
AMOUNT: Final = symbol("billing.py::Invoice.amount")
MODULE: Final = symbol("billing.py::")
AGENT_A: Final = AgentName("a")
AGENT_B: Final = AgentName("b")
SRC: Final = BILLING.encode()
BODY_EDIT: Final = BILLING.replace("sum(i.price", "math.fsum(i.price").encode()
SIG_EDIT: Final = BILLING.replace(
    "def total(items):", "def total(items, discount=0):"
).encode()
FSUM: Final = FrozenOrderedDict({
    "old_string": "sum(i.price",
    "new_string": "math.fsum(i.price",
})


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


def _payload(repo: Path, edit: Mapping[str, str]) -> io.StringIO:
    return io.StringIO(
        json.dumps({
            "session_id": "s",
            "cwd": str(repo),
            "tool_name": "Edit",
            "tool_input": {"file_path": str(repo / P), **edit},
        })
    )


def test_hook_allows_then_blocks(repo: Path) -> None:
    allowed = hook.run(
        _payload(repo, FSUM), io.StringIO(), {"LIBRARIAN_AGENT": "a"}
    )
    assert allowed == ALLOWED
    err = io.StringIO()
    blocked = hook.run(_payload(repo, FSUM), err, {"LIBRARIAN_AGENT": "b"})
    assert blocked == BLOCKED
    assert "a writes its body" in err.getvalue()


def test_hook_ignores_other_tools() -> None:
    payload = io.StringIO(
        json.dumps({"tool_name": "Bash", "tool_input": {"command": "ls"}})
    )
    assert hook.run(payload, io.StringIO(), {}) == ALLOWED


def test_hook_ignores_malformed_payloads() -> None:
    assert hook.run(io.StringIO("not json"), io.StringIO(), {}) == ALLOWED


def test_gate_checks_staged_changes(repo: Path) -> None:
    _ = (repo / P).write_bytes(SIG_EDIT)
    stage(repo, P)
    found = librarian_at(repo)
    assert read(found, "reader", TOTAL).ok
    decision = found.gate(AGENT_A, notify=True)
    assert not decision.allowed
    assert "you change its signature, which reader reads" in decision.message
