from dataclasses import dataclass
lazy from collections.abc import Mapping
lazy from pathlib import Path

from ordered.types import FrozenList, FrozenOrderedSet

from librarian.core.leases import Mode, Request
from librarian.shell import process
from librarian.shell.index import index_path, write_meta
from tests.scip_fixtures import CALLER, billing_index
lazy from librarian.shell.graph import GraphStore

BILLING = '''\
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


@dataclass(frozen=True, slots=True)
class FakeClock:
    now: float = 1_000_000.0

    def __call__(self) -> float:
        return self.now


def git(root: Path, *arguments: str) -> None:
    assert process.run("git", "-C", str(root), *arguments).returncode == 0


def entry[K, V](mapping: Mapping[K, V], key: K) -> V:
    value = mapping.get(key)
    assert value is not None
    return value


def requests(mode: Mode, *symbol_ids: str) -> FrozenList[Request]:
    return FrozenList(Request(sid, mode) for sid in symbol_ids)


def dependents(graph: GraphStore, symbol_id: str) -> FrozenOrderedSet[str]:
    return FrozenOrderedSet(edge.src for edge in graph.edges_to(symbol_id))


def dependencies(graph: GraphStore, symbol_id: str) -> FrozenOrderedSet[str]:
    return FrozenOrderedSet(edge.dst for edge in graph.edges_from(symbol_id))


TESTS = """\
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
        _ = index_path(repo).write_bytes(billing_index())
        _ = write_meta(index_path(repo), repo, None)
    return repo
