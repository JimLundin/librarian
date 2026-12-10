import os
from typing import Final
lazy from pathlib import Path

from ordered.types import FrozenList, FrozenOrderedDict

from librarian.core.edges import Edge, EdgeKind, Evidence
from librarian.core.scip import NO_CONTENTS
from tests.recorded import checkout_of, recorded_librarian
from tests.support import BILLING, repo_path, symbol
lazy from librarian.shell.application import Librarian

AMOUNT: Final = symbol("billing.py::Invoice.amount")
TOTAL: Final = symbol("billing.py::total")
TEST: Final = symbol("tests/test_billing.py::test_amount")
REPORT: Final = symbol("caller.py::report")
CALLS: Final = Edge(REPORT, TOTAL, EdgeKind.CALL, repo_path("caller.py"))
REPO: Final = "billing"


def _named(tmp_path: Path) -> Librarian:
    found = checkout_of(REPO, tmp_path / REPO)
    _ = found.refresh()
    return found


def test_name_uses_point_at_the_symbol_asked_about(tmp_path: Path) -> None:
    graph = _named(tmp_path).graph
    assert graph.edges_to(TOTAL) == FrozenList((
        Edge(
            AMOUNT, TOTAL, EdgeKind.CALL, repo_path("billing.py"), Evidence.NAME
        ),
    ))


def test_exact_edges_from_a_symbol_keep_only_the_kinds_asked_for(
    tmp_path: Path,
) -> None:
    graph = recorded_librarian(REPO, tmp_path / REPO).graph
    assert graph.edges_from(REPORT) == FrozenList((CALLS,))
    assert not graph.edges_from(REPORT, (EdgeKind.TYPE,))


def test_named_edges_from_a_symbol_keep_only_the_kinds_asked_for(
    tmp_path: Path,
) -> None:
    graph = _named(tmp_path).graph
    assert graph.edges_from(TEST, (EdgeKind.CALL,)) == FrozenList((
        Edge(
            TEST,
            AMOUNT,
            EdgeKind.CALL,
            repo_path("tests/test_billing.py"),
            Evidence.NAME,
        ),
    ))


def test_an_impact_of_depth_zero_reaches_nothing(tmp_path: Path) -> None:
    graph = recorded_librarian(REPO, tmp_path / REPO).graph
    assert graph.impact((TOTAL,), depth=0) == FrozenOrderedDict()


def test_a_reparsed_file_drops_the_names_it_no_longer_uses(
    tmp_path: Path,
) -> None:
    found = _named(tmp_path)
    _ = (found.checkout.root / "billing.py").write_text(
        BILLING.replace("return total(self.items)", "return 0"),
        encoding="utf-8",
    )
    _ = found.refresh()
    assert not found.graph.edges_to(TOTAL)


def test_a_touched_file_is_fresh_after_the_next_store(tmp_path: Path) -> None:
    found = recorded_librarian(REPO, tmp_path / REPO)
    os.utime(found.checkout.root / "caller.py", ns=(1, 1))
    _ = found.refresh()
    present = found.checkout.stats(("caller.py",))
    assert found.graph.stale(present) == FrozenOrderedDict()


def test_loading_an_index_replaces_the_one_before(tmp_path: Path) -> None:
    graph = recorded_librarian(REPO, tmp_path / REPO).graph
    assert CALLS in graph.edges_from(REPORT)
    graph.load_index("empty", NO_CONTENTS)
    assert graph.index_stamp() == "empty"
    assert CALLS not in graph.edges_from(REPORT)
    assert not graph.is_exact(symbol("caller.py::report"))


def test_a_refreshed_test_uses_the_fixture_its_parameter_names(
    tmp_path: Path,
) -> None:
    graph = recorded_librarian("fixtures", tmp_path / "fixtures").graph
    test = symbol("tests/test_invoice.py::test_invoice")
    fixture = symbol("tests/conftest.py::invoice")
    use = Edge(
        test,
        fixture,
        EdgeKind.CALL,
        repo_path("tests/test_invoice.py"),
        Evidence.FIXTURE,
    )
    assert graph.edges_from(test) == FrozenList((use,))
    assert graph.edges_to(fixture) == FrozenList((use,))
