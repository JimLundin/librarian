import io
import json
lazy from collections.abc import Mapping
lazy from pathlib import Path

from ordered.types import FrozenOrderedDict

from librarian.core.diff import diff_source
from librarian.core.hook import ALLOWED, BLOCKED
from librarian.core.leases import Mode
from librarian.shell import gate, hook
from librarian.shell.git import db_path
from librarian.shell.graph import load_graph
from librarian.shell.leases import LeaseStore, check_write, notify
from tests.support import BILLING, dependents, git, requests

P = "billing.py"
SRC = BILLING.encode()
BODY_EDIT = BILLING.replace("sum(i.price", "math.fsum(i.price").encode()
SIG_EDIT = BILLING.replace(
    "def total(items):", "def total(items, discount=0):"
).encode()
FSUM = FrozenOrderedDict({
    "old_string": "sum(i.price",
    "new_string": "math.fsum(i.price",
})


def test_free_symbol_is_auto_claimed(store: LeaseStore) -> None:
    assert check_write(store, "a", P, SRC, BODY_EDIT).allowed
    assert [
        (lease.agent, lease.mode)
        for lease in store.who_owns("billing.py::total")
    ] == [("a", Mode.BODY)]


def test_held_symbol_blocks_other_agent(store: LeaseStore) -> None:
    assert check_write(store, "a", P, SRC, BODY_EDIT).allowed
    decision = check_write(store, "b", P, SRC, BODY_EDIT)
    assert not decision.allowed
    assert "billing.py::total" in decision.message
    assert "a holds body" in decision.message


def test_parallel_adds_do_not_conflict(store: LeaseStore) -> None:
    add_a = BILLING + "\n\ndef refund(x):\n    return -x\n"
    add_b = BILLING + "\n\ndef credit(x):\n    return x\n"
    assert check_write(store, "a", P, SRC, add_a.encode()).allowed
    assert check_write(store, "b", P, SRC, add_b.encode()).allowed


def test_same_new_name_conflicts(store: LeaseStore) -> None:
    add = (BILLING + "\n\ndef refund(x):\n    return -x\n").encode()
    assert check_write(store, "a", P, SRC, add).allowed
    assert not check_write(store, "b", P, SRC, add).allowed


def test_contract_change_notifies_dependent_holders(
    store: LeaseStore, repo: Path
) -> None:
    graph = load_graph(repo)
    assert "billing.py::Invoice.amount" in dependents(
        graph, "billing.py::total"
    )
    _ = store.claim("b", requests(Mode.BODY, "billing.py::Invoice.amount"))
    assert notify(store, graph, "a", diff_source(P, SRC, SIG_EDIT)) == 1
    (notice,) = store.notices("b")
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
    git(repo, "add", P)
    store = LeaseStore(db_path(repo))
    _ = store.claim(
        "reader",
        requests(Mode.READ, "billing.py::total"),
        intent="uses total()",
    )
    err = io.StringIO()
    assert gate.run(repo, "a", stderr=err) == gate.FAILED
    assert "reader holds read" in err.getvalue()
