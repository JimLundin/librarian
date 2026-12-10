from functools import partial
from typing import Final
lazy from pathlib import Path

import pytest
from ordered.types import FrozenList, FrozenOrderedSet

from librarian.core.digests import Digest
from librarian.core.holds import Commit
from librarian.core.recordings import CodeStart, ModuleStart, Recording, ran
from librarian.core.symbols import SymbolId, extract
from librarian.shell.application import Librarian, record
from librarian.shell.infrastructure.graph import GraphStore
from librarian.shell.interfaces.recorder import Recorder
from tests.support import commit, init, repo_path, stage, symbol

SOURCE: Final = """RATE = 2


def double(value):
    return value * RATE


class Box:
    @property
    def size(self):
        return 1


def unused():
    return 0
"""
TEST: Final = """import pytest

from calc import double


@pytest.fixture
def value():
    return 3


def test_double(value):
    assert double(value) == 6
"""
UNCALLED: Final = """def test_nothing():
    assert True
"""
CALC: Final = repo_path("calc.py")
TEST_FILE: Final = repo_path("test_calc.py")


def _ran(*starts: CodeStart | ModuleStart) -> FrozenOrderedSet[SymbolId]:
    return ran(FrozenList(extract(CALC, SOURCE.encode()).values()), starts)


def test_code_maps_to_the_innermost_declaration_holding_its_first_line() -> (
    None
):
    assert _ran(CodeStart(CALC, 9)) == FrozenOrderedSet((
        symbol("calc.py::Box.size"),
        symbol("calc.py::<toplevel>"),
        symbol("calc.py::RATE"),
    ))


def test_module_code_maps_to_the_toplevel_and_constants() -> None:
    assert _ran(ModuleStart(CALC)) == FrozenOrderedSet((
        symbol("calc.py::<toplevel>"),
        symbol("calc.py::RATE"),
    ))


def test_code_outside_the_given_files_maps_to_nothing() -> None:
    assert not _ran(CodeStart(repo_path("other.py"), 1))


def _recording(*names: str) -> Recording:
    return Recording(
        TEST_FILE,
        Digest("digest"),
        Commit("commit"),
        FrozenOrderedSet(symbol(name) for name in names),
        FrozenOrderedSet(),
    )


def test_recordings_of_one_run_merge_and_a_new_run_replaces(
    tmp_path: Path,
) -> None:
    graph = GraphStore.open(tmp_path / "graph.db")
    graph.record("one", (_recording("calc.py::double"),))
    graph.record("one", (_recording("calc.py::unused"),))
    merged = graph.recording(TEST_FILE)
    graph.record("two", (_recording("calc.py::RATE"),))
    assert merged == _recording("calc.py::double", "calc.py::unused")
    assert graph.recording(TEST_FILE) == _recording("calc.py::RATE")


def _run_pytest(
    pytester: pytest.Pytester, test: str, run: str
) -> Recording | None:
    _ = pytester.makepyfile(test_calc=test)
    stage(pytester.path)
    commit(pytester.path, "test")
    librarian = Librarian.at(pytester.path, {})
    assert librarian is not None
    found = pytester.runpytest_inprocess(
        "test_calc.py", plugins=(Recorder(partial(record, librarian, run)),)
    )
    found.assert_outcomes(passed=1)
    return librarian.graph.recording(TEST_FILE)


def test_a_test_run_records_what_its_file_ran_and_a_rerun_replaces_it(
    pytester: pytest.Pytester,
) -> None:
    init(pytester.path)
    _ = pytester.makepyfile(calc=SOURCE)
    first = _run_pytest(pytester, TEST, "first")
    second = _run_pytest(pytester, UNCALLED, "second")
    assert first is not None
    assert first.symbols == FrozenOrderedSet((
        symbol("calc.py::<toplevel>"),
        symbol("calc.py::RATE"),
        symbol("calc.py::Box"),
        symbol("calc.py::double"),
        symbol("test_calc.py::<toplevel>"),
        symbol("test_calc.py::test_double"),
        symbol("test_calc.py::value"),
    ))
    assert second is not None
    assert second.symbols == FrozenOrderedSet((
        symbol("test_calc.py::<toplevel>"),
        symbol("test_calc.py::test_nothing"),
    ))
    assert second.content != first.content
