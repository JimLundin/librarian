from dataclasses import dataclass, field, replace
from typing import Final, assert_never, final, override
lazy from collections.abc import Mapping, Sequence

from standards_runtime.collections import FrozenList, FrozenOrderedDict, FrozenOrderedSet
from pydantic import Json
lazy from standards_runtime.collections import OrderedSet

from librarian.core.holds import (
    Agent,
    AgentName,
    Aspect,
    BothWrite,
    CheckRun,
    Hold,
    Read,
    Write,
    agent_claim,
    conflicts,
    fingerprint,
    read_symbols,
    widened,
    written,
)
from librarian.core.selection import Exactly, One, Union
from librarian.core.symbols import (
    MODULE,
    Alias,
    Class,
    Constant,
    Contract,
    File,
    Function,
    TopLevel,
    kind_of,
    module_id,
)
from librarian.core.tree import WirePath, classify
from librarian.core.wire import Listed, WireSymbol
lazy from librarian.core.holds import (
    Claim,
    Commit,
    Conflict,
    Holder,
    HoldId,
    Intent,
    Written,
)
lazy from librarian.core.keys import Key, KeySession
lazy from librarian.core.selection import Graph, Selection
lazy from librarian.core.symbols import Symbol, SymbolId
lazy from librarian.core.tree import FileTree, RepoPath

AGENT_ENV: Final = "LIBRARIAN_AGENT"
DEFAULT_TTL: Final = 15 * 60
DEFAULT_MAX_PER_AGENT: Final = 200


@final
@dataclass(frozen=True, slots=True)
class Module:
    path: WirePath


type Target = WireSymbol | Module


@final
@dataclass(frozen=True, slots=True)
class Edit:
    target: Target
    aspect: Aspect


@final
@dataclass(frozen=True, slots=True)
class Terms:
    edits: Listed[Edit]
    reads: Listed[Target]
    intent: Intent

    @property
    def size(self) -> int:
        return len(self.edits) + len(self.reads)


@final
@dataclass(frozen=True, slots=True)
class Held:
    id: HoldId
    agent: AgentName
    terms: Json[Terms]
    fingerprint: Key
    base: Commit | None
    expires_at: float


@final
@dataclass(frozen=True, slots=True)
class UnknownSymbol:
    symbol: SymbolId

    @override
    def __str__(self) -> str:
        return f"{self.symbol} is not a symbol; to add it, claim the members of its scope"


@final
@dataclass(frozen=True, slots=True)
class MissingAspect:
    symbol: Symbol
    aspect: Aspect

    @override
    def __str__(self) -> str:
        return f"{self.symbol.id} is a {kind_of(self.symbol)} and has no {self.aspect} to write"


@final
@dataclass(frozen=True, slots=True)
class Grant:
    terms: Terms
    fingerprint: Key


@final
@dataclass(frozen=True, slots=True)
class ClaimPlan:
    grant: Grant | None
    conflicts: FrozenList[Conflict]
    error: str | None


@final
@dataclass(frozen=True, slots=True)
class ClaimResult:
    granted: FrozenList[Held]
    conflicts: FrozenList[Conflict]
    error: str | None
    tests: FrozenList[RepoPath] = field(default_factory=FrozenList)

    @property
    def ok(self) -> bool:
        return not self.conflicts and self.error is None


def agent_name(
    explicit: str | None, environment: str | None
) -> AgentName | None:
    found = explicit or environment
    return AgentName(found) if found else None


def target_id(target: Target) -> SymbolId:
    match target:
        case Module(path=path):
            return module_id(path)
        case _:
            return target.id


def _resolved(
    symbol: SymbolId, known: Mapping[SymbolId, Symbol]
) -> Target | UnknownSymbol:
    if symbol.qualname == MODULE:
        return Module(symbol.path)
    return known.get(symbol) or UnknownSymbol(symbol)


def resolve(
    symbols: Sequence[SymbolId], graph: Graph
) -> FrozenOrderedDict[SymbolId, Target] | UnknownSymbol:
    known = FrozenOrderedDict((symbol.id, symbol) for symbol in graph.symbols)
    found = FrozenOrderedDict(
        (symbol, _resolved(symbol, known)) for symbol in symbols
    )
    match FrozenList(
        unknown
        for unknown in found.values()
        if isinstance(unknown, UnknownSymbol)
    ):
        case [first, *_]:
            return first
        case _:
            return FrozenOrderedDict(
                (symbol, target)
                for symbol, target in found.items()
                if not isinstance(target, UnknownSymbol)
            )


def _selection(target: Target) -> Selection:
    match target:
        case Module(path=path):
            return Exactly(classify(path))
        case _:
            return One(target)


def claim_of(agent: AgentName, terms: Terms, tree: FileTree) -> Claim:
    writes = FrozenList(
        Write(_selection(edit.target), edit.aspect) for edit in terms.edits
    )
    claim = agent_claim(Agent(agent), writes, terms.intent, tree)
    reads = Union(FrozenList(map(_selection, terms.reads)))
    return widened(claim, Read(reads, Aspect.SIGNATURE))


def hold_of(held: Held, tree: FileTree) -> Hold:
    return Hold(
        held.id,
        claim_of(held.agent, held.terms, tree),
        held.fingerprint,
        held.base,
    )


def _aspects(symbol: Symbol) -> FrozenOrderedSet[Aspect]:
    match symbol:
        case Class():
            return FrozenOrderedSet(Aspect)
        case Function() | Constant():
            return FrozenOrderedSet((Aspect.BODY, Aspect.SIGNATURE))
        case Contract() | Alias():
            return FrozenOrderedSet((Aspect.SIGNATURE,))
        case TopLevel() | File():
            return FrozenOrderedSet((Aspect.BODY,))
        case _:
            assert_never(symbol)


def _missing(edit: Edit) -> MissingAspect | None:
    match edit.target:
        case Module():
            return None
        case symbol if edit.aspect in _aspects(symbol):
            return None
        case symbol:
            return MissingAspect(symbol, edit.aspect)


def _covers(held: Aspect, wanted: Aspect) -> bool:
    return held is Aspect.SIGNATURE or held is wanted


def _covered(edit: Edit, mine: OrderedSet[Written]) -> bool:
    symbol = target_id(edit.target)
    return any(
        write.symbol == symbol and _covers(write.aspect, edit.aspect)
        for write in mine
    )


def plan_claim(
    agent: AgentName,
    terms: Terms,
    session: KeySession,
    live: Sequence[Held],
    cap: int,
) -> ClaimPlan:
    missing = next(filter(None, map(_missing, terms.edits)), None)
    if missing is not None:
        return ClaimPlan(None, FrozenList(), str(missing))
    tree, graph = session.tree, session.graph
    holds = FrozenList(hold_of(held, tree) for held in live)
    mine = FrozenOrderedSet(
        write
        for hold in holds
        if hold.claim.holder == Agent(agent)
        for write in written(hold.claim, tree, graph)
    )
    asked = replace(
        terms,
        edits=FrozenList(
            edit
            for edit in FrozenOrderedSet(terms.edits)
            if not _covered(edit, mine)
        ),
    )
    if not asked.size:
        return ClaimPlan(None, FrozenList(), None)
    claim = claim_of(agent, asked, tree)
    if found := conflicts(claim, holds, tree, graph):
        return ClaimPlan(None, found, None)
    held = sum(hold.terms.size for hold in live if hold.agent == agent)
    if held + asked.size > cap:
        error = f"hold cap reached: {held} held + {asked.size} asked > {cap}"
        return ClaimPlan(None, FrozenList(), error)
    return ClaimPlan(
        Grant(asked, fingerprint(claim, session)), FrozenList(), None
    )


def released(
    symbols: OrderedSet[SymbolId], session: KeySession, held: Held
) -> Held | None:
    terms = replace(
        held.terms,
        edits=FrozenList(
            edit
            for edit in held.terms.edits
            if target_id(edit.target) not in symbols
        ),
        reads=FrozenList(
            target
            for target in held.terms.reads
            if target_id(target) not in symbols
        ),
    )
    if not terms.size:
        return None
    if terms == held.terms:
        return held
    claim = claim_of(held.agent, terms, session.tree)
    return replace(held, terms=terms, fingerprint=fingerprint(claim, session))


def dropped(_held: Held) -> None:
    return None


def _touches(symbol: SymbolId, claim: Claim, session: KeySession) -> bool:
    tree, graph = session.tree, session.graph
    return symbol in read_symbols(claim, tree, graph) or any(
        write.symbol == symbol for write in written(claim, tree, graph)
    )


def touching(
    symbol: SymbolId, live: Sequence[Held], session: KeySession
) -> FrozenList[Held]:
    return FrozenList(
        held
        for held in live
        if _touches(symbol, hold_of(held, session.tree).claim, session)
    )


def holder_name(holder: Holder) -> str:
    match holder:
        case Agent(name=name):
            return name
        case CheckRun(check=check):
            return check
        case _:
            assert_never(holder)


def describe(conflict: Conflict) -> str:
    claim = conflict.hold.claim
    holder = holder_name(claim.holder)
    why = f" (intent: {claim.intent!r})" if claim.intent else ""
    match conflict:
        case BothWrite(symbol=symbol, wanted=wanted, held=held):
            return f"{symbol}: you write its {wanted}, {holder} writes its {held}{why}"
        case _ if conflict.writer == claim.holder:
            return f"{conflict.symbol}: {holder} changes its signature, which you read{why}"
        case _:
            return f"{conflict.symbol}: you change its signature, which {holder} reads{why}"
