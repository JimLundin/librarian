from pathlib import PurePath
from sys import addaudithook
from typing import Final
lazy from collections.abc import Sequence
lazy from pathlib import Path

from ordered.types import FrozenList, FrozenOrderedDict, FrozenOrderedSet

from librarian.core.digests import Digest
from librarian.core.keys import (
    CheckName,
    InputName,
    KeySession,
    Part,
    Reads,
    Scope,
    Tool,
    Version,
    content_key,
)
from librarian.core.selection import Exactly, OfLanguage, Under, Union
from librarian.core.tree import ROOT, Directory, InvalidPath, Language, RepoPath
from tests.support import repo_path, stage, tracked_directory, tracked_file
lazy from librarian.core.keys import Key
lazy from librarian.core.selection import Selection
lazy from librarian.shell.application import Librarian

CHECK: Final = CheckName("lint")
SCOPE: Final = Scope(repo_path("src"), None)
PINS: Final = FrozenOrderedDict[Tool, Version]((
    (Tool("ruff"), Version("0.17.6")),
    (Tool("pyright"), Version("1.1")),
))
INPUTS: Final = FrozenOrderedDict[InputName, Digest]((
    (InputName("schema"), Digest("1a2b")),
    (InputName("config"), Digest("3c4d")),
))
EVERYTHING: Final[Selection] = Under(Directory(ROOT, FrozenList()))
READS: Final = Reads(EVERYTHING, PINS, INPUTS)
FILES: Final = FrozenOrderedDict[RepoPath, Digest]((
    (repo_path("a.py"), Digest("1a")),
    (repo_path("b.py"), Digest("2b")),
))


def _write(root: Path, path: str, text: str) -> None:
    target = root / path
    target.parent.mkdir(parents=True, exist_ok=True)
    _ = target.write_text(text, encoding="utf-8")


def _session(found: Librarian) -> KeySession:
    session = found.keys()
    assert not isinstance(session, InvalidPath)
    return session


def _reads(session: KeySession) -> Reads:
    tree = session.tree
    return Reads(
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


def _key(found: Librarian) -> Key:
    session = _session(found)
    return session.key(CHECK, SCOPE, _reads(session))


def _tracked(found: Librarian) -> Librarian:
    root = found.checkout.root
    _write(root, "src/app.py", "app")
    _write(root, "src/deep/inner.py", "inner")
    _write(root, "lib/helper.py", "helper")
    _write(root, "lib/other.py", "other")
    stage(root)
    return found


def _opened(
    root: PurePath, event: str, args: Sequence[object]
) -> FrozenList[str]:
    match (event, args):
        case ("open", (str() | PurePath() as path, *_)) if PurePath(
            path
        ).is_relative_to(root):
            return FrozenList((PurePath(path).relative_to(root).as_posix(),))
        case _:
            return FrozenList()


def _watched(root: PurePath) -> Sequence[str]:
    opened: list[str] = []
    addaudithook(lambda event, args: opened.extend(_opened(root, event, args)))
    return opened


def test_a_session_reads_each_edited_file_once(librarian: Librarian) -> None:
    found = _tracked(librarian)
    root = found.checkout.root
    _write(root, "src/app.py", "edited")
    _write(root, "lib/helper.py", "edited")
    opened = _watched(root)
    session = _session(found)
    for scope in ("src", "lib", "tests"):
        _ = session.key(CHECK, Scope(repo_path(scope), None), _reads(session))
    assert sorted(opened) == ["lib/helper.py", "src/app.py"]


def test_a_session_reads_nothing_after_it_opens(librarian: Librarian) -> None:
    found = _tracked(librarian)
    root = found.checkout.root
    session = _session(found)
    before = session.key(CHECK, SCOPE, _reads(session))
    _write(root, "src/app.py", "edited after opening")
    opened = _watched(root)
    assert session.key(CHECK, SCOPE, _reads(session)) == before
    assert not opened


def test_equal_contents_key_equally_whatever_is_staged(
    librarian: Librarian,
) -> None:
    found = _tracked(librarian)
    _write(found.checkout.root, "lib/helper.py", "changed")
    edited = _key(found)
    stage(found.checkout.root)
    assert _key(found) == edited


def test_equal_selections_over_equal_content_key_equally(
    librarian: Librarian,
) -> None:
    found = _tracked(librarian)
    assert _key(found) == _key(found)


def test_changing_a_selected_nested_file_changes_the_key(
    librarian: Librarian,
) -> None:
    found = _tracked(librarian)
    before = _key(found)
    _write(found.checkout.root, "src/deep/inner.py", "changed")
    assert _key(found) != before


def test_changing_a_listed_file_changes_the_key(librarian: Librarian) -> None:
    found = _tracked(librarian)
    before = _key(found)
    _write(found.checkout.root, "lib/helper.py", "changed")
    assert _key(found) != before


def test_changing_an_unselected_file_keeps_the_key(
    librarian: Librarian,
) -> None:
    found = _tracked(librarian)
    before = _key(found)
    _write(found.checkout.root, "lib/other.py", "changed")
    assert _key(found) == before


def test_an_untracked_file_never_changes_the_key(librarian: Librarian) -> None:
    found = _tracked(librarian)
    before = _key(found)
    _write(found.checkout.root, "src/new.py", "untracked")
    assert _key(found) == before


def test_file_pin_and_input_order_do_not_change_the_key() -> None:
    reads = Reads(
        EVERYTHING,
        FrozenOrderedDict[Tool, Version](reversed(PINS.items())),
        FrozenOrderedDict[InputName, Digest](reversed(INPUTS.items())),
    )
    files = FrozenOrderedDict[RepoPath, Digest](reversed(FILES.items()))
    assert content_key(CHECK, SCOPE, FILES, READS) == content_key(
        CHECK, SCOPE, files, reads
    )


def test_checks_scopes_parts_pins_and_inputs_separate_keys() -> None:
    src = repo_path("src")
    keys = FrozenList((
        content_key(CHECK, SCOPE, FILES, READS),
        content_key(CheckName("types"), SCOPE, FILES, READS),
        content_key(CHECK, Scope(repo_path("tests"), None), FILES, READS),
        content_key(CHECK, Scope(src, Part(ROOT)), FILES, READS),
        content_key(CHECK, Scope(src, Part(src)), FILES, READS),
        content_key(
            CHECK,
            SCOPE,
            FILES,
            Reads(
                EVERYTHING,
                FrozenOrderedDict(((Tool("ruff"), Version("1")),)),
                INPUTS,
            ),
        ),
        content_key(CHECK, SCOPE, FILES, Reads(EVERYTHING, PINS)),
    ))
    assert len(FrozenOrderedSet(keys)) == len(keys)
