from dataclasses import dataclass
from typing import Final, final
lazy from pathlib import Path

from ordered.types import FrozenList, FrozenOrderedDict, FrozenOrderedSet

from librarian.core.keys import Reads, content_key
from librarian.core.selection import Exactly, OfLanguage, Under, Union
from librarian.core.tree import FileTree, InvalidPath, Language
from tests.support import stage, tracked_directory, tracked_file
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


def _write(root: Path, path: str, text: str) -> None:
    target = root / path
    target.parent.mkdir(parents=True, exist_ok=True)
    _ = target.write_text(text, encoding="utf-8")


@final
@dataclass(frozen=True, slots=True)
class Keyed:
    librarian: Librarian
    tree: FileTree

    def key(self) -> str:
        tree = self.tree
        reads = Reads(
            Union(
                FrozenList((
                    OfLanguage(
                        Under(tracked_directory(tree, "src")), Language.PYTHON
                    ),
                    Exactly(tracked_file(tree, "lib/helper.py")),
                ))
            ),
            PINS,
        )
        return self.librarian.key(CHECK, SCOPE, reads, tree)

    def write(self, path: str, text: str) -> None:
        _write(self.librarian.checkout.root, path, text)


def _tracked(found: Librarian) -> Keyed:
    root = found.checkout.root
    _write(root, "src/app.py", "app")
    _write(root, "src/deep/inner.py", "inner")
    _write(root, "lib/helper.py", "helper")
    _write(root, "lib/other.py", "other")
    stage(root)
    tree = found.checkout.tree()
    assert not isinstance(tree, InvalidPath)
    return Keyed(found, tree)


def test_changing_a_selected_nested_file_changes_the_key(
    librarian: Librarian,
) -> None:
    found = _tracked(librarian)
    before = found.key()
    found.write("src/deep/inner.py", "changed")
    assert found.key() != before


def test_changing_a_listed_file_changes_the_key(librarian: Librarian) -> None:
    found = _tracked(librarian)
    before = found.key()
    found.write("lib/helper.py", "changed")
    assert found.key() != before


def test_changing_an_unread_file_keeps_the_key(librarian: Librarian) -> None:
    found = _tracked(librarian)
    before = found.key()
    found.write("lib/other.py", "changed")
    assert found.key() == before


def test_an_untracked_file_never_changes_the_key(librarian: Librarian) -> None:
    found = _tracked(librarian)
    before = found.key()
    found.write("src/new.py", "untracked")
    assert found.key() == before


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
