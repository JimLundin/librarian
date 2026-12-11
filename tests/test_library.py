from pathlib import Path
from typing import Final

from standards_runtime.collections import FrozenList, FrozenOrderedDict

from librarian.core.digests import Digest
from librarian.core.holds import CheckRun
from librarian.core.keys import (
    CheckName,
    InputName,
    KeySession,
    Part,
    Scope,
    Tool,
    Version,
)
from librarian.core.selection import (
    Closure,
    Exactly,
    FileImport,
    Graph,
    ImportedBy,
    Imports,
    OfRole,
    Under,
    Union,
    import_graph,
)
from librarian.core.tree import InvalidPath, Role, file_tree, parse_paths
from librarian.shell.interfaces.library import Keys
from tests.fakes import UNTRACKED, FakeApplication, FakeOpener, call
from tests.support import repo_path, tracked_file
lazy from librarian.core.keys import Key
lazy from librarian.core.selection import Selection

ROOT: Final = Path("/repo")
CHECK: Final = CheckName("lint")
FILES: Final = (("a.py", "1a"), ("b.py", "2b"), ("tests/test_a.py", "3c"))


SCOPE: Final = Scope(path=repo_path("src"), part=None)
PINS: Final = FrozenOrderedDict[Tool, Version]((
    (Tool("ruff"), Version("0.17.6")),
))
RUN: Final = CheckRun(check=CHECK, scope=SCOPE, pins=PINS)


def _session() -> KeySession:
    paths = parse_paths(FrozenList(path for path, _ in FILES))
    assert not isinstance(paths, InvalidPath)
    tree = file_tree(paths)
    imports = import_graph(
        FrozenList((
            FileImport(path="a.py", target="b.py"),
            FileImport(path="tests/test_a.py", target="a.py"),
        )),
        tree=tree,
    )
    digests = FrozenOrderedDict(
        (repo_path(path), Digest(digest)) for path, digest in FILES
    )
    return KeySession(
        tree=tree,
        graph=Graph.of(imports, symbols=(), edges=()),
        digests=digests,
    )


def _opened(application: FakeApplication) -> Keys:
    found = Keys.at(ROOT, open_application=FakeOpener(application=application))
    assert isinstance(found, Keys)
    return found


def _keys() -> Keys:
    return _opened(FakeApplication(session=_session()))


def _exactly(keys: Keys, *texts: str) -> Union:
    return Union(
        parts=FrozenList(
            Exactly(file=tracked_file(keys.tree, text)) for text in texts
        )
    )


def _module(keys: Keys) -> Selection:
    seed = _exactly(keys, "a.py")
    return Union(
        parts=FrozenList((
            seed,
            Closure(
                step=Imports(of=seed, within=Under(directory=keys.tree.root))
            ),
        ))
    )


def _reaching(keys: Keys) -> Selection:
    module = _module(keys)
    tests = OfRole(
        of=Closure(
            step=ImportedBy(of=module, within=Under(directory=keys.tree.root))
        ),
        role=Role.TEST,
    )
    return Union(parts=FrozenList((module, tests)))


def _key(keys: Keys, selection: Selection) -> Key:
    return keys.key(RUN, reads=selection)


def test_keys_outside_a_repository_is_none() -> None:
    assert Keys.at(ROOT, open_application=FakeOpener(application=None)) is None


def test_keys_on_an_untracked_tree_are_refused() -> None:
    assert (
        Keys.at(
            ROOT, open_application=FakeOpener(application=FakeApplication())
        )
        == UNTRACKED
    )


def test_a_module_reads_what_it_imports() -> None:
    keys = _keys()
    assert _key(keys, _module(keys)) == _key(
        keys, _exactly(keys, "a.py", "b.py")
    )


def test_tests_that_reach_add_the_tests_importing_the_module() -> None:
    keys = _keys()
    assert _key(keys, _reaching(keys)) == _key(
        keys, Under(directory=keys.tree.root)
    )


def test_keys_at_refreshes_the_graph_then_opens_a_session() -> None:
    application = FakeApplication(session=_session())
    opener = FakeOpener(application=application)
    _ = Keys.at(ROOT, open_application=opener)
    (opened,) = opener.opened
    start, _ = opened.arguments
    assert start == ROOT
    assert application.log.calls == FrozenList((call("refresh"), call("keys")))


def test_many_keys_refresh_the_graph_once() -> None:
    application = FakeApplication(session=_session())
    keys = _opened(application)
    selection = _reaching(keys)
    for _ in range(3):
        _ = _key(keys, selection)
    assert application.log.calls == FrozenList((call("refresh"), call("keys")))


def _digested(keys: Keys, digest: Digest) -> Key:
    inputs = FrozenOrderedDict(((InputName("schema"), digest),))
    run = CheckRun(check=CHECK, scope=SCOPE, pins=PINS, inputs=inputs)
    return keys.key(run, reads=_exactly(keys, "a.py"))


def test_an_input_digest_changes_the_key() -> None:
    keys = _keys()
    first = _digested(keys, Digest("1a2b"))
    assert _digested(keys, Digest("1a2b")) == first
    assert _digested(keys, Digest("3c4d")) != first


def test_a_scope_in_a_part_keys_apart_from_one_without() -> None:
    keys = _keys()
    reads = _exactly(keys, "a.py")
    path = repo_path("tests")
    alone = CheckRun(check=CHECK, scope=Scope(path=path, part=None), pins=PINS)
    within = CheckRun(
        check=CHECK, scope=Scope(path=path, part=Part(path=path)), pins=PINS
    )
    assert keys.key(alone, reads=reads) != keys.key(within, reads=reads)
