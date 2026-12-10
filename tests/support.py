from dataclasses import dataclass
from time import monotonic, sleep
from typing import Final, final
lazy from collections.abc import Callable, Mapping
lazy from pathlib import Path

from ordered.types import FrozenList, FrozenOrderedSet
from pygit2 import Repository, Signature, init_repository

from librarian.core.leases import Mode, Request
from librarian.core.symbols import SymbolId, parse_symbol_id
from librarian.core.tree import Directory, File, RepoPath, parse_path
from librarian.core.writes import WRITE, WriteRequest
from librarian.shell.application import INDEXER_ENV, Librarian
from tests.scip_fixtures import CALLER, billing_index
lazy from librarian.core.check import Decision
lazy from librarian.core.tree import FileTree
lazy from librarian.shell.infrastructure.index import IndexFiles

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

BUILD: Final = (
    '[build-system]\nrequires = ["uv_build"]\nbuild-backend = "uv_build"\n'
)
PACKAGE: Final = f'[project]\nname = "pkg"\nversion = "0.1.0"\nrequires-python = ">=3.12"\n\n{BUILD}'
PACKAGE_LOCK: Final = """\
version = 1
revision = 5
requires-python = ">=3.12"

[[package]]
name = "pkg"
version = "0.1.0"
source = { editable = "." }
"""


def write_file(root: Path, path: str, text: str) -> None:
    target = root / path
    target.parent.mkdir(parents=True, exist_ok=True)
    _ = target.write_text(text)


def python_package(root: Path, files: Mapping[str, str]) -> None:
    init(root)
    write_file(root, ".gitignore", ".venv/\n")
    write_file(root, "pyproject.toml", PACKAGE)
    write_file(root, "uv.lock", PACKAGE_LOCK)
    for path, text in files.items():
        write_file(root, path, text)
    stage(root)
    commit(root, "init")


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


def requests(mode: Mode, *symbol_ids: SymbolId) -> FrozenList[Request]:
    return FrozenList(Request(sid, mode) for sid in symbol_ids)


def dependents(
    found: Librarian, symbol_id: SymbolId
) -> FrozenOrderedSet[SymbolId]:
    return FrozenOrderedSet(edge.src for edge in found.dependents(symbol_id))


def dependencies(
    found: Librarian, symbol_id: SymbolId
) -> FrozenOrderedSet[SymbolId]:
    return FrozenOrderedSet(edge.dst for edge in found.dependencies(symbol_id))


def named(found: Librarian, *paths: str) -> FrozenOrderedSet[str]:
    return FrozenOrderedSet(
        path
        for path in paths
        for symbol in found.symbols(path)
        if not found.graph.is_exact(symbol.id)
    )


def edit(
    found: Librarian, agent: str, path: str, old: bytes, new: bytes
) -> Decision:
    target = found.checkout.root / path
    _ = target.write_bytes(old)
    decision = found.check_write(
        WriteRequest(
            WRITE,
            target,
            str(found.checkout.root),
            agent,
            {"file_path": str(target), "content": new.decode()},
        )
    )
    assert decision is not None
    return decision


def librarian_at(repo: Path, indexers: str = "") -> Librarian:
    found = Librarian.at(repo, {INDEXER_ENV: indexers})
    assert found is not None
    return found


def synced(repo: Path, indexers: str = "") -> Librarian:
    found = librarian_at(repo, indexers)
    _ = found.build_index() if indexers else None
    _ = found.refresh()
    return found


def until(condition: Callable[[], bool]) -> bool:
    deadline = monotonic() + SETTLE_SECONDS
    while not condition() and monotonic() < deadline:
        sleep(SETTLE_POLL)
    return condition()


def settled(index: IndexFiles) -> bool:
    return until(lambda: index.built() is not None)


def index_of(repo: Path) -> IndexFiles:
    return librarian_at(repo).index


def write_index(repo: Path, data: bytes) -> None:
    found = librarian_at(repo)
    index = found.index
    _ = index.path.write_bytes(data)
    _ = index.write_meta(
        None, (), found.checkout.contents(index.indexed_paths())
    )


TESTS: Final = """\
from billing import Invoice


def test_amount():
    assert Invoice().amount() == 0


def helper():
    return 1
"""


def make_repo(repo: Path, *, with_index: bool = True) -> Path:
    _ = (repo / "caller.py").write_text(CALLER)
    (repo / "tests").mkdir()
    _ = (repo / "tests/test_billing.py").write_text(TESTS)
    stage(repo)
    if with_index:
        write_index(repo, billing_index())
    return repo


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
