from dataclasses import dataclass
from shutil import which
from time import monotonic, sleep
from typing import Final, final
lazy from collections.abc import Callable, Mapping, Sequence
lazy from pathlib import Path

import pytest
from ordered.types import FrozenList, FrozenOrderedDict, FrozenOrderedSet
from pygit2 import Repository, Signature, init_repository

from librarian.core.claims import ClaimResult, Edit, Terms
from librarian.core.digests import Digest
from librarian.core.holds import AgentName, Aspect, Intent
from librarian.core.selection import files_of, select
from librarian.core.symbols import (
    Class,
    Function,
    Position,
    Span,
    SymbolId,
    parse_symbol_id,
)
from librarian.core.tree import (
    Directory,
    File,
    InvalidPath,
    RepoPath,
    parse_path,
)
from librarian.core.writes import WRITE, WriteRequest
from librarian.shell.application import INDEXER_ENV, Librarian
from tests.scip_fixtures import CALLER, billing_index
lazy from librarian.core.check import Decision
lazy from librarian.core.selection import Selection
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


def claim(
    found: Librarian,
    agent: str,
    aspect: Aspect,
    *symbol_ids: SymbolId,
    reads: Sequence[SymbolId] = (),
) -> ClaimResult:
    targets = found.resolve(FrozenList(symbol_ids))
    widening = found.resolve(FrozenList(reads))
    assert isinstance(targets, FrozenOrderedDict)
    assert isinstance(widening, FrozenOrderedDict)
    edits = FrozenList(Edit(target, aspect) for target in targets.values())
    terms = Terms(edits, FrozenList(widening.values()), Intent(""))
    return found.claim(AgentName(agent), terms)


def read(found: Librarian, agent: str, *symbol_ids: SymbolId) -> ClaimResult:
    return claim(found, agent, Aspect.BODY, reads=symbol_ids)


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


def selected_files(found: Librarian, selection: Selection) -> FrozenList[File]:
    session = found.keys()
    assert not isinstance(session, InvalidPath)
    return FrozenList(files_of(select(selection, session.tree, session.graph)))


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


NEEDS_INDEXER: Final = pytest.mark.skipif(
    which("npx") is None or which("uv") is None, reason="needs npx and uv"
)

IMPLICIT_MODULE: Final = "src/pkg/implicit.py"
IMPLICIT_SOURCE: Final = """\
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Annotated, Final, Optional, Union


class Plain:
    def __init__(self, n: int) -> None:
        self.n = n

    def __str__(self) -> str:
        return "p"

    def __repr__(self) -> str:
        return "r"

    @property
    def size(self) -> int:
        return self.n

    def describe(self) -> str:
        return str(self)


@dataclass
class Data:
    n: int

    def __post_init__(self) -> None:
        self.n += 0


class Child(Plain):
    pass


class Shown:
    def __repr__(self) -> str:
        return "s"


def build() -> Plain:
    return Plain(1)


def make() -> Data:
    return Data(2)


def inherited() -> Child:
    return Child(3)


def show() -> str:
    found = build()
    return str(found)


def rep() -> str:
    found = build()
    return repr(found)


def fmt() -> str:
    found = build()
    return f"{found}"


def fmt_repr() -> str:
    found = build()
    return f"{found!r}"


def fallback() -> str:
    found = Shown()
    return str(found)


def echo[T](value: T) -> T:
    return value


def opaque_value() -> str:
    found = echo(Plain(7))
    return str(found)


TYPED: Plain = build()
QUALIFIED: Final[Plain] = build()
RETURNED: Final = build()
CONSTRUCTED: Final = Shown()


def typed_constant() -> str:
    return str(TYPED) + repr(TYPED)


def qualified_constant() -> str:
    return f"{QUALIFIED}" + repr(QUALIFIED)


def returned_constant() -> str:
    return str(RETURNED) + f"{RETURNED!r}"


def constructed_constant() -> str:
    return f"{CONSTRUCTED}"


def either_str(found: Plain | Shown) -> str:
    return str(found)


def constructed() -> str:
    return str(Plain(4))


def measure(p: Plain) -> int:
    return p.size


def param_str(c: Plain) -> str:
    return str(c)


def param_repr(c: Plain) -> str:
    return repr(c)


def param_fmt(c: Plain) -> str:
    return f"{c}"


@dataclass
class Holder:
    item: Plain

    def __post_init__(self) -> None:
        self.typed: Plain = Plain(5)

    @property
    def kept(self) -> Plain:
        return self.item

    def field_fmt(self) -> str:
        return f"{self.item}"

    def assigned_str(self) -> str:
        return str(self.typed)

    def property_repr(self) -> str:
        return repr(self.kept)


def attribute_str(holder: Holder) -> str:
    return str(holder.item)


def comprehension_str(items: Sequence[Plain]) -> list[str]:
    return [str(each) for each in items]


def comprehension_fmt(items: list[Plain]) -> list[str]:
    return [f"{each}" for each in items]


type Plains = tuple[Plain, ...]


def aliased_each(items: Plains) -> list[str]:
    return [str(each) for each in items]


def loop_each(items: Sequence[Plain]) -> str:
    for each in items:
        return repr(each)
    return ""


@dataclass
class Shelf:
    items: Sequence[Plain]

    @property
    def stacked(self) -> list[Plain]:
        return list(self.items)

    def field_each(self) -> list[str]:
        return [str(each) for each in self.items]

    def property_each(self) -> list[str]:
        return [f"{each}" for each in self.stacked]


class Failed(Exception):
    def __init__(self) -> None:
        super().__init__("failed")


def fail() -> None:
    raise Failed


class Hook:
    def run(self) -> int:
        return 1

    @property
    def at(self) -> int:
        return 1


class Gate:
    def run(self) -> int:
        return 2

    @property
    def at(self) -> int:
        return 2


class Quiet:
    pass


type Command = Annotated[Hook | Gate | Quiet, "command"]
type Site = Hook | Gate


class Adapter[T]:
    def __init__(self, shape: object) -> None:
        self.shape = shape

    def validate(self, value: T) -> T:
        return value


COMMANDS = Adapter[Command](Command)


def run_command() -> int:
    command: Command = COMMANDS.validate(Hook())
    return command.run()


def opaque_each(items: Adapter[Plain]) -> list[str]:
    return [str(each) for each in items]


def site_at(sites: list[Site]) -> list[int]:
    return [site.at for site in sites]


def run_either(found: Hook | Gate) -> int:
    return found.run()


def run_optional(found: Optional[Gate]) -> int:
    return found.run() if found else 0


def run_maybe(found: Gate | None) -> int:
    return found.run() if found else 0


def run_union(found: Union[Hook, Gate]) -> int:
    return found.run()


def run_site(found: Site) -> int:
    return found.at


@dataclass
class Station:
    site: Hook | Gate

    def run(self) -> int:
        return self.site.run()
"""
INDEXED_PACKAGE: Final = FrozenOrderedDict[str, str]((
    ("src/pkg/__init__.py", "NAME = 'pkg'\n"),
    ("src/pkg/sub/__init__.py", "NAME = 'sub'\n"),
    ("src/pkg/sub/mod.py", "def run() -> int:\n    return 1\n"),
    ("src/pkg/mod.py", "def run() -> int:\n    return 1\n"),
    ("src/pkg/other.py", "def idle() -> int:\n    return 0\n"),
    (IMPLICIT_MODULE, IMPLICIT_SOURCE),
    (
        "tests/t.py",
        "def test_run() -> None:\n    from pkg.sub import mod\n\n    assert mod.run() == 1\n",
    ),
    (
        "tests/aliased.py",
        "from pkg import mod as alias\n\n\ndef test_run() -> None:\n    from pkg import mod as inner\n\n    assert alias.run() == inner.run()\n",
    ),
))
