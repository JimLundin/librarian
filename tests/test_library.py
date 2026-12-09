from typing import Final
lazy from collections.abc import Sequence
lazy from pathlib import Path

from ordered.types import FrozenList, FrozenOrderedDict

from librarian.shell.interfaces.library import Keys, Reads
from tests.scip_fixtures import index
from tests.support import init, librarian_at, stage, write_index

CHECK: Final = "lint"
SCOPE: Final = "src"
PINS: Final = FrozenOrderedDict[str, str]((("ruff", "0.17.6"),))
SOURCES: Final = (
    ("a.py", "from b import f\n\n\ndef g():\n    return f()\n"),
    ("b.py", "def f():\n    return 1\n"),
    ("tests/test_a.py", "from a import g\n\n\ndef test_g():\n    g()\n"),
)


def _reads(
    files: Sequence[str], modules: Sequence[str], *, tests: bool = False
) -> Reads:
    return Reads(FrozenList(files), FrozenList(modules), tests, PINS)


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
    assert found is not None
    return found


def test_keys_outside_a_repository_is_none(tmp_path: Path) -> None:
    assert Keys.at(tmp_path) is None


def test_a_module_reads_what_it_imports(tmp_path: Path) -> None:
    keys = _keys(_repo(tmp_path / "repo"))
    assert keys.key(CHECK, SCOPE, _reads((), ("a.py",))) == keys.key(
        CHECK, SCOPE, _reads(("a.py", "b.py"), ())
    )


def test_tests_that_reach_add_the_tests_importing_the_module(
    tmp_path: Path,
) -> None:
    keys = _keys(_repo(tmp_path / "repo"))
    assert keys.key(CHECK, SCOPE, _reads((), ("a.py",), tests=True)) == (
        keys.key(CHECK, SCOPE, _reads(("*.py", "tests/*.py"), ()))
    )


def test_keys_at_refreshes_the_graph(tmp_path: Path) -> None:
    root = _repo(tmp_path / "repo")
    _ = _keys(root)
    assert librarian_at(root).refresh().files.parsed == 0


def test_many_keys_refresh_the_graph_once(tmp_path: Path) -> None:
    root = _repo(tmp_path / "repo")
    keys = _keys(root)
    _ = (root / "b.py").write_text("def f():\n    return 2\n", encoding="utf-8")
    reads = _reads((), ("a.py",), tests=True)
    for _ in range(3):
        _ = keys.key(CHECK, SCOPE, reads)
    assert librarian_at(root).refresh().files.parsed == 1


def _digested(digest: str) -> Reads:
    return Reads(
        FrozenList(("a.py",)),
        FrozenList(),
        tests_that_reach=False,
        pins=PINS,
        digests=FrozenOrderedDict[str, str]((("schema", digest),)),
    )


def test_a_digest_changes_the_key(tmp_path: Path) -> None:
    keys = _keys(_repo(tmp_path / "repo"))
    first = keys.key(CHECK, SCOPE, _digested("1a2b"))
    assert keys.key(CHECK, SCOPE, _digested("1a2b")) == first
    assert keys.key(CHECK, SCOPE, _digested("3c4d")) != first
