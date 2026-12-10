from dataclasses import dataclass, field
from typing import Final, final
lazy from collections.abc import Mapping, Sequence
lazy from pathlib import Path, PurePath

from ordered.types import FrozenList, FrozenOrderedDict

from librarian.core.check import Decision
from librarian.core.claims import ClaimResult, Held, Terms, UnknownSymbol
from librarian.core.codemap import CodeMap
from librarian.core.graph import Impact
from librarian.core.indexers import IndexPlan
from librarian.core.symbols import SymbolId
from librarian.core.sync import Refresh, SyncReport
from librarian.core.tree import Fault, InvalidPath, InvalidSegment
lazy from librarian.core.claims import Target
lazy from librarian.core.diff import Change
lazy from librarian.core.edges import Edge, EdgeKind
lazy from librarian.core.holds import AgentName
lazy from librarian.core.keys import KeySession
lazy from librarian.core.notices import Notice
lazy from librarian.core.recordings import Recording
lazy from librarian.core.symbols import Symbol
lazy from librarian.core.tree import RepoPath
lazy from librarian.core.writes import WriteRequest

ALLOWED: Final = Decision(
    allowed=True, changes=FrozenList(), conflicts=FrozenList(), message=""
)
NO_IMPACT: Final = Impact(FrozenOrderedDict(), FrozenList())
EMPTY_MAP: Final = CodeMap(
    None, FrozenList(), FrozenList(), FrozenList(), NO_IMPACT
)
GRANTED: Final = ClaimResult(FrozenList(), FrozenList(), None)
NO_PLAN: Final = IndexPlan(FrozenList(), FrozenList(), FrozenList(), None)
REFRESHED: Final = Refresh(SyncReport(0, 0, 0), reindexed=False)
UNTRACKED: Final = InvalidPath("..", InvalidSegment("..", Fault.PARENT))


@final
@dataclass(frozen=True, slots=True)
class Call:
    method: str
    arguments: FrozenList[object]


def call(method: str, *arguments: object) -> Call:
    return Call(method, FrozenList(arguments))


@final
class CallLog:
    __slots__ = ("_calls",)

    def __init__(self) -> None:
        self._calls: FrozenList[Call] = FrozenList()

    @property
    def calls(self) -> FrozenList[Call]:
        return self._calls

    def add(self, method: str, *arguments: object) -> None:
        self._calls = FrozenList((*self._calls, call(method, *arguments)))


@final
@dataclass(frozen=True, slots=True)
class FakeRecordings:
    log: CallLog
    found: Recording | None

    def recording(self, test: RepoPath) -> Recording | None:
        self.log.add("recording", test)
        return self.found


@final
@dataclass(frozen=True, slots=True)
class FakeApplication:
    log: CallLog = field(default_factory=CallLog)
    decision: Decision = ALLOWED
    checked: Decision | None = ALLOWED
    codemapped: CodeMap = EMPTY_MAP
    targets: (
        FrozenOrderedDict[SymbolId, Target] | UnknownSymbol | InvalidPath
    ) = field(default_factory=FrozenOrderedDict[SymbolId, "Target"])
    claimed: ClaimResult = GRANTED
    count: int = 0
    holds: FrozenList[Held] = field(default_factory=FrozenList[Held])
    posted: FrozenList[Notice] = field(default_factory=FrozenList["Notice"])
    listed: FrozenList[Symbol] = field(default_factory=FrozenList["Symbol"])
    edges: FrozenList[Edge] = field(default_factory=FrozenList["Edge"])
    reached: Impact = NO_IMPACT
    changes: FrozenList[Change] = field(default_factory=FrozenList["Change"])
    plan: IndexPlan = NO_PLAN
    session: KeySession | InvalidPath = UNTRACKED
    recorded: Recording | None = None

    @property
    def calls(self) -> FrozenList[Call]:
        return self.log.calls

    def _called(self, method: str, *arguments: object) -> None:
        self.log.add(method, *arguments)

    @property
    def graph(self) -> FakeRecordings:
        return FakeRecordings(self.log, self.recorded)

    def refresh(self) -> Refresh:
        self._called("refresh")
        return REFRESHED

    def keys(self) -> KeySession | InvalidPath:
        self._called("keys")
        return self.session

    def build_index(self) -> IndexPlan:
        self._called("build_index")
        return self.plan

    def check_write(self, request: WriteRequest) -> Decision | None:
        self._called("check_write", request)
        return self.checked

    def gate(self, agent: AgentName, *, notify: bool) -> Decision:
        self._called("gate", agent, notify)
        return self.decision

    def codemap(self, base: str | None) -> CodeMap:
        self._called("codemap", base)
        return self.codemapped

    def relative(self, path: PurePath) -> str:
        self._called("relative", path)
        return path.name

    def resolve(
        self, symbols: Sequence[SymbolId]
    ) -> FrozenOrderedDict[SymbolId, Target] | UnknownSymbol | InvalidPath:
        self._called("resolve", FrozenList(symbols))
        return self.targets

    def claim(self, agent: AgentName, terms: Terms) -> ClaimResult:
        self._called("claim", agent, terms)
        return self.claimed

    def renew(self, agent: AgentName) -> int:
        self._called("renew", agent)
        return self.count

    def release(self, agent: AgentName, symbols: Sequence[SymbolId]) -> int:
        self._called("release", agent, FrozenList(symbols))
        return self.count

    def held(self, agent: AgentName) -> FrozenList[Held]:
        self._called("held", agent)
        return self.holds

    def who_owns(self, symbol: SymbolId) -> FrozenList[Held]:
        self._called("who_owns", symbol)
        return self.holds

    def notices(self, agent: AgentName) -> FrozenList[Notice]:
        self._called("notices", agent)
        return self.posted

    def symbols(self, path: str) -> FrozenList[Symbol]:
        self._called("symbols", path)
        return self.listed

    def dependents(
        self, symbol: SymbolId, kinds: Sequence[EdgeKind] | None
    ) -> FrozenList[Edge]:
        self._called("dependents", symbol, kinds)
        return self.edges

    def dependencies(
        self, symbol: SymbolId, kinds: Sequence[EdgeKind] | None
    ) -> FrozenList[Edge]:
        self._called("dependencies", symbol, kinds)
        return self.edges

    def impact(self, symbols: Sequence[SymbolId], depth: int | None) -> Impact:
        self._called("impact", FrozenList(symbols), depth)
        return self.reached

    def diff(self, path: str) -> FrozenList[Change]:
        self._called("diff", path)
        return self.changes


@final
@dataclass(frozen=True, slots=True)
class FakeOpener:
    application: FakeApplication | None
    log: CallLog = field(default_factory=CallLog)

    @property
    def opened(self) -> FrozenList[Call]:
        return self.log.calls

    def __call__(
        self, start: Path, environment: Mapping[str, str]
    ) -> FakeApplication | None:
        self.log.add("open", start, environment)
        return self.application
