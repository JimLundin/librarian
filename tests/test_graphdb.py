import sqlite3
lazy from pathlib import Path

from ordered.types import FrozenOrderedSet

from librarian.core.graph import is_test
from librarian.core.holds import Aspect
from librarian.core.sync import Refresh, SyncReport
from librarian.shell.infrastructure.graph import SCHEMA_VERSION, schema_version
from librarian.shell.infrastructure.shared.database import connect
from tests.scip_fixtures import CALLER, billing_index
from tests.support import (
    claim,
    dependents,
    entry,
    librarian_at,
    make_repo,
    settled,
    symbol,
    symbols,
    synced,
    write_index,
)


def test_sync_is_incremental(repo: Path) -> None:
    graph = librarian_at(make_repo(repo))
    first = graph.refresh()
    assert (first.files.parsed, first.reindexed) == (3, True)
    assert graph.refresh() == Refresh(
        SyncReport(files=3, parsed=0, removed=0), reindexed=False
    )
    _ = (repo / "caller.py").write_text(
        CALLER + "\n\ndef more():\n    return 1\n"
    )
    assert graph.refresh().files.parsed == 1
    (repo / "caller.py").unlink()
    assert graph.refresh().files.removed == 1
    assert graph.graph.symbol(symbol("caller.py::report")) is None


def test_touch_without_change_does_not_reparse(repo: Path) -> None:
    graph = librarian_at(make_repo(repo))
    _ = graph.refresh()
    _ = (repo / "caller.py").write_text(CALLER)
    assert graph.refresh().files.parsed == 0


def test_untracked_files_are_included(repo: Path) -> None:
    _ = make_repo(repo)
    _ = (repo / "new.py").write_text(
        "from billing import total\n\n\ndef fresh():\n    return total([])\n"
    )
    assert symbol("new.py::fresh") in dependents(
        synced(repo), symbol("billing.py::total")
    )


def test_new_index_reloads_edges(repo: Path) -> None:
    graph = synced(make_repo(repo, with_index=False))
    assert not graph.graph.is_exact(symbol("caller.py::report"))
    write_index(repo, billing_index())
    assert graph.refresh().reindexed
    assert graph.graph.is_exact(symbol("caller.py::report"))


def test_reading_the_graph_builds_a_missing_index_in_the_background(
    repo: Path, tmp_path: Path
) -> None:
    built = tmp_path / "built.scip"
    _ = built.write_bytes(billing_index())
    graph = librarian_at(
        make_repo(repo, with_index=False), f"cp {built} {{output}}"
    )
    _ = graph.impact(())
    assert settled(graph.index)
    _ = graph.refresh()
    assert graph.graph.is_exact(symbol("caller.py::report"))


def test_reverting_an_edit_restores_exactness(repo: Path) -> None:
    graph = synced(make_repo(repo))
    _ = (repo / "caller.py").write_text(
        CALLER.replace("return t(inv.items)", "return 0")
    )
    _ = graph.refresh()
    assert not graph.graph.is_exact(symbol("caller.py::report"))
    _ = (repo / "caller.py").write_text(CALLER)
    _ = graph.refresh()
    assert graph.graph.is_exact(symbol("caller.py::report"))
    assert symbol("caller.py::report") in dependents(
        graph, symbol("billing.py::total")
    )


def test_impact_is_transitive_and_finds_tests(repo: Path) -> None:
    graph = synced(make_repo(repo))
    reach = graph.impact(symbols("billing.py::total")).reach
    assert entry(reach, symbol("billing.py::Invoice.amount")) == 1
    assert entry(reach, symbol("billing.py::Invoice.vat")) == 2
    assert entry(reach, symbol("tests/test_billing.py::test_amount")) == 2
    assert FrozenOrderedSet(
        graph.impact(symbols("billing.py::total"), depth=1).reach
    ) == FrozenOrderedSet(
        symbols("billing.py::Invoice.amount", "caller.py::report")
    )
    assert graph.impact(symbols("billing.py::total")).tests == symbols(
        "tests/test_billing.py::test_amount"
    )
    assert not graph.impact(symbols("billing.py::Invoice.vat")).tests


def test_is_test() -> None:
    assert is_test(symbol("tests/test_billing.py::helper"))
    assert is_test(symbol("src/app.test.ts::renders"))
    assert is_test(symbol("src/billing.rs::tests.total_sums"))
    assert is_test(symbol("billing.py::test_total"))
    assert not is_test(symbol("src/billing.rs::total"))
    assert not is_test(symbol("src/contest.py::run"))


def test_graph_lives_next_to_holds_and_queries_with_sql(repo: Path) -> None:
    found = synced(make_repo(repo))
    assert claim(
        found, "b", Aspect.BODY, symbol("billing.py::Invoice.amount")
    ).ok
    db = sqlite3.connect(found.holds.path)
    rows = db.execute(
        "SELECT h.agent, e.src FROM graph_edges e JOIN holds h JOIN json_each(h.terms, '$.edits') w ON json_extract(w.value, '$.target.id') = e.src WHERE e.dst = 'billing.py::total' AND e.kind = 'call'"
    ).fetchall()
    db.close()
    assert rows == [("b", "billing.py::Invoice.amount")]


def test_old_graph_schema_is_rebuilt_without_touching_holds(repo: Path) -> None:
    found = librarian_at(repo)
    path = found.holds.path
    assert claim(found, "a", Aspect.BODY, symbol("billing.py::total")).ok
    db = sqlite3.connect(path)
    _ = db.executescript(
        "DROP TABLE graph_files; CREATE TABLE graph_files (path TEXT, hash TEXT, source TEXT); DELETE FROM graph_meta;"
    )
    db.commit()
    db.close()
    graph = synced(repo)
    assert graph.graph.symbol(symbol("billing.py::total")) is not None
    with connect(path) as db:
        assert schema_version(db) == SCHEMA_VERSION
    (held,) = found.who_owns(symbol("billing.py::total"))
    assert held.agent == "a"
