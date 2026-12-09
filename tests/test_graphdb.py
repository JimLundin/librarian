import sqlite3
lazy from pathlib import Path

from ordered.types import FrozenOrderedSet

from librarian.core.graph import is_test
from librarian.core.leases import Mode
from librarian.core.sync import SyncReport
from librarian.shell.database import connect
from librarian.shell.git import db_path
from librarian.shell.graph import (
    SCHEMA_VERSION,
    GraphStore,
    load_graph,
    schema_version,
)
from librarian.shell.index import index_path, write_meta
from librarian.shell.leases import LeaseStore
from tests.scip_fixtures import CALLER, billing_index
from tests.support import dependents, entry, make_repo, requests


def test_sync_is_incremental(repo: Path) -> None:
    graph = GraphStore.open(make_repo(repo))
    first = graph.sync()
    assert (first.parsed, first.reindexed) == (3, True)
    assert graph.sync() == SyncReport(
        files=3, parsed=0, removed=0, reindexed=False
    )
    _ = (repo / "caller.py").write_text(
        CALLER + "\n\ndef more():\n    return 1\n"
    )
    assert graph.sync().parsed == 1
    (repo / "caller.py").unlink()
    assert graph.sync().removed == 1
    assert graph.kind_of("caller.py::report") is None


def test_touch_without_change_does_not_reparse(repo: Path) -> None:
    graph = GraphStore.open(make_repo(repo))
    _ = graph.sync()
    _ = (repo / "caller.py").write_text(CALLER)
    assert graph.sync().parsed == 0


def test_untracked_files_are_included(repo: Path) -> None:
    _ = make_repo(repo)
    _ = (repo / "new.py").write_text(
        "from billing import total\n\n\ndef fresh():\n    return total([])\n"
    )
    assert "new.py::fresh" in dependents(load_graph(repo), "billing.py::total")


def test_new_index_reloads_edges(repo: Path) -> None:
    graph = load_graph(make_repo(repo, with_index=False))
    assert graph.stats().scip_edges == 0
    _ = index_path(repo).write_bytes(billing_index())
    _ = write_meta(index_path(repo), repo, None)
    assert graph.sync().reindexed
    assert graph.stats().scip_edges > 0
    assert graph.is_exact("caller.py::report")


def test_reverting_an_edit_restores_exactness(repo: Path) -> None:
    graph = load_graph(make_repo(repo))
    _ = (repo / "caller.py").write_text(
        CALLER.replace("return t(inv.items)", "return 0")
    )
    _ = graph.sync()
    assert not graph.is_exact("caller.py::report")
    _ = (repo / "caller.py").write_text(CALLER)
    _ = graph.sync()
    assert graph.is_exact("caller.py::report")
    assert "caller.py::report" in dependents(graph, "billing.py::total")


def test_impact_is_transitive_and_finds_tests(repo: Path) -> None:
    graph = load_graph(make_repo(repo))
    reach = graph.impact(["billing.py::total"])
    assert entry(reach, "billing.py::Invoice.amount") == 1
    assert entry(reach, "billing.py::Invoice.vat") == 2
    assert entry(reach, "tests/test_billing.py::test_amount") == 2
    assert FrozenOrderedSet(
        graph.impact(["billing.py::total"], depth=1)
    ) == FrozenOrderedSet(("billing.py::Invoice.amount", "caller.py::report"))
    assert graph.affected_tests(["billing.py::total"]) == (
        "tests/test_billing.py::test_amount",
    )
    assert not graph.affected_tests(["billing.py::Invoice.vat"])


def test_is_test() -> None:
    assert is_test("tests/test_billing.py::helper")
    assert is_test("src/app.test.ts::renders")
    assert is_test("src/billing.rs::tests.total_sums")
    assert is_test("billing.py::test_total")
    assert not is_test("src/billing.rs::total")
    assert not is_test("src/contest.py::run")


def test_graph_lives_next_to_leases_and_queries_with_sql(repo: Path) -> None:
    _ = load_graph(make_repo(repo))
    leases = LeaseStore(db_path(repo))
    _ = leases.claim("b", requests(Mode.BODY, "billing.py::Invoice.amount"))
    db = sqlite3.connect(db_path(repo))
    rows = db.execute(
        "SELECT l.agent, e.src FROM graph_edges e JOIN leases l ON l.symbol_id = e.src WHERE e.dst = 'billing.py::total' AND e.kind = 'call'"
    ).fetchall()
    db.close()
    assert rows == [("b", "billing.py::Invoice.amount")]


def test_old_graph_schema_is_rebuilt_without_touching_leases(
    repo: Path,
) -> None:
    path = db_path(repo)
    leases = LeaseStore(path)
    _ = leases.claim("a", requests(Mode.BODY, "billing.py::total"))
    db = sqlite3.connect(path)
    _ = db.execute(
        "CREATE TABLE graph_files (path TEXT, hash TEXT, source TEXT)"
    )
    db.commit()
    db.close()
    graph = load_graph(repo)
    assert graph.kind_of("billing.py::total") is not None
    with connect(path) as db:
        assert schema_version(db) == SCHEMA_VERSION
    (lease,) = leases.who_owns("billing.py::total")
    assert lease.agent == "a"
