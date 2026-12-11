from typing import Final
lazy from pathlib import Path

from standards_runtime.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
)

from librarian.core.digests import Digest
from librarian.core.edges import Edge, EdgeKind, Evidence
from librarian.core.graph import affected_tests
from librarian.core.holds import Commit
from librarian.core.recordings import Recording
from librarian.core.scip import NO_CONTENTS
from tests.recorded import present, recorded_repo, repo_sources, stored
from tests.scip_fixtures import CALLER
from tests.support import BILLING, entry, repo_path, symbol, symbols
lazy from librarian.shell.infrastructure.graph import GraphStore

AMOUNT: Final = symbol("billing.py::Invoice.amount")
TOTAL: Final = symbol("billing.py::total")
TEST: Final = symbol("tests/test_billing.py::test_amount")
REPORT: Final = symbol("caller.py::report")
CALLS: Final = Edge(
    src=REPORT, dst=TOTAL, kind=EdgeKind.CALL, path=repo_path("caller.py")
)
REPO: Final = "billing"
TEST_FILE: Final = repo_path("tests/test_billing.py")


def _named(tmp_path: Path) -> GraphStore:
    return recorded_repo(REPO, tmp_path / "graph.db", indexed=False).graph


def _indexed(tmp_path: Path, name: str = REPO) -> GraphStore:
    return recorded_repo(name, tmp_path / "graph.db").graph


def test_name_uses_point_at_the_symbol_asked_about(tmp_path: Path) -> None:
    assert _named(tmp_path).edges_to(TOTAL) == FrozenList((
        Edge(
            src=AMOUNT,
            dst=TOTAL,
            kind=EdgeKind.CALL,
            path=repo_path("billing.py"),
            evidence=Evidence.NAME,
        ),
    ))


def test_exact_edges_from_a_symbol_keep_only_the_kinds_asked_for(
    tmp_path: Path,
) -> None:
    graph = _indexed(tmp_path)
    assert graph.edges_from(REPORT) == FrozenList((CALLS,))
    assert not graph.edges_from(REPORT, kinds=(EdgeKind.TYPE,))


def test_named_edges_from_a_symbol_keep_only_the_kinds_asked_for(
    tmp_path: Path,
) -> None:
    assert _named(tmp_path).edges_from(
        TEST, kinds=(EdgeKind.CALL,)
    ) == FrozenList((
        Edge(
            src=TEST,
            dst=AMOUNT,
            kind=EdgeKind.CALL,
            path=repo_path("tests/test_billing.py"),
            evidence=Evidence.NAME,
        ),
    ))


def test_an_impact_of_depth_zero_reaches_nothing(tmp_path: Path) -> None:
    assert _indexed(tmp_path).impact((TOTAL,), depth=0) == FrozenOrderedDict()


def test_a_reparsed_file_drops_the_names_it_no_longer_uses(
    tmp_path: Path,
) -> None:
    graph = _named(tmp_path)
    edited = FrozenOrderedDict({
        **repo_sources(REPO),
        "billing.py": BILLING.replace(
            "return total(self.items)", "return 0"
        ).encode(),
    })
    _ = stored(graph, edited)
    assert not graph.edges_to(TOTAL)


def test_a_touched_file_is_fresh_after_the_next_store(tmp_path: Path) -> None:
    graph = _indexed(tmp_path)
    sources = repo_sources(REPO)
    assert stored(graph, sources, mtime_ns=1).parsed == 0
    assert graph.stale(present(sources, mtime_ns=1)) == FrozenOrderedDict()


def test_a_store_reparses_only_changed_files_and_drops_removed_ones(
    tmp_path: Path,
) -> None:
    graph = _indexed(tmp_path)
    sources = repo_sources(REPO)
    more = (CALLER + "\n\ndef more():\n    return 1\n").encode()
    assert stored(graph, sources).parsed == 0
    assert (
        stored(graph, FrozenOrderedDict({**sources, "caller.py": more})).parsed
        == 1
    )
    gone = FrozenOrderedDict(
        (path, data) for path, data in sources.items() if path != "caller.py"
    )
    assert stored(graph, gone).removed == 1
    assert graph.symbol(REPORT) is None


def test_reverting_an_edit_restores_exactness(tmp_path: Path) -> None:
    graph = _indexed(tmp_path)
    sources = repo_sources(REPO)
    edited = CALLER.replace("return t(inv.items)", "return 0").encode()
    _ = stored(graph, FrozenOrderedDict({**sources, "caller.py": edited}))
    assert not graph.is_exact(REPORT)
    _ = stored(graph, sources)
    assert graph.is_exact(REPORT)
    assert REPORT in FrozenList(edge.src for edge in graph.edges_to(TOTAL))


def test_loading_an_index_replaces_the_one_before(tmp_path: Path) -> None:
    graph = _indexed(tmp_path)
    assert graph.is_exact(REPORT)
    assert CALLS in graph.edges_from(REPORT)
    graph.load_index("empty", contents=NO_CONTENTS)
    assert graph.index_stamp() == "empty"
    assert CALLS not in graph.edges_from(REPORT)
    assert not graph.is_exact(REPORT)


def test_a_refreshed_test_uses_the_fixture_its_parameter_names(
    tmp_path: Path,
) -> None:
    graph = _indexed(tmp_path, "fixtures")
    test = symbol("tests/test_invoice.py::test_invoice")
    fixture = symbol("tests/conftest.py::invoice")
    use = Edge(
        src=test,
        dst=fixture,
        kind=EdgeKind.CALL,
        path=repo_path("tests/test_invoice.py"),
        evidence=Evidence.FIXTURE,
    )
    assert graph.edges_from(test) == FrozenList((use,))
    assert graph.edges_to(fixture) == FrozenList((use,))


def test_impact_is_transitive_and_finds_tests(tmp_path: Path) -> None:
    graph = _indexed(tmp_path)
    reach = graph.impact((TOTAL,))
    assert entry(reach, AMOUNT) == 1
    assert entry(reach, symbol("billing.py::Invoice.vat")) == 2
    assert entry(reach, TEST) == 2
    assert FrozenOrderedSet(graph.impact((TOTAL,), depth=1)) == (
        FrozenOrderedSet((AMOUNT, REPORT))
    )
    found = graph.symbols_by_id((TOTAL, *reach))
    assert affected_tests(FrozenList(found.values())) == FrozenList((TEST,))


def _ran(graph: GraphStore, run: str, *ran: str) -> FrozenOrderedSet[str]:
    graph.record(
        run,
        recordings=FrozenList((
            Recording(
                test=TEST_FILE,
                content=Digest("1a"),
                commit=Commit("abc"),
                symbols=FrozenOrderedSet(symbols(*ran)),
                opened=FrozenOrderedSet(),
            ),
        )),
    )
    found = graph.recording(TEST_FILE)
    assert found is not None
    return FrozenOrderedSet(map(str, found.symbols))


def test_recordings_of_one_run_merge_and_a_new_run_replaces(
    tmp_path: Path,
) -> None:
    graph = _indexed(tmp_path)
    _ = _ran(graph, "one", str(TOTAL))
    assert _ran(graph, "one", str(AMOUNT)) == FrozenOrderedSet((
        str(TOTAL),
        str(AMOUNT),
    ))
    assert _ran(graph, "two", str(REPORT)) == FrozenOrderedSet((str(REPORT),))
