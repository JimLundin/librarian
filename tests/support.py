from dataclasses import dataclass
from time import monotonic, sleep
from typing import Final, final
lazy from collections.abc import Callable, Mapping
lazy from pathlib import Path

from ordered.types import FrozenList
from pygit2 import Repository, Signature, init_repository

from librarian.core.digests import Digest
from librarian.core.symbols import (
    Class,
    Function,
    Position,
    Span,
    SymbolId,
    parse_symbol_id,
)
from librarian.core.tree import Directory, File, RepoPath, parse_path
lazy from librarian.core.tree import FileTree

SETTLE_SECONDS: Final = 30.0
SETTLE_POLL: Final = 0.05
BILLING: Final = '''\
import math

RATE = 0.25


def total(items):
    return sum(i.price for i in items)


class Invoice:
    """An invoice."""

    currency = "SEK"

    def amount(self):
        return total(self.items)

    @property
    def vat(self):
        return self.amount() * RATE
'''


def write_file(root: Path, path: str, text: str) -> None:
    target = root / path
    target.parent.mkdir(parents=True, exist_ok=True)
    _ = target.write_text(text)


@final
@dataclass(frozen=True, slots=True)
class FakeClock:
    now: float = 1_000_000.0

    def __call__(self) -> float:
        return self.now


def init(root: Path) -> None:
    _ = init_repository(root)


def stage(root: Path, *paths: str) -> None:
    index = Repository(root).index
    index.add_all(list(paths))
    index.write()


def commit(root: Path, message: str) -> None:
    repository = Repository(root)
    author = Signature("t", "t@example.com")
    parents = [] if repository.head_is_unborn else [repository.head.target]
    _ = repository.create_commit(
        "HEAD", author, author, message, repository.index.write_tree(), parents
    )


def entry[K, V](mapping: Mapping[K, V], key: K) -> V:
    value = mapping.get(key)
    assert value is not None
    return value


def symbol(text: str) -> SymbolId:
    parsed = parse_symbol_id(text)
    assert isinstance(parsed, SymbolId)
    return parsed


def symbols(*texts: str) -> FrozenList[SymbolId]:
    return FrozenList(map(symbol, texts))


def function_named(text: str) -> Function:
    return Function(
        symbol(text),
        None,
        Span(Position(1, 0), Position(2, 0)),
        Position(1, 4),
        Digest("signature"),
        Digest("body"),
    )


def class_named(text: str) -> Class:
    return Class(
        symbol(text),
        None,
        Span(Position(1, 0), Position(2, 0)),
        Position(1, 6),
        Digest("signature"),
        Digest("body"),
    )


def until(condition: Callable[[], bool]) -> bool:
    deadline = monotonic() + SETTLE_SECONDS
    while not condition() and monotonic() < deadline:
        sleep(SETTLE_POLL)
    return condition()


TESTS: Final = """\
from billing import Invoice


def test_amount():
    assert Invoice().amount() == 0


def helper():
    return 1
"""


def repo_path(text: str) -> RepoPath:
    parsed = parse_path(text)
    assert isinstance(parsed, RepoPath)
    return parsed


def tracked_file(tree: FileTree, text: str) -> File:
    found = tree.file(repo_path(text))
    assert isinstance(found, File)
    return found


def tracked_directory(tree: FileTree, text: str) -> Directory:
    found = tree.directory(repo_path(text))
    assert isinstance(found, Directory)
    return found


IMPLICIT_MODULE: Final = "src/pkg/implicit.py"
