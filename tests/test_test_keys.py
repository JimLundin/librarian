from functools import partial
from typing import Final
lazy from collections.abc import Mapping

import pytest
from ordered.types import FrozenList, FrozenOrderedDict, FrozenOrderedSet

from librarian.core.edges import EdgeKind
from librarian.core.holds import CheckRun
from librarian.core.keys import CheckName, Scope, Tool, Version
from librarian.core.selection import (
    Closure,
    Defines,
    Exactly,
    Under,
    Union,
    Uses,
)
from librarian.shell.application import Librarian, index_stale, record
from librarian.shell.interfaces.library import Keys
from librarian.shell.interfaces.recorder import Recorder
from tests.support import commit, init, repo_path, stage, tracked_file
lazy from librarian.core.keys import Key

RUN: Final = CheckRun(
    CheckName("tests"),
    Scope(repo_path("tests"), None),
    FrozenOrderedDict(((Tool("pytest"), Version("9")),)),
)
CALC: Final = """class Base:
    kind = "base"

    def name(self):
        return "base"


class Box(Base):
    def size(self):
        return 1


class Plain(Base):
    pass


def double(value):
    return value * 2


def triple(value):
    return value * 3
"""
BOX: Final = """from calc import Box


def test_box():
    assert Box().size() == 1
    assert Box().name() == "base"
"""
PLAIN: Final = """from calc import Plain


def test_plain():
    assert Plain().name() == "base"
"""
DOUBLE: Final = """from calc import double


def test_double():
    assert double(1) == 2
"""
TRIPLE: Final = """from calc import triple


def test_triple():
    assert triple(1) == 3
"""
DATA: Final = """from pathlib import Path


def test_data():
    assert Path(__file__).with_name("data.json").read_text() == "1"
"""
TESTS: Final = FrozenOrderedDict((
    ("test_box", BOX),
    ("test_plain", PLAIN),
    ("test_double", DOUBLE),
    ("test_triple", TRIPLE),
    ("test_data", DATA),
))
NAMES: Final = FrozenList(TESTS)


def _repo(pytester: pytest.Pytester) -> None:
    init(pytester.path)
    _ = (pytester.path / ".gitignore").write_text(
        "__pycache__/\n", encoding="utf-8"
    )
    _ = pytester.makepyfile(calc=CALC, **TESTS)
    _ = (pytester.path / "data.json").write_text("1", encoding="utf-8")


def _recorded(pytester: pytest.Pytester) -> None:
    _repo(pytester)
    stage(pytester.path)
    commit(pytester.path, "tests")
    librarian = Librarian.at(pytester.path, {})
    assert librarian is not None
    found = pytester.runpytest_inprocess(
        *(f"{name}.py" for name in NAMES),
        plugins=(Recorder(partial(record, librarian, "run")),),
    )
    found.assert_outcomes(passed=len(NAMES))


def _keys(pytester: pytest.Pytester) -> Keys:
    found = Keys.at(pytester.path)
    assert isinstance(found, Keys)
    return found


def _test_keys(pytester: pytest.Pytester) -> FrozenOrderedDict[str, Key]:
    librarian = Librarian.at(pytester.path, {})
    assert librarian is not None
    _ = librarian.build_index()
    return _keyed(_keys(pytester))


def _keyed(keys: Keys) -> FrozenOrderedDict[str, Key]:
    return FrozenOrderedDict(
        (name, keys.test_key(RUN, tracked_file(keys.tree, f"{name}.py")))
        for name in NAMES
    )


def _rewritten(pytester: pytest.Pytester, before: str, after: str) -> None:
    path = pytester.path / "calc.py"
    _ = path.write_text(
        path.read_text(encoding="utf-8").replace(before, after),
        encoding="utf-8",
    )
    stage(pytester.path)


def _written(pytester: pytest.Pytester, name: str, text: str) -> None:
    _ = (pytester.path / name).write_text(text, encoding="utf-8")
    stage(pytester.path)


def _changed(
    before: Mapping[str, Key], after: Mapping[str, Key]
) -> FrozenOrderedSet[str]:
    return FrozenOrderedSet(
        name for name, key in after.items() if before.get(name) != key
    )


def test_a_body_change_rekeys_exactly_the_tests_that_ran_it(
    pytester: pytest.Pytester,
) -> None:
    _recorded(pytester)
    before = _test_keys(pytester)
    _rewritten(pytester, "value * 3", "value * 4")
    assert _changed(before, _test_keys(pytester)) == FrozenOrderedSet((
        "test_triple",
    ))


def test_an_override_rekeys_the_tests_that_ran_the_inherited_method(
    pytester: pytest.Pytester,
) -> None:
    _recorded(pytester)
    before = _test_keys(pytester)
    _rewritten(
        pytester, "    pass\n", '    def name(self):\n        return "plain"\n'
    )
    assert _changed(before, _test_keys(pytester)) == FrozenOrderedSet((
        "test_box",
        "test_plain",
    ))


def test_a_class_attribute_rekeys_the_tests_that_ran_its_methods(
    pytester: pytest.Pytester,
) -> None:
    _recorded(pytester)
    before = _test_keys(pytester)
    _rewritten(pytester, 'kind = "base"', 'kind = "root"')
    assert _changed(before, _test_keys(pytester)) == FrozenOrderedSet((
        "test_box",
        "test_plain",
    ))


def test_a_data_file_no_test_opens_rekeys_nothing(
    pytester: pytest.Pytester,
) -> None:
    _recorded(pytester)
    before = _test_keys(pytester)
    _written(pytester, "unread.json", "2")
    assert not _changed(before, _test_keys(pytester))


def test_a_changed_data_file_rekeys_only_the_test_that_opened_it(
    pytester: pytest.Pytester,
) -> None:
    _recorded(pytester)
    before = _test_keys(pytester)
    _written(pytester, "data.json", "2")
    assert _changed(before, _test_keys(pytester)) == FrozenOrderedSet((
        "test_data",
    ))


def _static(keys: Keys, test: str) -> Key:
    exactly = Exactly(tracked_file(keys.tree, test))
    uses = Uses(
        Defines(exactly),
        Defines(Under(keys.tree.root)),
        FrozenOrderedSet(EdgeKind),
    )
    return keys.key(RUN, Union(FrozenList((exactly, Closure(uses)))))


def test_a_test_without_a_recording_is_keyed_by_its_static_claim(
    pytester: pytest.Pytester,
) -> None:
    _repo(pytester)
    stage(pytester.path)
    keys = _keys(pytester)
    test = tracked_file(keys.tree, "test_double.py")
    assert keys.test_key(RUN, test) == _static(keys, "test_double.py")


def test_a_test_with_a_stale_recording_is_keyed_by_its_static_claim(
    pytester: pytest.Pytester,
) -> None:
    _recorded(pytester)
    fresh = _keys(pytester)
    recorded = fresh.test_key(RUN, tracked_file(fresh.tree, "test_double.py"))
    assert recorded != _static(fresh, "test_double.py")
    _ = (pytester.path / "test_double.py").write_text(
        DOUBLE + "\n\ndef test_more():\n    pass\n", encoding="utf-8"
    )
    stage(pytester.path)
    keys = _keys(pytester)
    test = tracked_file(keys.tree, "test_double.py")
    assert keys.test_key(RUN, test) == _static(keys, "test_double.py")


def test_recorded_tests_key_on_a_stale_index_as_on_a_rebuilt_one(
    pytester: pytest.Pytester,
) -> None:
    _recorded(pytester)
    before = _test_keys(pytester)
    _rewritten(pytester, "value * 3", "value * 4")
    commit(pytester.path, "edit")
    librarian = Librarian.at(pytester.path, {})
    assert librarian is not None
    keys = Keys.opened(librarian)
    assert isinstance(keys, Keys)
    stale = _keyed(keys)
    assert not librarian.index.log_path.exists()
    assert index_stale(librarian, ())
    assert stale == _test_keys(pytester) != before
