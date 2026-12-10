from dataclasses import dataclass, field, replace
from typing import Final, final
lazy from collections.abc import Mapping, Sequence
lazy from pathlib import Path

from ordered.types import FrozenList, FrozenOrderedDict, FrozenOrderedSet

from librarian.core.claims import ClaimResult, Edit, Terms
from librarian.core.holds import AgentName, Aspect, Intent
from librarian.core.writes import WRITE, WriteRequest
from librarian.shell.application import INDEXER_ENV, Librarian
from librarian.shell.interfaces.rebuild import main
from tests.fakes import CallLog
from tests.scip_fixtures import CALLER, billing_index
from tests.support import TESTS, init, stage
lazy from librarian.core.check import Decision
lazy from librarian.core.indexers import IndexPlan
lazy from librarian.core.symbols import SymbolId
lazy from librarian.shell.infrastructure.index import Detached, Indexer


@final
@dataclass(frozen=True, slots=True)
class RecordedIndex:
    data: bytes

    def index(self, _root: Path, _plan: IndexPlan, output: Path, /) -> None:
        _ = output.write_bytes(self.data)


EMPTY_INDEX: Final = RecordedIndex(b"")


@final
@dataclass(frozen=True, slots=True)
class InProcessLaunch:
    indexer: Indexer
    log: CallLog = field(default_factory=CallLog)

    def opened(
        self, root: Path, environment: Mapping[str, str]
    ) -> Librarian | None:
        found = Librarian.at(root, environment)
        return self.wired(found) if found is not None else None

    def wired(self, found: Librarian) -> Librarian:
        return replace(
            found, index=replace(found.index, launch=self), indexer=self.indexer
        )

    def __call__(self, detached: Detached) -> None:
        self.log.add("launch", detached)
        _ = main(detached.arguments[2:], detached.environment, self.opened)


def librarian_in(root: Path) -> Librarian:
    init(root)
    return librarian_at(root)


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


def librarian_at(repo: Path, indexers: str = "") -> Librarian:
    found = InProcessLaunch(EMPTY_INDEX).opened(repo, {INDEXER_ENV: indexers})
    assert found is not None
    return found


def synced(repo: Path, indexers: str = "") -> Librarian:
    found = librarian_at(repo, indexers)
    _ = found.build_index() if indexers else None
    _ = found.refresh()
    return found


def write_index(repo: Path, data: bytes) -> None:
    found = librarian_at(repo)
    index = found.index
    _ = index.path.write_bytes(data)
    _ = index.write_meta(
        None, (), found.checkout.contents(index.indexed_paths())
    )


def make_repo(repo: Path, *, with_index: bool = True) -> Path:
    _ = (repo / "caller.py").write_text(CALLER)
    (repo / "tests").mkdir()
    _ = (repo / "tests/test_billing.py").write_text(TESTS)
    stage(repo)
    if with_index:
        write_index(repo, billing_index())
    return repo
