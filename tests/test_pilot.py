from pathlib import Path
from typing import Final

from std.collections import FrozenList, FrozenOrderedDict, FrozenOrderedSet

from librarian.core.digests import Digest
from librarian.core.imports import WHOLE_MODULE, Ecosystem, ThirdParty
from librarian.core.keys import Key, KeySession
from librarian.core.lockfiles import Configs
from librarian.core.selection import Graph, import_graph
from librarian.core.settings import config_settings
from librarian.core.symbols import extract
from librarian.core.tree import file_tree
from librarian.shell.interfaces.library import Keys
from librarian.shell.manifests import read_config
from tests.fakes import FakeApplication, FakeOpener
from tests.support import PROVENANCE, regular, repo_path, tracked_file
from tools.pilot import (
    RUFF,
    TYPES,
    Changes,
    Keyed,
    Outcome,
    Paths,
    Report,
    RuffConfig,
    Skipped,
    Step,
    Subject,
    called_function,
    changed,
    governing,
    imports_module,
    key_paths,
    keyed,
    module_bodies,
    outcomes,
    render,
    ruff_config_for,
    ruff_value_changed,
    subjects_of,
    usage_note,
    using_lines,
    version_bumped,
    with_no_op,
)

SOURCE: Final = """\
import b


def f(x: int) -> int:
    if x:
        return g(
            x,
        )
    return 1


def unused() -> None:
    pass
"""
CALLER: Final = "from a import f\n\n\ndef test_f() -> None:\n    f(1)\n"
PYPROJECT: Final = """\
[tool.ruff]
line-length = 80

[tool.ruff.lint.per-file-ignores]
"tests/**" = ["S101"]

[tool.importlinter]
root_package = "a"
"""
LOCK: Final = '[[package]]\nname = "b"\nversion = "1"\n'


def _keyed(*pairs: tuple[str, str]) -> FrozenOrderedDict[str, Key]:
    return FrozenOrderedDict((subject, Key(key)) for subject, key in pairs)


def _set(*subjects: str) -> FrozenOrderedSet[str]:
    return FrozenOrderedSet(subjects)


def test_the_nearest_pyproject_at_or_above_a_file_governs_it() -> None:
    configs = FrozenOrderedDict[str, str]((
        ("pyproject.toml", "root"),
        ("packages/a/pyproject.toml", "a"),
    ))
    assert governing("packages/a/src/m.py", configs=configs) == "a"
    assert governing("packages/b/m.py", configs=configs) == "root"
    assert governing("m.py", configs=FrozenOrderedDict[str, str]()) is None


def test_a_given_ruff_config_governs_every_file() -> None:
    configs = FrozenOrderedDict[str, str]((
        ("packages/a/pyproject.toml", "a"),
        ("config/pyproject.toml", "given"),
    ))
    assert (
        ruff_config_for(
            "packages/a/m.py", configs=configs, given="config/pyproject.toml"
        )
        == "given"
    )


def test_without_a_given_config_the_nearest_ruff_table_governs() -> None:
    configs = FrozenOrderedDict[str, str]((
        ("packages/a/pyproject.toml", "a"),
        ("config/pyproject.toml", "config"),
    ))
    assert (
        ruff_config_for("packages/a/m.py", configs=configs, given=None) == "a"
    )
    assert ruff_config_for("checks/m.py", configs=configs, given=None) is None


def test_the_only_ruff_table_governs_files_with_none_above() -> None:
    configs = FrozenOrderedDict[str, str]((("config/pyproject.toml", "only"),))
    assert ruff_config_for("checks/m.py", configs=configs, given=None) == "only"


def test_changed_names_the_subjects_whose_key_differs_appears_or_goes() -> None:
    before: Keyed = FrozenOrderedDict((
        (RUFF, _keyed(("a", "1"), ("b", "2"), ("gone", "3"))),
    ))
    after: Keyed = FrozenOrderedDict((
        (RUFF, _keyed(("a", "1"), ("b", "9"), ("new", "4"))),
    ))
    assert changed(before, after=after) == FrozenOrderedDict((
        (RUFF, _set("b", "gone", "new")),
    ))


def test_an_outcome_holds_only_when_exactly_the_expected_subjects_changed() -> (
    None
):
    found: Changes = FrozenOrderedDict((
        (RUFF, _set("a", "b")),
        (TYPES, _set()),
    ))
    expected: Changes = FrozenOrderedDict(((RUFF, _set("a", "c")),))
    ruff, types = outcomes(found, expected=expected)
    assert not ruff.held
    assert ruff.unexpected == _set("b")
    assert ruff.missed == _set("c")
    assert types.held


def _subjects(path: str, source: str) -> FrozenList[Subject]:
    tree = file_tree(FrozenList((repo_path(path),)))
    file = tracked_file(tree, path)
    return FrozenList(
        Subject(file=file, symbol=symbol)
        for symbol in extract(repo_path(path), source=source.encode()).values()
    )


def test_the_edited_function_is_a_top_level_source_function_called_elsewhere() -> (
    None
):
    subjects = FrozenList((
        *_subjects("tests/test_a.py", CALLER),
        *_subjects("a.py", SOURCE),
    ))
    texts = FrozenOrderedDict[str, str]((
        ("a.py", SOURCE),
        ("tests/test_a.py", CALLER),
    ))
    found = called_function(subjects, texts=texts)
    assert found is not None
    assert str(found.id) == "a.py::f"
    assert (
        called_function(
            subjects, texts=FrozenOrderedDict[str, str]((("a.py", SOURCE),))
        )
        is None
    )


def test_module_bodies_are_the_top_levels_of_the_listed_files() -> None:
    subjects = FrozenList((
        *_subjects("tests/test_a.py", CALLER),
        *_subjects("a.py", SOURCE),
    ))
    assert module_bodies(subjects, files=("tests/test_a.py",)) == _set(
        "tests/test_a.py::<toplevel>"
    )


def test_a_no_op_goes_after_the_functions_last_line_at_its_indent() -> None:
    function = called_function(
        _subjects("a.py", SOURCE),
        texts=FrozenOrderedDict[str, str]((("b.py", "f(1)"),)),
    )
    assert function is not None
    edited = with_no_op(SOURCE, after=function.span.end.line)
    assert "\n    return 1\n    _ = None\n\n" in edited
    before = FrozenOrderedDict(
        (str(subject.id), subject.symbol)
        for subject in _subjects("a.py", SOURCE)
    )
    after = FrozenOrderedDict(
        (str(subject.id), subject.symbol)
        for subject in _subjects("a.py", edited)
    )
    assert before.keys() == after.keys()


def test_a_module_is_imported_only_by_import_statements_naming_it() -> None:
    assert imports_module("import pytest\n", module="pytest")
    assert imports_module(
        "def f() -> None:\n    from pytest import fixture\n", module="pytest"
    )
    assert imports_module("lazy from pytest import mark\n", module="pytest")
    assert imports_module("import pytest.mark\n", module="pytest")
    assert not imports_module("import pytest_cov\n", module="pytest")
    assert not imports_module(
        'CASE = """\nimport pytest\n"""\n', module="pytest"
    )
    assert not imports_module("from .pytest import x\n", module="pytest")


USES: Final = """\
import pytest as pt
from pytest import fixture

CASE = "pytest.mark"


@fixture
def f() -> None:
    pt.skip()


def g() -> None:
    pass
"""


def test_uses_are_the_lines_naming_what_a_module_import_bound() -> None:
    assert using_lines(USES, module="pytest") == FrozenOrderedSet((7, 9))
    assert using_lines(USES, module="hypothesis") == FrozenOrderedSet[int]()


def test_the_usage_note_counts_changed_subjects_that_use_the_module() -> None:
    note = usage_note(
        _set("a", "b", "c"), using=_set("b", "z"), module="pytest"
    )
    assert "Of the 3 changed type keys, 1 belong" in note
    assert "the other 2 change only" in note


def test_the_first_integer_under_tool_ruff_is_bumped() -> None:
    edited = ruff_value_changed(PYPROJECT)
    assert edited == PYPROJECT.replace("line-length = 80", "line-length = 81")
    assert (
        ruff_value_changed("[tool.ruff]\npreview = true\n[x]\ny = 1\n") is None
    )
    assert ruff_value_changed("[project]\nname = 1\n") is None


def test_only_the_named_packages_version_is_bumped() -> None:
    assert version_bumped(LOCK, package="b") == LOCK.replace('"1"', '"1.post1"')
    assert version_bumped(LOCK, package="c") is None


def _configured(pyproject: str, lock: str) -> Keys:
    texts = FrozenOrderedDict((
        ("pyproject.toml", pyproject),
        ("uv.lock", lock),
    ))
    tree = file_tree(FrozenList(map(repo_path, (*texts, "a.py"))))
    found = FrozenList(
        extract(repo_path("a.py"), source=SOURCE.encode()).values()
    )
    graph = Graph.of(
        import_graph((), tree=tree),
        symbols=found,
        edges=(),
        configs=Configs.of(
            FrozenOrderedDict(
                (
                    repo_path(path),
                    config_settings(
                        read_config(repo_path(path), text=text),
                        content=Digest(text),
                    ),
                )
                for path, text in texts.items()
            ),
            imports=FrozenOrderedDict((
                (
                    repo_path("a.py"),
                    FrozenOrderedDict((
                        (
                            ThirdParty(ecosystem=Ecosystem.PYTHON, name="b"),
                            WHOLE_MODULE,
                        ),
                    )),
                ),
            )),
        ),
    )
    digests = FrozenOrderedDict((
        (repo_path("a.py"), regular("1a")),
        *((repo_path(path), regular(text)) for path, text in texts.items()),
    ))
    session = KeySession(
        tree=tree, graph=graph, digests=digests, provenance=PROVENANCE
    )
    opened = Keys.at(
        Path("/repo"),
        open_application=FakeOpener(
            application=FakeApplication(session=session)
        ),
    )
    assert isinstance(opened, Keys)
    return opened


def _paths() -> Paths:
    paths = key_paths()
    assert isinstance(paths, Paths)
    return paths


def _keyed_with(keys: Keys) -> Keyed:
    config = RuffConfig(
        pyproject=tracked_file(keys.tree, "pyproject.toml"), ignores=True
    )
    governed = FrozenOrderedDict[str, RuffConfig]((("a.py", config),))
    return keyed(keys, governed=governed, paths=_paths()).keyed


def _changes(before: Keys, *, after: Keys) -> FrozenOrderedDict[str, int]:
    found = changed(_keyed_with(before), after=_keyed_with(after))
    return FrozenOrderedDict(
        (check, len(subjects)) for check, subjects in found.items()
    )


def test_a_ruff_setting_changes_every_ruff_key_and_no_type_key() -> None:
    before = _configured(PYPROJECT, LOCK)
    after = _configured(ruff_value_changed(PYPROJECT) or "", LOCK)
    subjects = len(subjects_of(before))
    assert _changes(before, after=after) == FrozenOrderedDict((
        (RUFF, subjects),
        (TYPES, 0),
    ))


def test_an_unrelated_table_changes_no_key() -> None:
    before = _configured(PYPROJECT, LOCK)
    after = _configured(PYPROJECT.replace('"a"', '"z"'), LOCK)
    assert _changes(before, after=after) == FrozenOrderedDict((
        (RUFF, 0),
        (TYPES, 0),
    ))


def test_a_lock_bump_changes_the_type_keys_of_importing_files_only() -> None:
    before = _configured(PYPROJECT, LOCK)
    after = _configured(PYPROJECT, version_bumped(LOCK, package="b") or "")
    subjects = len(subjects_of(before))
    assert _changes(before, after=after) == FrozenOrderedDict((
        (RUFF, 0),
        (TYPES, subjects),
    ))


def test_the_report_marks_failed_expectations_and_skipped_edits() -> None:
    report = Report(
        checkout="standards",
        revision="abc1234",
        files=2,
        subjects=5,
        opened=1.25,
        keying=FrozenOrderedDict(((RUFF, 2.0), (TYPES, 30.0))),
        steps=FrozenList((
            Step(
                title="Body edit",
                expectation="only f",
                outcomes=FrozenList((
                    Outcome(
                        check=TYPES,
                        changed=_set("a.py::f", "b.py::g"),
                        expected=_set("a.py::f"),
                    ),
                )),
                refresh=0.5,
                rekey=3.0,
            ),
            Skipped(title="Lock", reason="no entry"),
        )),
    )
    lines = render(report).splitlines()
    assert "| 1. Body edit | **failed** |" in lines
    assert "| 2. Lock | skipped |" in lines
    assert "  - unexpected: `b.py::g`" in lines
    assert "Skipped: no entry." in lines
