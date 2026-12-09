import io
import json
from typing import Final
lazy from collections.abc import Mapping
lazy from pathlib import Path

from ordered.types import FrozenOrderedDict

from librarian.core.leases import Mode
from librarian.core.writes import ALLOWED, BLOCKED
from librarian.shell.interfaces import hook
from tests.support import (
    BILLING,
    dependents,
    edit,
    librarian_at,
    requests,
    stage,
)
lazy from librarian.shell.application import Librarian
lazy from librarian.shell.infrastructure.leases import LeaseStore

P: Final = "billing.py"
SRC: Final = BILLING.encode()
BODY_EDIT: Final = BILLING.replace("sum(i.price", "math.fsum(i.price").encode()
SIG_EDIT: Final = BILLING.replace(
    "def total(items):", "def total(items, discount=0):"
).encode()
FSUM: Final = FrozenOrderedDict({
    "old_string": "sum(i.price",
    "new_string": "math.fsum(i.price",
})


def test_free_symbol_is_auto_claimed(
    store: LeaseStore, librarian: Librarian
) -> None:
    assert edit(librarian, "a", P, SRC, BODY_EDIT).allowed
    assert [
        (lease.agent, lease.mode)
        for lease in store.who_owns("billing.py::total")
    ] == [("a", Mode.BODY)]


def test_held_symbol_blocks_other_agent(librarian: Librarian) -> None:
    assert edit(librarian, "a", P, SRC, BODY_EDIT).allowed
    decision = edit(librarian, "b", P, SRC, BODY_EDIT)
    assert not decision.allowed
    assert "billing.py::total" in decision.message
    assert "a holds body" in decision.message


def test_parallel_adds_do_not_conflict(librarian: Librarian) -> None:
    add_a = BILLING + "\n\ndef refund(x):\n    return -x\n"
    add_b = BILLING + "\n\ndef credit(x):\n    return x\n"
    assert edit(librarian, "a", P, SRC, add_a.encode()).allowed
    assert edit(librarian, "b", P, SRC, add_b.encode()).allowed


def test_same_new_name_conflicts(librarian: Librarian) -> None:
    add = (BILLING + "\n\ndef refund(x):\n    return -x\n").encode()
    assert edit(librarian, "a", P, SRC, add).allowed
    assert not edit(librarian, "b", P, SRC, add).allowed


def test_contract_change_notifies_dependent_holders(repo: Path) -> None:
    found = librarian_at(repo)
    assert "billing.py::Invoice.amount" in dependents(
        found, "billing.py::total"
    )
    _ = found.claim("b", requests(Mode.BODY, "billing.py::Invoice.amount"), "")
    _ = (repo / P).write_bytes(SIG_EDIT)
    stage(repo, P)
    assert found.gate("a", notify=True).allowed
    (notice,) = found.notices("b")
    assert "changed the signature of billing.py::total" in notice.message
    assert "billing.py::Invoice.amount (calls it)" in notice.message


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
    assert "a holds body" in err.getvalue()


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
    _ = found.claim(
        "reader", requests(Mode.READ, "billing.py::total"), "uses total()"
    )
    decision = found.gate("a", notify=True)
    assert not decision.allowed
    assert "reader holds read" in decision.message
