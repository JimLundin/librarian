import os
from typing import Final
lazy from pathlib import Path

from ordered.types import FrozenList, FrozenOrderedDict

from librarian.core.edges import Edge, EdgeKind, Evidence
from librarian.core.graph import FileImport
from librarian.core.scip import NO_CONTENTS
from tests.support import BILLING, make_repo, stage, synced

AMOUNT: Final = "billing.py::Invoice.amount"
TOTAL: Final = "billing.py::total"
TEST: Final = "tests/test_billing.py::test_amount"


def test_name_uses_point_at_the_symbol_asked_about(repo: Path) -> None:
    graph = synced(make_repo(repo, with_index=False)).graph
    assert graph.edges_to(TOTAL) == FrozenList((
        Edge(AMOUNT, TOTAL, EdgeKind.CALL, "billing.py", Evidence.NAME),
    ))


def test_exact_edges_from_a_symbol_keep_only_the_kinds_asked_for(
    repo: Path,
) -> None:
    graph = synced(make_repo(repo)).graph
    imports = Edge("caller.py::<toplevel>", TOTAL, EdgeKind.IMPORT, "caller.py")
    assert graph.edges_from("caller.py::<toplevel>") == FrozenList((imports,))
    assert not graph.edges_from("caller.py::<toplevel>", (EdgeKind.CALL,))


def test_named_edges_from_a_symbol_keep_only_the_kinds_asked_for(
    repo: Path,
) -> None:
    graph = synced(make_repo(repo)).graph
    assert graph.edges_from(TEST, (EdgeKind.CALL,)) == FrozenList((
        Edge(
            TEST, AMOUNT, EdgeKind.CALL, "tests/test_billing.py", Evidence.NAME
        ),
    ))


def test_an_impact_of_depth_zero_reaches_nothing(repo: Path) -> None:
    graph = synced(make_repo(repo)).graph
    assert graph.impact((TOTAL,), depth=0) == FrozenOrderedDict()


def test_a_reparsed_file_drops_the_names_it_no_longer_uses(repo: Path) -> None:
    found = synced(make_repo(repo, with_index=False))
    _ = (repo / "billing.py").write_text(
        BILLING.replace("return total(self.items)", "return 0"),
        encoding="utf-8",
    )
    _ = found.refresh()
    assert not found.graph.edges_to(TOTAL)


def test_a_touched_file_is_fresh_after_the_next_store(repo: Path) -> None:
    found = synced(make_repo(repo))
    os.utime(repo / "caller.py", ns=(1, 1))
    _ = found.refresh()
    present = found.checkout.stats(("caller.py",))
    assert found.graph.stale(present) == FrozenOrderedDict()


def test_loading_an_index_replaces_the_one_before(repo: Path) -> None:
    graph = synced(make_repo(repo)).graph
    assert FileImport("caller.py", TOTAL) in graph.file_imports()
    graph.load_index("empty", NO_CONTENTS)
    assert graph.index_stamp() == "empty"
    assert FileImport("caller.py", TOTAL) not in graph.file_imports()
    assert not graph.is_exact("caller.py::report")


def test_a_refreshed_test_uses_the_fixture_its_parameter_names(
    repo: Path,
) -> None:
    (repo / "tests").mkdir()
    _ = (repo / "tests/conftest.py").write_text(
        "import pytest\n\n\n@pytest.fixture\ndef invoice():\n    return 1\n"
    )
    _ = (repo / "tests/test_invoice.py").write_text(
        "def test_invoice(invoice):\n    assert invoice\n"
    )
    stage(repo)
    graph = synced(repo).graph
    test = "tests/test_invoice.py::test_invoice"
    fixture = "tests/conftest.py::invoice"
    use = Edge(
        test, fixture, EdgeKind.CALL, "tests/test_invoice.py", Evidence.FIXTURE
    )
    assert graph.edges_from(test) == FrozenList((use,))
    assert graph.edges_to(fixture) == FrozenList((use,))
