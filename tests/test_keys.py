from typing import Final
lazy from pathlib import Path

from ordered.types import FrozenList, FrozenOrderedDict, FrozenOrderedSet

from librarian.core.keys import KeyReads, content_key, read_paths
from tests.support import stage
lazy from librarian.shell.application import Librarian

CHECK: Final = "lint"
SCOPE: Final = "src"
PINS: Final = FrozenOrderedDict[str, str]((
    ("ruff", "0.17.6"),
    ("pyright", "1.1"),
))
DIGESTS: Final = FrozenOrderedDict[str, str]((
    ("schema", "1a2b"),
    ("config", "3c4d"),
))
FILES: Final = FrozenOrderedDict[str, bytes]((("a.py", b"a"), ("b.py", b"b")))
READS: Final = KeyReads(
    FrozenList(("src/**/*.py",)), FrozenList(("lib/helper.py",)), PINS
)


def _write(root: Path, path: str, text: str) -> None:
    target = root / path
    target.parent.mkdir(parents=True, exist_ok=True)
    _ = target.write_text(text, encoding="utf-8")


def _tracked(found: Librarian) -> Librarian:
    root = found.checkout.root
    _write(root, "src/app.py", "app")
    _write(root, "src/deep/inner.py", "inner")
    _write(root, "lib/helper.py", "helper")
    _write(root, "lib/other.py", "other")
    stage(root)
    return found


def test_changing_a_globbed_file_changes_the_key(librarian: Librarian) -> None:
    found = _tracked(librarian)
    before = found.key(CHECK, SCOPE, READS)
    _write(found.checkout.root, "src/deep/inner.py", "changed")
    assert found.key(CHECK, SCOPE, READS) != before


def test_changing_a_listed_file_changes_the_key(librarian: Librarian) -> None:
    found = _tracked(librarian)
    before = found.key(CHECK, SCOPE, READS)
    _write(found.checkout.root, "lib/helper.py", "changed")
    assert found.key(CHECK, SCOPE, READS) != before


def test_changing_an_unread_file_keeps_the_key(librarian: Librarian) -> None:
    found = _tracked(librarian)
    before = found.key(CHECK, SCOPE, READS)
    _write(found.checkout.root, "lib/other.py", "changed")
    assert found.key(CHECK, SCOPE, READS) == before


def test_an_untracked_file_never_changes_the_key(librarian: Librarian) -> None:
    found = _tracked(librarian)
    before = found.key(CHECK, SCOPE, READS)
    _write(found.checkout.root, "src/new.py", "untracked")
    assert found.key(CHECK, SCOPE, READS) == before


def test_an_untracked_listed_path_is_not_read() -> None:
    reads = KeyReads(FrozenList(), FrozenList(("gone.py",)), PINS)
    assert (
        read_paths(FrozenList(("a.py",)), reads.globs, reads.modules)
        == FrozenList()
    )


def test_globs_match_tracked_paths_across_directories() -> None:
    tracked = FrozenList(("src/app.py", "src/deep/inner.py", "lib/other.py"))
    reads = KeyReads(FrozenList(("src/**/*.py",)), FrozenList(), PINS)
    assert read_paths(tracked, reads.globs, reads.modules) == FrozenList((
        "src/app.py",
        "src/deep/inner.py",
    ))


def test_glob_order_does_not_change_the_reads() -> None:
    tracked = FrozenList(("a.py", "b.md", "c.txt"))
    forward = KeyReads(FrozenList(("*.py", "*.md")), FrozenList(), PINS)
    backward = KeyReads(FrozenList(("*.md", "*.py")), FrozenList(), PINS)
    assert read_paths(tracked, forward.globs, forward.modules) == read_paths(
        tracked, backward.globs, backward.modules
    )


def test_file_pin_and_digest_order_do_not_change_the_key() -> None:
    files = FrozenOrderedDict[str, bytes](reversed(FILES.items()))
    pins = FrozenOrderedDict[str, str](reversed(PINS.items()))
    digests = FrozenOrderedDict[str, str](reversed(DIGESTS.items()))
    assert content_key(CHECK, SCOPE, FILES, PINS, DIGESTS) == content_key(
        CHECK, SCOPE, files, pins, digests
    )


def test_names_scopes_and_pins_separate_keys() -> None:
    keys = FrozenList((
        content_key(CHECK, SCOPE, FILES, PINS, DIGESTS),
        content_key("types", SCOPE, FILES, PINS, DIGESTS),
        content_key(CHECK, "tests", FILES, PINS, DIGESTS),
        content_key(
            CHECK, SCOPE, FILES, FrozenOrderedDict((("ruff", "1"),)), DIGESTS
        ),
    ))
    assert len(FrozenOrderedSet(keys)) == len(keys)
