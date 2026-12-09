import io
import json
import subprocess

from librarian import gate, hook
from librarian.check import check_write
from librarian.graph import ReferenceGraph
from librarian.leases import LeaseStore, Mode
from librarian.notify import notify_contract_changes
from librarian.diff import diff_source
from librarian.repo import db_path

from conftest import BILLING

P = "billing.py"
SRC = BILLING.encode()
BODY_EDIT = BILLING.replace("sum(i.price", "math.fsum(i.price").encode()
SIG_EDIT = BILLING.replace(
    "def total(items):", "def total(items, discount=0):"
).encode()


def test_free_symbol_is_auto_claimed(store):
    d = check_write(store, "a", P, SRC, BODY_EDIT)
    assert d.allowed
    assert [(l.symbol_id, l.mode) for l in d.auto_claimed] == [
        ("billing.py::total", Mode.BODY)
    ]


def test_held_symbol_blocks_other_agent(store):
    assert check_write(store, "a", P, SRC, BODY_EDIT).allowed
    d = check_write(store, "b", P, SRC, BODY_EDIT)
    assert not d.allowed
    assert "billing.py::total" in d.message and "a holds body" in d.message


def test_parallel_adds_do_not_conflict(store):
    add_a = BILLING + "\n\ndef refund(x):\n    return -x\n"
    add_b = BILLING + "\n\ndef credit(x):\n    return x\n"
    assert check_write(store, "a", P, SRC, add_a.encode()).allowed
    assert check_write(store, "b", P, SRC, add_b.encode()).allowed


def test_same_new_name_conflicts(store):
    add = BILLING + "\n\ndef refund(x):\n    return -x\n"
    assert check_write(store, "a", P, SRC, add.encode()).allowed
    assert not check_write(store, "b", P, SRC, add.encode()).allowed


def test_reference_graph_and_notices(store, repo):
    graph = ReferenceGraph.build(repo, ["billing.py"])
    assert "billing.py::Invoice.amount" in graph.dependents("billing.py::total")
    store.claim("b", [("billing.py::Invoice.amount", Mode.BODY)])
    posted = notify_contract_changes(
        store, repo, "a", diff_source(P, SRC, SIG_EDIT), graph
    )
    assert posted == 1
    message = store.notices("b")[0].message
    assert "changed the signature of billing.py::total" in message
    assert (
        "billing.py::Invoice.amount (calls it)" in message
    )  # says how b's code depends on it


def _payload(repo, **tool_input):
    return io.StringIO(
        json.dumps({
            "session_id": "s",
            "cwd": str(repo),
            "tool_name": "Edit",
            "tool_input": {"file_path": str(repo / "billing.py"), **tool_input},
        })
    )


def test_hook_allows_then_blocks(repo):
    edit = {"old_string": "sum(i.price", "new_string": "math.fsum(i.price"}
    assert (
        hook.run(
            _payload(repo, **edit), io.StringIO(), {"LIBRARIAN_AGENT": "a"}
        )
        == 0
    )
    err = io.StringIO()
    assert hook.run(_payload(repo, **edit), err, {"LIBRARIAN_AGENT": "b"}) == 2
    assert "a holds body" in err.getvalue()


def test_hook_ignores_other_tools(repo):
    payload = io.StringIO(
        json.dumps({"tool_name": "Bash", "tool_input": {"command": "ls"}})
    )
    assert hook.run(payload, io.StringIO(), {}) == 0


def test_gate_checks_staged_changes(repo):
    (repo / "billing.py").write_bytes(SIG_EDIT)
    subprocess.run(["git", "-C", str(repo), "add", "billing.py"], check=True)
    store = LeaseStore(db_path(repo))
    store.claim(
        "reader", [("billing.py::total", Mode.READ)], intent="uses total()"
    )
    store.close()
    err = io.StringIO()
    assert gate.run(repo, "a", stderr=err) == 1
    assert "reader holds read" in err.getvalue()
