from pathlib import Path
from typing import Final

import pytest
from std.collections import FrozenList, FrozenOrderedDict, FrozenOrderedSet

from librarian.core.digests import Digest
from librarian.core.holds import (
    Aspect,
    CheckRun,
    Claim,
    Intent,
    Read,
    fingerprint,
)
from librarian.core.keys import CheckName, KeySession, Scope
from librarian.core.resync import Since
from librarian.core.scip import NO_CONTENTS
from librarian.core.selection import (
    Exactly,
    Graph,
    Settings,
    import_graph,
    select,
)
from librarian.core.settings import (
    ROOT_KEY,
    ConfigKey,
    InvalidKeyPath,
    Item,
    KeyPath,
    Named,
    Setting,
    config_settings,
    key_path,
)
from librarian.core.tree import ROOT, file_tree
from librarian.shell.application import Librarian
from librarian.shell.manifests import read_config
from tests.fakes import (
    EMPTY_INDEX,
    FakeGraph,
    FakeHolds,
    FakeIndex,
    FakeWorktree,
)
from tests.support import regular, repo_path, tracked_file
lazy from librarian.core.keys import Key
lazy from librarian.core.settings import SettingDigests

PYPROJECT: Final = "pyproject.toml"
CONFIG: Final = """\
[project]
name = "demo"

[tool.ruff]
line-length = 80

[tool.importlinter]
root_package = "demo"
"""
LINTER_EDITED: Final = CONFIG.replace(
    'root_package = "demo"', 'root_package = "other"'
)
REFORMATTED: Final = """\
[tool.importlinter]
root_package    =    'demo'

[tool]
ruff = { line-length = 80 }

[project]
name = "demo"
"""
LOCK: Final = """\
[[package]]
name = "ruff"
version = "0.1"

[[package]]
name = "pydantic"
version = "2.0"
"""
TWICE: Final = LOCK + '\n[[package]]\nname = "ruff"\nversion = "0.2"\n'
RUN: Final = CheckRun(
    check=CheckName("lint"),
    scope=Scope(path=ROOT, part=None),
    pins=FrozenOrderedDict(),
)
TREE: Final = file_tree(FrozenList((repo_path(PYPROJECT), repo_path("a.py"))))


def _path(text: str) -> KeyPath:
    found = key_path(text)
    assert isinstance(found, KeyPath)
    return found


def _named(*names: str) -> KeyPath:
    return KeyPath(
        parts=FrozenList(Named(name=ConfigKey(name)) for name in names)
    )


def _settings(text: str, path: str = PYPROJECT) -> SettingDigests:
    return config_settings(
        read_config(repo_path(path), text=text), content=Digest("whole")
    )


def _session(text: str) -> KeySession:
    return KeySession(
        tree=TREE,
        graph=Graph.of(
            import_graph((), tree=TREE),
            symbols=(),
            edges=(),
            settings=FrozenOrderedDict((
                (repo_path(PYPROJECT), _settings(text)),
            )),
        ),
        digests=FrozenOrderedDict(((repo_path(PYPROJECT), regular(text)),)),
    )


def _under(under: str) -> Settings:
    return Settings(
        of=Exactly(file=tracked_file(TREE, PYPROJECT)), under=_path(under)
    )


def _reading(under: str) -> Claim:
    selection = _under(under)
    return Claim(
        holder=RUN,
        writes=FrozenList(),
        reads=FrozenList((Read(selection=selection, aspect=Aspect.BODY),)),
        intent=Intent("check"),
    )


def _key(under: str, *, session: KeySession) -> Key:
    return fingerprint(_reading(under), session=session)


def test_a_key_path_names_tables_items_and_quoted_keys() -> None:
    assert _path('tool.ruff.lint.per-file-ignores."tests/**"') == _named(
        "tool", "ruff", "lint", "per-file-ignores", "tests/**"
    )
    assert _path("package[zope.interface].version") == KeyPath(
        parts=FrozenList((
            Named(name=ConfigKey("package")),
            Item(name=ConfigKey("zope.interface")),
            Named(name=ConfigKey("version")),
        ))
    )
    assert key_path("") == ROOT_KEY


@pytest.mark.parametrize(
    "text", FrozenList(("a..b", "a.", ".a", "a[", "a b", "a[]"))
)
def test_a_malformed_key_path_is_refused(text: str) -> None:
    assert key_path(text) == InvalidKeyPath(text=text)


@pytest.mark.parametrize(
    "text",
    FrozenList((
        "tool.ruff",
        'tool."tests/**"',
        "package[ruff].version",
        "[x]",
    )),
)
def test_a_key_path_renders_as_it_parses(text: str) -> None:
    assert str(_path(text)) == text


def test_reformatting_a_config_changes_no_setting() -> None:
    assert _settings(REFORMATTED) == _settings(CONFIG)


def test_a_json_config_digests_its_values_whatever_their_order() -> None:
    assert _settings('{"b": [1, 2], "a": {"c": null}}', "x.json") == (
        _settings('{\n  "a": {"c": null},\n  "b": [1, 2]\n}', "x.json")
    )


def test_named_array_entries_are_items() -> None:
    assert FrozenList(_settings(LOCK, "uv.lock")) == FrozenList((
        _path("package[ruff].name"),
        _path("package[ruff].version"),
        _path("package[pydantic].name"),
        _path("package[pydantic].version"),
    ))


def test_entries_sharing_a_name_are_one_setting() -> None:
    assert FrozenList(_settings(TWICE, "uv.lock")) == FrozenList((
        _path("package[ruff]"),
        _path("package[pydantic].name"),
        _path("package[pydantic].version"),
    ))


def test_an_unreadable_config_is_one_setting_of_its_content() -> None:
    assert _settings("[tool", PYPROJECT) == FrozenOrderedDict((
        (ROOT_KEY, Digest("whole")),
    ))


def test_settings_select_what_lies_at_or_below_the_path() -> None:
    session = _session(CONFIG)
    found = select(
        _under("tool.importlinter"), tree=session.tree, graph=session.graph
    )
    assert found == FrozenOrderedSet((
        Setting(
            file=tracked_file(TREE, PYPROJECT),
            path=_path("tool.importlinter.root_package"),
        ),
    ))


def test_a_path_inside_a_value_selects_the_value() -> None:
    session = _session(CONFIG)
    found = select(
        _under("project.name.deeper"), tree=session.tree, graph=session.graph
    )
    assert FrozenList(found) == FrozenList((
        Setting(file=tracked_file(TREE, PYPROJECT), path=_path("project.name")),
    ))


def test_an_edit_changes_only_keys_that_read_the_changed_setting() -> None:
    before, after = _session(CONFIG), _session(LINTER_EDITED)
    assert _key("tool.importlinter", session=before) != _key(
        "tool.importlinter", session=after
    )
    assert _key("tool.ruff", session=before) == _key("tool.ruff", session=after)


def test_reformatting_changes_no_key() -> None:
    assert _key("tool", session=_session(CONFIG)) == _key(
        "tool", session=_session(REFORMATTED)
    )


def test_adding_a_setting_under_the_path_changes_the_key() -> None:
    grown = CONFIG + "\n[tool.importlinter.extra]\nkey = 1\n"
    assert _key("tool.importlinter", session=_session(CONFIG)) != _key(
        "tool.importlinter", session=_session(grown)
    )


def _librarian(worktree: FakeWorktree) -> Librarian:
    return Librarian(
        checkout=worktree,
        holds=FakeHolds(),
        graph=FakeGraph(),
        index=FakeIndex(stored=NO_CONTENTS),
        indexer=EMPTY_INDEX,
        indexers="",
    )


def _opened(librarian: Librarian, *, since: Since | None = None) -> KeySession:
    found = librarian.keys(since=since)
    assert isinstance(found, KeySession)
    return found


def test_refreshed_keys_read_the_edited_config() -> None:
    worktree = FakeWorktree(
        Path("/repo"), FrozenOrderedDict(((PYPROJECT, CONFIG), ("a.py", "")))
    )
    librarian = _librarian(worktree)
    before = _opened(librarian)
    worktree.write(PYPROJECT, LINTER_EDITED.encode())
    worktree.stage()
    after = _opened(
        librarian,
        since=Since(
            session=before, changed=FrozenOrderedSet((repo_path(PYPROJECT),))
        ),
    )
    assert after.graph.settings == _session(LINTER_EDITED).graph.settings
    assert before.graph.settings == _session(CONFIG).graph.settings
