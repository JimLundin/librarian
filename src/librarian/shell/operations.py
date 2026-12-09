import shutil
import sys
from dataclasses import dataclass
from functools import partial
from typing import TYPE_CHECKING, Final, final
lazy from collections.abc import Mapping, Sequence
lazy from pathlib import Path

from ordered.types import FrozenList, FrozenOrderedDict, FrozenOrderedSet

from librarian.core.check import AUTO_INTENT, Decision, decide, needed
from librarian.core.diff import Change, diff_source
from librarian.core.edges import CONTRACT_KINDS, Edge, EdgeKind
from librarian.core.graph import (
    GraphStats,
    Impact,
    affected_tests,
    reads_to_claim,
)
from librarian.core.indexers import Tool, configured, given, plan, stale
from librarian.core.notices import contract_changes, messages, subjects
from librarian.core.symbols import Symbol, extract
from librarian.core.sync import Refresh
from librarian.core.writes import WriteRequest, new_content
from librarian.shell.effects import process
from librarian.shell.effects.database import locate
from librarian.shell.effects.files import read_optional, relpath
from librarian.shell.effects.git import Git
from librarian.shell.store.graph import GraphStore
from librarian.shell.store.index import IndexFiles
from librarian.shell.store.leases import LeaseStore
lazy from librarian.core.indexers import Indexer, IndexPlan
lazy from librarian.core.scip import IndexMeta

if TYPE_CHECKING:
    from librarian.core.leases import ClaimResult, Lease, Notice, Request

DB_ENV: Final = "LIBRARIAN_DB"
INDEX_ENV: Final = "LIBRARIAN_SCIP"
INDEXER_ENV: Final = "LIBRARIAN_INDEXER"
NO_INDEXER: Final = "no SCIP indexer available; librarian fetches them with npx (Node) for Python and TypeScript and rustup for Rust"


@final
class NoIndexerError(RuntimeError):
    def __init__(self) -> None:
        super().__init__(NO_INDEXER)


@final
@dataclass(frozen=True, slots=True)
class Indexed:
    meta: IndexMeta
    stats: GraphStats
    path: Path
    missing: FrozenList[Indexer]


@final
@dataclass(frozen=True, slots=True)
class Librarian:
    git: Git
    leases: LeaseStore
    graph: GraphStore
    index: IndexFiles
    indexers: str | None = None

    @classmethod
    def at(
        cls, start: Path, environment: Mapping[str, str]
    ) -> Librarian | None:
        match Git.at(start):
            case None:
                return None
            case git:
                path = locate(git.shared_dir(), environment.get(DB_ENV))
                return cls(
                    git,
                    LeaseStore(path),
                    GraphStore.open(path),
                    IndexFiles.beside(path, environment.get(INDEX_ENV)),
                    environment.get(INDEXER_ENV),
                )

    def relative(self, path: Path) -> str:
        return relpath(self.git.root, path) or str(path)

    def refresh(self) -> Refresh:
        stamp = self.index.stamp()
        reindexed = self.graph.index_stamp() != stamp
        if reindexed:
            self.graph.load_index(stamp, self.index.contents())
        files = self.graph.sync(
            self.git.root, self.git.tracked_files(untracked=True)
        )
        return Refresh(files, reindexed)

    def _current(self) -> GraphStore:
        _ = self.refresh()
        return self.graph

    def stats(self) -> GraphStats:
        return self._current().stats()

    def symbols(self, path: str) -> FrozenList[Symbol]:
        return FrozenList(
            extract(path, (self.git.root / path).read_bytes()).values()
        )

    def diff(self, path: str, revision: str = "HEAD") -> FrozenList[Change]:
        return diff_source(
            path,
            self.git.read_revision(path, revision),
            read_optional(self.git.root / path),
        )

    def claim(
        self, agent: str, requests: Sequence[Request], intent: str
    ) -> ClaimResult:
        return self.leases.claim(
            agent, requests, intent, self.git.head_commit()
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

    def expire(self) -> int:
        return self.leases.expire()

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
        current = read_optional(self.git.root / path)
        match new_content(request.tool, request.tool_input, current):
            case None:
                return None
            case proposed:
                return self._check(
                    request.agent, diff_source(path, current, proposed)
                )

    def check_write(self, request: WriteRequest) -> Decision | None:
        match relpath(self.git.root, request.target):
            case None:
                return None
            case path:
                return self._check_edit(request, path)

    def _staged_changes(self, paths: Sequence[str]) -> FrozenList[Change]:
        return FrozenList(
            change
            for path in paths
            for change in diff_source(
                path, self.git.read_revision(path), self.git.read_staged(path)
            )
        )

    def gate(self, agent: str, *, notify: bool) -> Decision:
        paths = self.git.staged_paths()
        changes = self._staged_changes(paths)
        decision = self._check(agent, changes)
        _ = self._notify(agent, changes if decision.allowed and notify else ())
        _ = self._reindex(paths)
        return decision

    def _reindex(self, staged: Sequence[str]) -> bool:
        root = self.git.root
        return stale(
            self.index.built(), self.git.head_commit(), staged
        ) and self.index.start(
            partial(
                process.detach,
                sys.executable,
                "-m",
                "librarian",
                "--repo",
                str(root),
                "index",
                log=self.index.log_path,
            )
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
        if self.indexers:
            return given(configured(self.indexers))
        return plan(
            self.git.tracked_files(),
            FrozenOrderedSet(tool for tool in Tool if shutil.which(tool)),
            has_tsconfig=(self.git.root / "tsconfig.json").exists(),
        )

    def build_index(self, commands: Sequence[str] = ()) -> Indexed:
        chosen = given(commands) if commands else self._plan_index()
        if not chosen.commands:
            raise NoIndexerError
        meta = self.index.build(self.git.root, chosen, self.git.head_commit)
        return Indexed(meta, self.stats(), self.index.path, chosen.missing)
