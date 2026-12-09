from dataclasses import dataclass
from typing import Final, final
lazy from collections.abc import Mapping
lazy from pathlib import Path

from ordered.types import FrozenList, FrozenOrderedSet

from librarian.core.leases import Mode, Request
from librarian.core.writes import WRITE, WriteRequest
from librarian.shell.effects import process
from librarian.shell.operations import Librarian
from tests.scip_fixtures import CALLER, billing_index
lazy from librarian.core.check import Decision
lazy from librarian.shell.store.index import IndexFiles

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


@final
@dataclass(frozen=True, slots=True)
class FakeClock:
    now: float = 1_000_000.0

    def __call__(self) -> float:
        return self.now


def git(root: Path, *arguments: str) -> None:
    process.stream("git", *arguments, cwd=root)


def entry[K, V](mapping: Mapping[K, V], key: K) -> V:
    value = mapping.get(key)
    assert value is not None
    return value


def requests(mode: Mode, *symbol_ids: str) -> FrozenList[Request]:
    return FrozenList(Request(sid, mode) for sid in symbol_ids)


def dependents(found: Librarian, symbol_id: str) -> FrozenOrderedSet[str]:
    return FrozenOrderedSet(edge.src for edge in found.dependents(symbol_id))


def dependencies(found: Librarian, symbol_id: str) -> FrozenOrderedSet[str]:
    return FrozenOrderedSet(edge.dst for edge in found.dependencies(symbol_id))


def edit(
    found: Librarian, agent: str, path: str, old: bytes, new: bytes
) -> Decision:
    target = found.git.root / path
    _ = target.write_bytes(old)
    decision = found.check_write(
        WriteRequest(
            WRITE,
            target,
            str(found.git.root),
            agent,
            {"file_path": str(target), "content": new.decode()},
        )
    )
    assert decision is not None
    return decision


def librarian_at(repo: Path) -> Librarian:
    found = Librarian.at(repo, {})
    assert found is not None
    return found


def synced(repo: Path) -> Librarian:
    found = librarian_at(repo)
    _ = found.refresh()
    return found


def index_of(repo: Path) -> IndexFiles:
    return librarian_at(repo).index


def write_index(repo: Path, data: bytes) -> None:
    index = index_of(repo)
    _ = index.path.write_bytes(data)
    _ = index.write_meta(repo, None)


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
    git(repo, "add", ".")
    if with_index:
        write_index(repo, billing_index())
    return repo
