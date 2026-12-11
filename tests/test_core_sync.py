import hashlib
from typing import Final

from standards_runtime.collections import FrozenList, FrozenOrderedDict

from librarian.core.sync import (
    FileStat,
    NameRow,
    ReadFile,
    StoredFile,
    changed,
    graphed,
    parsed,
    read_files,
    removed,
    to_read,
    touched,
)
from tests.support import repo_path, symbols

OLD: Final = FileStat(1, 10)
NEW: Final = FileStat(2, 10)
GROWN: Final = FileStat(1, 11)


def stored(path: str, digest: str) -> StoredFile:
    return StoredFile(path, digest, OLD.mtime_ns, OLD.size)


def read(path: str, data: bytes) -> ReadFile:
    return ReadFile(path, hashlib.sha256(data).hexdigest(), NEW, data)


def test_only_files_of_a_known_language_are_graphed() -> None:
    paths = ("a.py", "README.md", "b.rs", "c.tsx", "Makefile")
    assert graphed(paths) == FrozenList(("a.py", "b.rs", "c.tsx"))


def test_read_files_hash_what_was_read_and_skip_what_was_not() -> None:
    stale = FrozenOrderedDict({"a.py": NEW, "gone.py": NEW})
    contents = FrozenOrderedDict({"a.py": b"x"})
    assert read_files(stale, contents) == FrozenList((read("a.py", b"x"),))


def test_stored_files_missing_from_disk_are_removed() -> None:
    files = FrozenOrderedDict({
        "a.py": stored("a.py", "1"),
        "b.py": stored("b.py", "2"),
    })
    assert removed(files, FrozenOrderedDict({"a.py": OLD})) == FrozenList((
        "b.py",
    ))


def test_new_files_and_files_whose_stat_moved_are_read() -> None:
    files = FrozenOrderedDict({
        "same.py": stored("same.py", "1"),
        "moved.py": stored("moved.py", "2"),
        "grown.py": stored("grown.py", "3"),
    })
    present = FrozenOrderedDict({
        "same.py": OLD,
        "moved.py": NEW,
        "grown.py": GROWN,
        "new.py": OLD,
    })
    assert to_read(files, present) == FrozenOrderedDict({
        "moved.py": NEW,
        "grown.py": GROWN,
        "new.py": OLD,
    })


def test_read_files_split_into_changed_and_only_touched() -> None:
    same = read("same.py", b"x")
    edited = read("edited.py", b"y")
    new = read("new.py", b"z")
    files = FrozenOrderedDict({
        "same.py": stored("same.py", same.hash),
        "edited.py": stored("edited.py", "stale"),
    })
    batch = FrozenList((same, edited, new))
    assert changed(files, batch) == FrozenList((edited, new))
    assert touched(files, batch) == FrozenList((same,))


def test_a_stored_file_reports_its_stat() -> None:
    assert stored("a.py", "1").stat == OLD


def test_a_parsed_file_lists_its_symbols_and_the_names_they_use() -> None:
    source = b"def f():\n    return g()\n"
    path = repo_path("a.py")
    found = parsed(path, source)
    function, toplevel = symbols("a.py::f", "a.py::<toplevel>")
    assert [symbol.id for symbol in found.symbols] == [function, toplevel]
    assert found.names == FrozenList((NameRow(function, "g", path),))
