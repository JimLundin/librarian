from dataclasses import dataclass
from typing import TYPE_CHECKING, Final, final
lazy from collections.abc import Mapping, Sequence
lazy from pathlib import Path, PurePath

from ordered.types import FrozenList, FrozenOrderedDict

from librarian.core.check import AUTO_INTENT, Decision, decide, needed
from librarian.core.codemap import CodeMap
from librarian.core.diff import Change, diff_source
from librarian.core.edges import CONTRACT_KINDS, Edge, EdgeKind
from librarian.core.graph import Impact, affected_tests, reads_to_claim
from librarian.core.indexers import configured, given, plan, stale
from librarian.core.notices import contract_changes, messages, subjects
from librarian.core.symbols import Symbol, extract
from librarian.core.sync import Refresh, graphed, read_files
from librarian.core.writes import WriteRequest, new_content
from librarian.shell.store.graph import GraphStore
from librarian.shell.store.index import IndexFiles, available
from librarian.shell.store.leases import LeaseStore
from librarian.shell.store.repository import RepositoryStore
lazy from librarian.core.indexers import IndexPlan
lazy from librarian.core.scip import IndexMeta

if TYPE_CHECKING:
    from librarian.core.leases import ClaimResult, Lease, Notice, Request

DB_ENV: Final = "LIBRARIAN_DB"
INDEX_ENV: Final = "LIBRARIAN_SCIP"
INDEXER_ENV: Final = "LIBRARIAN_INDEXER"
TSCONFIG: Final = "tsconfig.json"


@final
@dataclass(frozen=True, slots=True)
class Librarian:
    repository: RepositoryStore
    leases: LeaseStore
    graph: GraphStore
    index: IndexFiles
    indexers: str | None = None

    @classmethod
    def at(
        cls, start: Path, environment: Mapping[str, str]
    ) -> Librarian | None:
        match RepositoryStore.at(start):
            case None:
                return None
            case repository:
                path = repository.database(environment.get(DB_ENV))
                return cls(
                    repository,
                    LeaseStore(path),
                    GraphStore.open(path),
                    IndexFiles.beside(path, environment.get(INDEX_ENV)),
                    environment.get(INDEXER_ENV),
                )

    def relative(self, path: PurePath) -> str:
        return self.repository.relative(path) or str(path)

    def _rebuild(self) -> bool:
        match self.indexers:
            case None:
                pinned = FrozenOrderedDict[str, str]()
            case indexers:
                pinned = FrozenOrderedDict[str, str](((INDEXER_ENV, indexers),))
        return self.index.rebuild(self.repository.root, pinned)

    def _first_index(self) -> None:
        if self.index.built() is None and self._plan_index().commands:
            _ = self._rebuild()

    def refresh(self) -> Refresh:
        self._first_index()
        stamp = self.index.stamp()
        reindexed = self.graph.index_stamp() != stamp
        if reindexed:
            self.graph.load_index(stamp, self.index.contents())
        repository = self.repository
        present = repository.stats(
            graphed(repository.tracked_files(untracked=True))
        )
        stale = self.graph.stale(present)
        read = read_files(stale, repository.contents(FrozenList(stale)))
        return Refresh(self.graph.store(present, read), reindexed)

    def _current(self) -> GraphStore:
        _ = self.refresh()
        return self.graph

    def symbols(self, path: str) -> FrozenList[Symbol]:
        match self.repository.read(path):
            case None:
                return FrozenList()
            case data:
                return FrozenList(extract(path, data).values())

    def diff(self, path: str, revision: str = "HEAD") -> FrozenList[Change]:
        return diff_source(
            path,
            self.repository.read_revision(path, revision),
            self.repository.read(path),
        )

    def claim(
        self, agent: str, requests: Sequence[Request], intent: str
    ) -> ClaimResult:
        return self.leases.claim(
            agent, requests, intent, self.repository.head_commit()
        )

    def renew(self, agent: str) -> int:
        return self.leases.renew(agent)

    def release(self, agent: str, symbols: Sequence[str] = ()) -> int:
        return self.leases.release(agent, symbols)

    def held(self, agent: str | None) -> FrozenList[Lease]:
        return self.leases.leases_for(agent) if agent else self.leases.active()

    def who_owns(self, symbol: str) -> FrozenList[Lease]:
        return self.leases.who_owns(symbol)

    def notices(
        self, agent: str, *, mark_seen: bool = True
    ) -> FrozenList[Notice]:
        return self.leases.notices(agent, mark_seen=mark_seen)

    def dependents(
        self, symbol: str, kinds: Sequence[EdgeKind] | None = None
    ) -> FrozenList[Edge]:
        return self._current().edges_to(symbol, kinds)

    def dependencies(
        self, symbol: str, kinds: Sequence[EdgeKind] | None = None
    ) -> FrozenList[Edge]:
        return self._current().edges_from(symbol, kinds)

    def impact(
        self, symbols: Sequence[str], depth: int | None = None
    ) -> Impact:
        graph = self._current()
        reach = graph.impact(symbols, depth)
        return Impact(reach, affected_tests(graph.kinds((*symbols, *reach))))

    def reads_to_claim(
        self, agent: str, symbols: Sequence[str]
    ) -> FrozenList[str]:
        graph = self._current()
        uses = FrozenList(
            edge
            for symbol in symbols
            for edge in graph.edges_from(symbol, CONTRACT_KINDS)
        )
        held = FrozenList(
            lease.symbol_id for lease in self.leases.leases_for(agent)
        )
        return reads_to_claim(symbols, uses, held)

    def _check(self, agent: str, changes: Sequence[Change]) -> Decision:
        return decide(
            changes, self.leases.claim(agent, needed(changes), AUTO_INTENT)
        )

    def _check_edit(self, request: WriteRequest, path: str) -> Decision | None:
        current = self.repository.read(path)
        match new_content(request.tool, request.tool_input, current):
            case None:
                return None
            case proposed:
                return self._check(
                    request.agent, diff_source(path, current, proposed)
                )

    def check_write(self, request: WriteRequest) -> Decision | None:
        match self.repository.relative(request.target):
            case None:
                return None
            case path:
                return self._check_edit(request, path)

    def _staged_changes(self, paths: Sequence[str]) -> FrozenList[Change]:
        return FrozenList(
            change
            for path in paths
            for change in diff_source(
                path,
                self.repository.read_revision(path),
                self.repository.read_staged(path),
            )
        )

    def gate(self, agent: str, *, notify: bool) -> Decision:
        paths = self.repository.staged_paths()
        changes = self._staged_changes(paths)
        decision = self._check(agent, changes)
        _ = self._notify(agent, changes if decision.allowed and notify else ())
        _ = self._reindex(paths)
        return decision

    def _reindex(self, staged: Sequence[str]) -> bool:
        return (
            stale(self.index.built(), self.repository.head_commit(), staged)
            and self._rebuild()
        )

    def _notify_one(self, author: str, change: Change) -> int:
        uses = self.graph.edges_to(change.symbol_id, CONTRACT_KINDS)
        holders = FrozenOrderedDict(
            (sid, self.leases.who_owns(sid)) for sid in subjects(change, uses)
        )
        return self.leases.post(messages(author, change, uses, holders))

    def _notify(self, author: str, changes: Sequence[Change]) -> int:
        contract = contract_changes(changes)
        _ = self.refresh() if contract else None
        return sum(self._notify_one(author, change) for change in contract)

    def _plan_index(self) -> IndexPlan:
        if self.indexers is not None:
            return given(configured(self.indexers))
        return plan(
            self.repository.tracked_files(),
            available(),
            has_tsconfig=self.repository.has(TSCONFIG),
        )

    def _record_index(self) -> IndexMeta:
        return self.index.write_meta(
            self.repository.head_commit(),
            self.repository.contents(self.index.indexed_paths()),
        )

    def _index_now(self) -> None:
        if self.index.built() is None:
            _ = self.build_index()

    def _committed_changes(self, base: str) -> FrozenList[Change]:
        repository = self.repository
        return FrozenList(
            change
            for path in graphed(repository.changed_paths(base))
            for change in diff_source(
                path,
                repository.read_revision(path, base),
                repository.read_revision(path),
            )
        )

    def _changes_since(self, base: str | None) -> FrozenList[Change]:
        match base:
            case None:
                return FrozenList()
            case _:
                return self._committed_changes(self.repository.merge_base(base))

    def codemap(self, base: str | None = None) -> CodeMap:
        self._index_now()
        changes = self._changes_since(base)
        impact = self.impact(FrozenList(change.symbol_id for change in changes))
        symbols = self.graph.symbols()
        edges = FrozenList(
            edge
            for symbol in symbols
            for edge in self.graph.edges_from(symbol.id)
        )
        return CodeMap(base, symbols, edges, changes, impact)

    def build_index(self) -> IndexPlan:
        chosen = self._plan_index()
        _ = self.index.build(self.repository.root, chosen, self._record_index)
        return chosen
