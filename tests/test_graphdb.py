"""The persistent graph store: incremental sync, exactness, impact, tests, migration."""

import sqlite3
import subprocess
from pathlib import Path

from librarian.graph import index_path
from librarian.graphdb import SCHEMA_VERSION, GraphStore, is_test
from librarian.leases import LeaseStore, Mode
from librarian.repo import db_path
from librarian.scip import write_meta

from conftest import BILLING
from test_scip import CALLER, billing_index

TESTS = """\
from billing import Invoice


def test_amount():
    assert Invoice().amount() == 0


def helper():
    return 1
"""


def _git_add(root: Path) -> None:
    subprocess.run(["git", "-C", str(root), "add", "."], check=True)


def make_repo(repo: Path, with_index: bool = True) -> Path:
    (repo / "caller.py").write_text(CALLER)
    (repo / "tests").mkdir()
    (repo / "tests/test_billing.py").write_text(TESTS)
    _git_add(repo)
    if with_index:
        index_path(repo).write_bytes(billing_index())
        write_meta(index_path(repo), repo, None)
    return repo


def test_sync_is_incremental(repo):
    make_repo(repo)
    with GraphStore(repo) as g:
        first = g.sync()
        assert first["parsed"] == 3 and first["reindexed"]
        assert g.sync() == {
            "files": 3,
            "parsed": 0,
            "removed": 0,
            "reindexed": False,
        }
        (repo / "caller.py").write_text(
            CALLER + "\n\ndef more():\n    return 1\n"
        )
        assert g.sync()["parsed"] == 1
        (repo / "caller.py").unlink()
        assert g.sync()["removed"] == 1
        assert g.symbol("caller.py::report") is None


def test_touch_without_change_does_not_reparse(repo):
    make_repo(repo)
    with GraphStore(repo) as g:
        g.sync()
        (repo / "caller.py").write_text(CALLER)  # same content, new mtime
        assert g.sync()["parsed"] == 0


def test_untracked_files_are_included(repo):
    make_repo(repo)
    (repo / "new.py").write_text(
        "from billing import total\n\n\ndef fresh():\n    return total([])\n"
    )
    with GraphStore(repo) as g:
        g.sync()
        assert "new.py::fresh" in g.dependents("billing.py::total")


def test_new_index_reloads_edges(repo):
    make_repo(repo, with_index=False)
    with GraphStore(repo) as g:
        g.sync()
        assert g.stats()["scip_edges"] == 0
        index_path(repo).write_bytes(billing_index())
        write_meta(index_path(repo), repo, None)
        assert g.sync()["reindexed"]
        assert g.stats()["scip_edges"] > 0 and g.is_exact("caller.py::report")


def test_reverting_an_edit_restores_exactness(repo):
    make_repo(repo)
    with GraphStore(repo) as g:
        g.sync()
        (repo / "caller.py").write_text(
            CALLER.replace("return t(inv.items)", "return 0")
        )
        g.sync()
        assert not g.is_exact("caller.py::report")
        (repo / "caller.py").write_text(CALLER)
        g.sync()
        assert g.is_exact("caller.py::report")
        assert "caller.py::report" in g.dependents("billing.py::total")


def test_impact_is_transitive_and_finds_tests(repo):
    make_repo(repo)
    with GraphStore(repo) as g:
        g.sync()
        reach = g.impact(["billing.py::total"])
        assert reach["billing.py::Invoice.amount"] == 1
        assert reach["billing.py::Invoice.vat"] == 2  # vat -> amount -> total
        assert reach["tests/test_billing.py::test_amount"] == 2
        assert g.impact(["billing.py::total"], depth=1).keys() == {
            "billing.py::Invoice.amount",
            "caller.py::report",
        }  # the import edge from caller.py's toplevel is not followed
        assert g.affected_tests(["billing.py::total"]) == [
            "tests/test_billing.py::test_amount"
        ]
        assert g.affected_tests(["billing.py::Invoice.vat"]) == []


def test_is_test():
    assert is_test("tests/test_billing.py::helper")
    assert is_test("src/app.test.ts::renders")
    assert is_test("src/billing.rs::tests.total_sums")
    assert is_test("billing.py::test_total")
    assert not is_test("src/billing.rs::total")
    assert not is_test("src/contest.py::run")


def test_graph_lives_next_to_leases_and_queries_with_sql(repo):
    make_repo(repo)
    with GraphStore(repo) as g:
        g.sync()
    leases = LeaseStore(db_path(repo))
    leases.claim("b", [("billing.py::Invoice.amount", Mode.BODY)])
    leases.close()
    db = sqlite3.connect(db_path(repo))
    # Which agents hold leases on callers of total? One query across both tables.
    rows = db.execute(
        "SELECT l.agent, e.src FROM graph_edges e JOIN leases l ON l.symbol_id = e.src "
        "WHERE e.dst = 'billing.py::total' AND e.kind = 'call'"
    ).fetchall()
    assert rows == [("b", "billing.py::Invoice.amount")]


def test_old_graph_schema_is_rebuilt_without_touching_leases(repo):
    path = db_path(repo)
    leases = LeaseStore(path)
    leases.claim("a", [("billing.py::total", Mode.BODY)])
    leases.close()
    db = sqlite3.connect(path)
    db.execute(
        "CREATE TABLE graph_files (path TEXT, hash TEXT, source TEXT)"
    )  # v1 shape
    db.commit()
    db.close()
    with GraphStore(repo) as g:
        g.sync()
        assert g.symbol("billing.py::total") is not None
        assert (
            g._db.execute(
                "SELECT value FROM graph_meta WHERE key='schema'"
            ).fetchone()[0]
            == SCHEMA_VERSION
        )
    assert LeaseStore(path).who_owns("billing.py::total")[0].agent == "a"
