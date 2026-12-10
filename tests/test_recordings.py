from dataclasses import dataclass
from typing import Final, final
lazy from pathlib import Path

from ordered.types import FrozenList, FrozenOrderedSet

from librarian.core.recordings import CodeStart, ModuleStart, ran
from librarian.core.symbols import SymbolId, extract
from librarian.shell.application import Librarian, record
from tests.program import librarian_at
from tests.support import (
    commit,
    init,
    repo_path,
    stage,
    symbol,
    symbols,
    write_file,
)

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
MODULE: Final = "<module>"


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


@final
@dataclass(frozen=True, slots=True)
class FakeCode:
    co_filename: str
    co_name: str
    co_firstlineno: int


def _librarian(root: Path, test: str) -> Librarian:
    init(root)
    write_file(root, "calc.py", SOURCE)
    write_file(root, "test_calc.py", test)
    write_file(root, "data.json", "1")
    stage(root)
    commit(root, "test")
    return librarian_at(root)


def _codes(
    root: Path, path: str, *codes: tuple[str, int]
) -> FrozenList[FakeCode]:
    return FrozenList(
        FakeCode(str(root / path), name, line) for name, line in codes
    )


def _recorded(
    librarian: Librarian, run: str, *codes: FakeCode
) -> FrozenOrderedSet[SymbolId]:
    root = librarian.checkout.root
    record(librarian, run, {root / "test_calc.py": codes}, {})
    found = librarian.graph.recording(TEST_FILE)
    assert found is not None
    return found.symbols


def test_a_run_records_what_its_test_file_ran_and_the_data_it_opened(
    tmp_path: Path,
) -> None:
    librarian = _librarian(tmp_path, TEST)
    ran_codes = (
        *_codes(tmp_path, "calc.py", (MODULE, 1), ("Box", 8), ("double", 4)),
        *_codes(
            tmp_path,
            "test_calc.py",
            (MODULE, 1),
            ("value", 6),
            ("test_double", 11),
        ),
        *_codes(tmp_path.parent, "elsewhere.py", ("outside", 1)),
    )
    test = tmp_path / "test_calc.py"
    opened = (tmp_path / "data.json", tmp_path / "calc.py", tmp_path / "x")
    record(librarian, "first", {test: ran_codes}, {test: opened})
    found = librarian.graph.recording(TEST_FILE)
    assert found is not None
    assert found.symbols == FrozenOrderedSet(
        symbols(
            "calc.py::<toplevel>",
            "calc.py::RATE",
            "calc.py::Box",
            "calc.py::double",
            "test_calc.py::<toplevel>",
            "test_calc.py::test_double",
            "test_calc.py::value",
        )
    )
    assert found.opened == FrozenOrderedSet((repo_path("data.json"),))
    write_file(tmp_path, "test_calc.py", UNCALLED)
    stage(tmp_path)
    commit(tmp_path, "uncalled")
    rerun = _codes(tmp_path, "test_calc.py", (MODULE, 1), ("test_nothing", 1))
    assert _recorded(librarian, "second", *rerun) == FrozenOrderedSet(
        symbols("test_calc.py::<toplevel>", "test_calc.py::test_nothing")
    )
    second = librarian.graph.recording(TEST_FILE)
    assert second is not None
    assert second.content != found.content


def test_recordings_of_one_run_merge_and_a_new_run_replaces(
    tmp_path: Path,
) -> None:
    librarian = _librarian(tmp_path, TEST)
    _ = _recorded(librarian, "one", *_codes(tmp_path, "calc.py", ("double", 4)))
    merged = _recorded(
        librarian, "one", *_codes(tmp_path, "calc.py", ("unused", 14))
    )
    replaced = _recorded(
        librarian, "two", *_codes(tmp_path, "calc.py", (MODULE, 1))
    )
    assert sorted(map(str, merged)) == [
        "calc.py::<toplevel>",
        "calc.py::RATE",
        "calc.py::double",
        "calc.py::unused",
    ]
    assert replaced == FrozenOrderedSet(
        symbols("calc.py::<toplevel>", "calc.py::RATE")
    )
