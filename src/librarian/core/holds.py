from dataclasses import dataclass, field, replace
from enum import StrEnum, auto
from hashlib import sha256
from json import dumps
from typing import Final, NewType, assert_never, final
lazy from collections.abc import Sequence

from ordered.types import FrozenList, FrozenOrderedDict, FrozenOrderedSet
lazy from ordered.types import OrderedSet

from librarian.core.digests import Digest
from librarian.core.edges import CONTRACT_KINDS
from librarian.core.keys import InputName, Key
from librarian.core.selection import (
    Defines,
    One,
    Under,
    Union,
    Uses,
    files_of,
    select,
    symbols_of,
)
lazy from librarian.core.keys import CheckName, KeySession, Scope, Tool, Version
lazy from librarian.core.selection import Graph, Selection
lazy from librarian.core.symbols import SymbolId, module_id
lazy from librarian.core.tree import FileTree

AgentName = NewType("AgentName", str)
Intent = NewType("Intent", str)
HoldId = NewType("HoldId", int)
Commit = NewType("Commit", str)


class Aspect(StrEnum):
    BODY = auto()
    SIGNATURE = auto()
    MEMBERS = auto()

    def clashes(self, other: Aspect) -> bool:
        return (self, other) in CLASHES


CLASHES: Final = FrozenOrderedSet((
    (Aspect.BODY, Aspect.BODY),
    (Aspect.BODY, Aspect.SIGNATURE),
    (Aspect.SIGNATURE, Aspect.BODY),
    (Aspect.SIGNATURE, Aspect.SIGNATURE),
    (Aspect.SIGNATURE, Aspect.MEMBERS),
    (Aspect.MEMBERS, Aspect.SIGNATURE),
))


@final
@dataclass(frozen=True, slots=True)
class Write:
    selection: Selection
    aspect: Aspect


@final
@dataclass(frozen=True, slots=True)
class Agent:
    name: AgentName


@final
@dataclass(frozen=True, slots=True)
class CheckRun:
    check: CheckName
    scope: Scope
    pins: FrozenOrderedDict[Tool, Version]
    inputs: FrozenOrderedDict[InputName, Digest] = field(
        default_factory=FrozenOrderedDict[InputName, Digest]
    )


type Holder = Agent | CheckRun


@final
@dataclass(frozen=True, slots=True)
class Claim:
    holder: Holder
    writes: FrozenList[Write]
    reads: Selection
    intent: Intent


@final
@dataclass(frozen=True, slots=True)
class At:
    expires_at: float


@final
@dataclass(frozen=True, slots=True)
class WhileUnchanged:
    pass


@final
@dataclass(frozen=True, slots=True)
class Hold:
    id: HoldId
    claim: Claim
    fingerprint: Key
    base: Commit | None
    until: At | WhileUnchanged


@final
@dataclass(frozen=True, slots=True)
class BothWrite:
    hold: Hold
    symbol: SymbolId
    wanted: Aspect
    held: Aspect


@final
@dataclass(frozen=True, slots=True)
class WriteUnderRead:
    hold: Hold
    symbol: SymbolId
    writer: Holder


type Conflict = BothWrite | WriteUnderRead


@final
@dataclass(frozen=True, slots=True)
class Written:
    symbol: SymbolId
    aspect: Aspect


def agent_claim(
    agent: Agent, writes: Sequence[Write], intent: Intent, tree: FileTree
) -> Claim:
    written = Union(FrozenList(write.selection for write in writes))
    reads = Uses(
        written, Defines(Under(tree.root)), FrozenOrderedSet(CONTRACT_KINDS)
    )
    return Claim(agent, FrozenList(writes), reads, intent)


def widened(claim: Claim, wider: Selection) -> Claim:
    return replace(claim, reads=Union(FrozenList((claim.reads, wider))))


def _targets(
    selection: Selection, tree: FileTree, graph: Graph
) -> FrozenOrderedSet[SymbolId]:
    match selection:
        case One(symbol=symbol):
            return FrozenOrderedSet((symbol.id,))
        case _:
            found = select(selection, tree, graph)
            return FrozenOrderedSet((
                *(module_id(file.path) for file in files_of(found)),
                *(symbol.id for symbol in symbols_of(found)),
            ))


def written(
    claim: Claim, tree: FileTree, graph: Graph
) -> FrozenOrderedSet[Written]:
    return FrozenOrderedSet(
        Written(symbol, write.aspect)
        for write in claim.writes
        for symbol in _targets(write.selection, tree, graph)
    )


def read_symbols(
    claim: Claim, tree: FileTree, graph: Graph
) -> FrozenOrderedSet[SymbolId]:
    return FrozenOrderedSet(
        symbol.id for symbol in symbols_of(select(claim.reads, tree, graph))
    )


def _signatures(writes: OrderedSet[Written]) -> FrozenOrderedSet[SymbolId]:
    return FrozenOrderedSet(
        write.symbol for write in writes if write.aspect is Aspect.SIGNATURE
    )


def _against(
    claim: Claim, hold: Hold, tree: FileTree, graph: Graph
) -> FrozenList[Conflict]:
    wanted = written(claim, tree, graph)
    held = written(hold.claim, tree, graph)
    both = (
        BothWrite(hold, mine.symbol, mine.aspect, theirs.aspect)
        for mine in wanted
        for theirs in held
        if mine.symbol == theirs.symbol and mine.aspect.clashes(theirs.aspect)
    )
    under_their_reads = (
        WriteUnderRead(hold, symbol, claim.holder)
        for symbol in _signatures(wanted)
        & read_symbols(hold.claim, tree, graph)
    )
    under_my_reads = (
        WriteUnderRead(hold, symbol, hold.claim.holder)
        for symbol in _signatures(held) & read_symbols(claim, tree, graph)
    )
    return FrozenList((*both, *under_their_reads, *under_my_reads))


def conflicts(
    claim: Claim, holds: Sequence[Hold], tree: FileTree, graph: Graph
) -> FrozenList[Conflict]:
    return FrozenList(
        conflict
        for hold in holds
        if hold.claim.holder != claim.holder
        for conflict in _against(claim, hold, tree, graph)
    )


def _holder(holder: Holder) -> object:
    match holder:
        case Agent(name=name):
            return {"agent": name}
        case CheckRun(check=check, scope=scope, pins=pins, inputs=inputs):
            part = str(scope.part.path) if scope.part is not None else None
            return {
                "check": check,
                "scope": {"path": str(scope.path), "part": part},
                "pins": sorted(pins.items()),
                "inputs": sorted(inputs.items()),
            }
        case _:
            assert_never(holder)


def fingerprint(claim: Claim, session: KeySession) -> Key:
    found = select(claim.reads, session.tree, session.graph)
    document = {
        "holder": _holder(claim.holder),
        "symbols": sorted(
            (str(symbol.id), symbol.signature) for symbol in symbols_of(found)
        ),
        "files": sorted(
            (str(file.path), digest)
            for file in files_of(found)
            if (digest := session.digests.get(file.path)) is not None
        ),
    }
    encoded = dumps(document, separators=(",", ":")).encode()
    return Key(sha256(encoded).hexdigest())


def drifted(hold: Hold, session: KeySession) -> bool:
    return fingerprint(hold.claim, session) != hold.fingerprint
