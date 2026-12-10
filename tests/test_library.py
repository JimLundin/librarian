from typing import Final
lazy from pathlib import Path

from ordered.types import FrozenList, FrozenOrderedDict

from librarian.core.digests import Digest
from librarian.core.holds import CheckRun, Claim, Intent
from librarian.core.keys import CheckName, InputName, Part, Scope, Tool, Version
from librarian.core.selection import (
    Closure,
    Exactly,
    ImportedBy,
    Imports,
    OfRole,
    Under,
    Union,
)
from librarian.core.tree import Role
from librarian.shell.interfaces.library import Keys
from tests.scip_fixtures import index
from tests.support import (
    init,
    librarian_at,
    repo_path,
    stage,
    tracked_file,
    write_index,
)
lazy from librarian.core.keys import Key
lazy from librarian.core.selection import Selection

CHECK: Final = CheckName("lint")
SCOPE: Final = Scope(repo_path("src"), None)
PINS: Final = FrozenOrderedDict[Tool, Version]((
    (Tool("ruff"), Version("0.17.6")),
))
RUN: Final = CheckRun(CHECK, SCOPE, PINS)
SOURCES: Final = (
    ("a.py", "from b import f\n\n\ndef g():\n    return f()\n"),
    ("b.py", "def f():\n    return 1\n"),
    ("tests/test_a.py", "from a import g\n\n\ndef test_g():\n    g()\n"),
)


def _repo(root: Path) -> Path:
    root.mkdir()
    init(root)
    (root / "tests").mkdir()
    for path, text in SOURCES:
        _ = (root / path).write_text(text, encoding="utf-8")
    stage(root)
    write_index(root, index())
    return root


def _keys(root: Path) -> Keys:
    found = Keys.at(root)
    assert isinstance(found, Keys)
    return found


def _exactly(keys: Keys, *texts: str) -> Union:
    return Union(
        FrozenList(Exactly(tracked_file(keys.tree, text)) for text in texts)
    )


def _module(keys: Keys) -> Selection:
    seed = _exactly(keys, "a.py")
    return Union(
        FrozenList((seed, Closure(Imports(seed, Under(keys.tree.root)))))
    )


def _reaching(keys: Keys) -> Selection:
    module = _module(keys)
    tests = OfRole(
        Closure(ImportedBy(module, Under(keys.tree.root))), Role.TEST
    )
    return Union(FrozenList((module, tests)))


def _claim(run: CheckRun, reads: Selection) -> Claim:
    return Claim(run, FrozenList(), reads, Intent("check"))


def _key(keys: Keys, selection: Selection) -> Key:
    return keys.key(_claim(RUN, selection))


def test_keys_outside_a_repository_is_none(tmp_path: Path) -> None:
    assert Keys.at(tmp_path) is None


def test_a_module_reads_what_it_imports(tmp_path: Path) -> None:
    keys = _keys(_repo(tmp_path / "repo"))
    assert _key(keys, _module(keys)) == _key(
        keys, _exactly(keys, "a.py", "b.py")
    )


def test_tests_that_reach_add_the_tests_importing_the_module(
    tmp_path: Path,
) -> None:
    keys = _keys(_repo(tmp_path / "repo"))
    assert _key(keys, _reaching(keys)) == _key(keys, Under(keys.tree.root))


def test_keys_at_refreshes_the_graph(tmp_path: Path) -> None:
    root = _repo(tmp_path / "repo")
    _ = _keys(root)
    assert librarian_at(root).refresh().files.parsed == 0


def test_many_keys_refresh_the_graph_once(tmp_path: Path) -> None:
    root = _repo(tmp_path / "repo")
    keys = _keys(root)
    _ = (root / "b.py").write_text("def f():\n    return 2\n", encoding="utf-8")
    selection = _reaching(keys)
    for _ in range(3):
        _ = _key(keys, selection)
    assert librarian_at(root).refresh().files.parsed == 1


def _digested(keys: Keys, digest: Digest) -> Key:
    inputs = FrozenOrderedDict(((InputName("schema"), digest),))
    run = CheckRun(CHECK, SCOPE, PINS, inputs)
    return keys.key(_claim(run, _exactly(keys, "a.py")))


def test_an_input_digest_changes_the_key(tmp_path: Path) -> None:
    keys = _keys(_repo(tmp_path / "repo"))
    first = _digested(keys, Digest("1a2b"))
    assert _digested(keys, Digest("1a2b")) == first
    assert _digested(keys, Digest("3c4d")) != first


def test_a_scope_in_a_part_keys_apart_from_one_without(tmp_path: Path) -> None:
    keys = _keys(_repo(tmp_path / "repo"))
    reads = _exactly(keys, "a.py")
    path = repo_path("tests")
    alone = CheckRun(CHECK, Scope(path, None), PINS)
    within = CheckRun(CHECK, Scope(path, Part(path)), PINS)
    assert keys.key(_claim(alone, reads)) != keys.key(_claim(within, reads))
