from dataclasses import dataclass
from os import fspath
from pathlib import Path
from shlex import join
from shutil import which
from typing import Final, final
lazy from collections.abc import Iterable, Iterator, Sequence

import pytest
from ordered.types import FrozenList, FrozenOrderedDict, FrozenOrderedSet
from pygit2 import IndexEntry, Repository, discover_repository, init_repository

from librarian.core.indexers import INDEXERS, command_for
from librarian.core.keys import Tool, Version
from librarian.core.tree import RepoPath, parse_path
from librarian.shell.application import INDEXER_ENV, Librarian
from librarian.shell.interfaces.library import Keys
from tests.standards_reads import SCRIPT, Standing, template
from tools.standards_golden import (
    CHANGES,
    GOLDEN,
    GOLDEN_DATA,
    Golden,
    Pair,
    apply,
    materialise,
    revert,
    scratch_environment,
)
lazy from librarian.core.keys import Key
lazy from tests.standards_reads import Templated

SOURCE: Final = Path.home() / "projects" / "standards"
TRACKED_CHANGES: Final = FrozenList(("cli", "rust-tests"))
UNTRACKED: Final = "untracked"
MISSED_MODULES: Final = FrozenList((
    "__init__.py",
    "gates/manifests.py",
    "gates/rust.py",
    "rules/attribution.py",
    "rules/cargo_commands.py",
    "rules/drift.py",
    "rules/inputs.py",
    "rules/manifests.py",
    "rules/policy.py",
    "rules/public_items.py",
    "rules/scip.py",
    "rules/tool_output.py",
    "rules/unused_public.py",
    "rules/verdicts.py",
))
MISSED: Final = FrozenOrderedDict[str, FrozenOrderedSet[Pair]]((
    ("cli", FrozenOrderedSet[Pair]()),
    (
        "rust-tests",
        FrozenOrderedSet(
            Pair("mutation", f"packages/rust:src/standards_rust/{module}")
            for module in MISSED_MODULES
        ),
    ),
))
PYTHON_INDEXER: Final = next(
    indexer for indexer in INDEXERS if indexer.language == "python"
)

type Rekeyed = FrozenOrderedDict[str, FrozenOrderedSet[Pair]]


@final
@dataclass(frozen=True, slots=True)
class State:
    head: str
    status: FrozenOrderedDict[str, int]


@final
@dataclass(frozen=True, slots=True)
class Indexed:
    root: Path
    golden: Golden
    before: State


@final
@dataclass(frozen=True, slots=True)
class Keyed:
    keys: FrozenOrderedDict[Pair, Key]
    missing: FrozenList[Pair]


@final
@dataclass(frozen=True, slots=True)
class Compared:
    golden: Rekeyed
    librarian: Rekeyed
    missing: FrozenList[Pair]
    before: State
    after: State


def _golden() -> Golden:
    return GOLDEN_DATA.validate_json(GOLDEN.read_bytes())


def _state(source: Path) -> State:
    repository = Repository(str(source))
    return State(
        str(repository.head.target),
        FrozenOrderedDict(sorted(repository.status().items())),
    )


def _source(commit: str) -> Path:
    if discover_repository(str(SOURCE)) is None:
        pytest.skip(f"no standards checkout at {SOURCE}")
    match Repository(str(SOURCE)).get(commit):
        case None:
            pytest.skip(f"the standards checkout lacks commit {commit}")
        case _:
            return SOURCE


def _pins(root: Path) -> FrozenOrderedDict[Tool, Version]:
    text = (root / "tools.env").read_text(encoding="utf-8")
    return FrozenOrderedDict[Tool, Version](
        (Tool(name), Version(value))
        for line in text.splitlines()
        for name, _, value in (line.partition("="),)
        if value
    )


def _shebang(root: Path, path: str) -> bool:
    with (root / path).open("rb") as read:
        return read.readline().startswith(SCRIPT.encode())


def _listing(entries: Iterable[object]) -> FrozenOrderedDict[str, int]:
    return FrozenOrderedDict[str, int](
        (fspath(entry.path), int(entry.mode))
        for entry in entries
        if isinstance(entry, IndexEntry)
    )


def _modes(root: Path) -> FrozenOrderedDict[RepoPath, str]:
    listing = _listing(Repository(str(root)).index)
    return FrozenOrderedDict[RepoPath, str](
        (path, f"{mode:o} {_shebang(root, text)}")
        for text, mode in listing.items()
        if isinstance(path := parse_path(text), RepoPath)
    )


def _templated(
    standing: Standing, pairs: Sequence[Pair]
) -> FrozenOrderedDict[Pair, Templated | None]:
    return FrozenOrderedDict(
        (pair, template(standing, pair.check, pair.scope)) for pair in pairs
    )


def _keyed(root: Path, pairs: Sequence[Pair]) -> Keyed:
    keys = Keys.at(root)
    assert isinstance(keys, Keys)
    found = _templated(Standing(keys.tree, _pins(root), _modes(root)), pairs)
    return Keyed(
        FrozenOrderedDict(
            (pair, keys.key(made.check, made.scope, made.reads))
            for pair, made in found.items()
            if made is not None
        ),
        FrozenList(pair for pair, made in found.items() if made is None),
    )


def _rekeyed(before: Keyed, after: Keyed) -> FrozenOrderedSet[Pair]:
    return FrozenOrderedSet(
        pair for pair, key in before.keys.items() if after.keys.get(pair) != key
    )


def _changed(
    root: Path, pairs: Sequence[Pair], before: Keyed
) -> Iterator[tuple[str, FrozenOrderedSet[Pair]]]:
    for change in CHANGES:
        original = apply(root, change)
        after = _keyed(root, pairs)
        revert(root, change, original)
        yield change.name, _rekeyed(before, after)


def _indexer(root: Path) -> str:
    settings = (
        f"{name}={value}" for name, value in scratch_environment(root).items()
    )
    command = command_for(PYTHON_INDEXER, has_tsconfig=False, has_uv_lock=True)
    return f"{join(('env', *settings))} {command}"


def _indexed(root: Path) -> Path:
    librarian = Librarian.at(root, {INDEXER_ENV: _indexer(root)})
    assert librarian is not None
    _ = librarian.build_index()
    assert librarian.index.built() is not None
    return root


def _copy(source: Path, commit: str, work: Path) -> Path:
    bare = Path(init_repository(work / "bare.git", bare=True).path)
    objects = Path(Repository(str(source)).path) / "objects"
    _ = (bare / "objects" / "info" / "alternates").write_text(
        f"{objects}\n", encoding="utf-8"
    )
    return materialise(bare, commit, work / "copy")


@pytest.fixture(scope="session")
def indexed(tmp_path_factory: pytest.TempPathFactory) -> Indexed:
    if which("npx") is None:
        pytest.skip("npx is not on PATH to build the SCIP index")
    golden = _golden()
    source = _source(golden.commit)
    before = _state(source)
    root = _copy(source, golden.commit, tmp_path_factory.mktemp("standards"))
    return Indexed(_indexed(root), golden, before)


@pytest.fixture(scope="module")
def compared(indexed: Indexed) -> Compared:
    golden = indexed.golden
    before = _keyed(indexed.root, golden.pairs)
    return Compared(
        FrozenOrderedDict(
            (found.change.name, FrozenOrderedSet(found.rekeyed))
            for found in golden.changes
        ),
        FrozenOrderedDict(_changed(indexed.root, golden.pairs, before)),
        before.missing,
        indexed.before,
        _state(SOURCE),
    )


def _of(rekeyed: Rekeyed, change: str) -> FrozenOrderedSet[Pair]:
    return rekeyed.get(change, FrozenOrderedSet[Pair]())


def test_the_standards_checkout_is_unchanged(compared: Compared) -> None:
    assert compared.after == compared.before


def test_every_standards_check_has_a_template(compared: Compared) -> None:
    assert compared.missing == FrozenList[Pair]()


@pytest.mark.parametrize("change", TRACKED_CHANGES)
def test_librarian_rekeys_what_the_standards_rekey(
    compared: Compared, change: str
) -> None:
    assert _of(compared.librarian, change) == _of(
        compared.golden, change
    ) - _of(MISSED, change)


def test_an_untracked_file_rekeys_nothing(compared: Compared) -> None:
    assert _of(compared.librarian, UNTRACKED) == FrozenOrderedSet[Pair]()
