from typing import Final

from standards_runtime.collections import FrozenList, FrozenOrderedDict, FrozenOrderedSet

from librarian.core.digests import Digest
from librarian.core.symbols import (
    Function,
    Position,
    Span,
    SymbolId,
    read_symbol_id,
)
from tools.measure import (
    Miss,
    Report,
    Row,
    Run,
    body_of,
    defined_at,
    file_row,
    new_misses,
    node_symbol,
    row,
)

NO_DIGEST: Final = Digest("")


def _function(text: str, start: int, name: int, end: int) -> Function:
    return Function(
        id=read_symbol_id(text),
        parent=None,
        span=Span(
            start=Position(line=start, column=0),
            end=Position(line=end, column=0),
        ),
        name_at=Position(line=name, column=4),
        signature=NO_DIGEST,
        body=NO_DIGEST,
    )


OUTER: Final = _function("src/a.py::outer", 3, 4, 12)
INNER: Final = _function("src/a.py::outer.inner", 6, 6, 8)
FUNCTIONS: Final = FrozenList((OUTER, INNER))
A: Final = read_symbol_id("src/a.py::a")
B: Final = read_symbol_id("src/a.py::b")
C: Final = read_symbol_id("src/a.py::c")
TEST: Final = read_symbol_id("tests/test_a.py::test_a")


def _ids(*symbols: SymbolId) -> FrozenOrderedSet[SymbolId]:
    return FrozenOrderedSet(symbols)


def test_a_body_line_maps_to_the_innermost_function() -> None:
    assert body_of(FUNCTIONS, 7) == INNER
    assert body_of(FUNCTIONS, 9) == OUTER


def test_header_lines_belong_to_the_enclosing_body() -> None:
    assert body_of(FUNCTIONS, 6) == OUTER
    assert body_of(FUNCTIONS, 4) is None


def test_a_first_line_from_decorator_to_name_finds_the_definition() -> None:
    assert defined_at(FUNCTIONS, 3) == OUTER
    assert defined_at(FUNCTIONS, 6) == INNER
    assert defined_at(FUNCTIONS, 7) is None


def test_a_node_id_names_its_test_without_parameters() -> None:
    assert node_symbol("tests/test_a.py::Case::test_a[1-2]") == read_symbol_id(
        "tests/test_a.py::Case.test_a"
    )


def test_the_tally_counts_never_run_and_traces_misses() -> None:
    callers = FrozenOrderedDict(((C, FrozenOrderedSet(("src/a.py:5",))),))
    assert row("t", _ids(A, B), _ids(B, C), callers) == Row(
        "t", 2, 2, 1, FrozenList((Miss(str(C), FrozenList(("src/a.py:5",))),))
    )


def test_a_file_row_unions_its_tests_and_leaves_them_out() -> None:
    other = read_symbol_id("tests/test_a.py::test_b")
    runs = FrozenList((
        Run(TEST, _ids(A, other), _ids(A), FrozenOrderedDict()),
        Run(other, _ids(B), _ids(TEST, C), FrozenOrderedDict()),
    ))
    assert file_row(TEST.path, runs) == Row(
        "tests/test_a.py", 2, 2, 1, FrozenList((Miss(str(C), FrozenList()),))
    )


def test_compare_lists_only_misses_new_in_the_second_tree() -> None:
    old = Miss(str(A), FrozenList())
    new = Miss(str(B), FrozenList(("src/a.py:2",)))
    before = Report(
        FrozenList((Row("t", 1, 1, 0, FrozenList((old,))),)), FrozenList()
    )
    after = Report(
        FrozenList((Row("t", 1, 2, 0, FrozenList((old, new))),)), FrozenList()
    )
    assert new_misses(before, after) == FrozenList((
        f"test t: {B} <- src/a.py:2",
    ))
