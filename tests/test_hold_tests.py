from functools import partial
from typing import Final

import pytest
from ordered.types import FrozenList

from librarian.core.holds import Aspect
from librarian.shell.application import Librarian, record
from librarian.shell.interfaces.mcp import Tools, WriteItem
from librarian.shell.interfaces.recorder import Recorder
from tests.support import commit, init, stage

CALC: Final = """def double(value):
    return value * 2


def triple(value):
    return value * 3


def unused(value):
    return value
"""
DOUBLE: Final = """from calc import double, triple


def test_double():
    assert double(1) == 2


def never_run():
    return triple(1)
"""
TRIPLE: Final = """from calc import triple


def test_triple():
    assert triple(1) == 3
"""
STATIC: Final = """from calc import triple


def test_static():
    assert triple(2) == 6
"""


def _librarian(pytester: pytest.Pytester) -> Librarian:
    librarian = Librarian.at(pytester.path, {})
    assert librarian is not None
    return librarian


def _tools(pytester: pytest.Pytester) -> Tools:
    init(pytester.path)
    _ = (pytester.path / ".gitignore").write_text(
        "__pycache__/\n", encoding="utf-8"
    )
    _ = pytester.makepyfile(calc=CALC, test_double=DOUBLE, test_triple=TRIPLE)
    stage(pytester.path)
    commit(pytester.path, "tests")
    found = pytester.runpytest_inprocess(
        "test_double.py",
        "test_triple.py",
        plugins=(Recorder(partial(record, _librarian(pytester), "run")),),
    )
    found.assert_outcomes(passed=2)
    _ = pytester.makepyfile(test_static=STATIC)
    stage(pytester.path)
    return Tools(_librarian(pytester), "a")


def _body(symbol: str) -> FrozenList[WriteItem]:
    return FrozenList((WriteItem(symbol, Aspect.BODY),))


def test_a_body_hold_names_the_tests_that_ran_it_and_static_ones_that_reach_it(
    pytester: pytest.Pytester,
) -> None:
    claimed = _tools(pytester).claim(_body("calc.py::triple"))
    assert claimed.get("ok")
    assert claimed.get("tests") == FrozenList((
        "test_static.py",
        "test_triple.py",
    ))


def test_a_hold_on_a_symbol_no_test_runs_names_no_recorded_test(
    pytester: pytest.Pytester,
) -> None:
    claimed = _tools(pytester).claim(_body("calc.py::unused"))
    assert claimed.get("ok")
    assert claimed.get("tests") == FrozenList()
