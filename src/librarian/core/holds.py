from dataclasses import dataclass, field, replace
from enum import StrEnum, auto
from hashlib import sha256
from json import dumps
from typing import Final, NewType, assert_never, final
lazy from collections.abc import Sequence

from standards_runtime.collections import FrozenList, FrozenOrderedDict, FrozenOrderedSet
lazy from standards_runtime.collections import OrderedSet

from librarian.core.digests import Digest
from librarian.core.edges import EdgeKind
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
from librarian.core.symbols import (
    Alias,
    Class,
    Constant,
    Contract,
    File,
    Function,
    TopLevel,
)
lazy from librarian.core.keys import CheckName, KeySession, Scope, Tool, Version
lazy from librarian.core.selection import Graph, Selection
lazy from librarian.core.symbols import (
    Symbol,
    SymbolId,
    module_id,
    scope_of,
    signature_of,
)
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
class Read:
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
    reads: FrozenList[Read]
    intent: Intent


@final
@dataclass(frozen=True, slots=True)
class Hold:
    id: HoldId
    claim: Claim
    fingerprint: Key
    base: Commit | None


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
    uses = Uses(written, Defines(Under(tree.root)), FrozenOrderedSet(EdgeKind))
    reads = FrozenList((Read(uses, Aspect.SIGNATURE),))
    return Claim(agent, FrozenList(writes), reads, intent)


def widened(claim: Claim, wider: Read) -> Claim:
    return replace(claim, reads=FrozenList((*claim.reads, wider)))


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
        symbol.id
        for read in claim.reads
        for symbol in symbols_of(select(read.selection, tree, graph))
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


def _members(symbol: Symbol, graph: Graph) -> FrozenList[str]:
    return FrozenList(
        sorted(
            str(member.id)
            for member in graph.defines.get(symbol.id.path, ())
            if member.id != symbol.id and scope_of(member) == symbol.id
        )
    )


def _bodied(symbol: Symbol) -> FrozenList[Digest]:
    match symbol:
        case (
            Function(signature=signature, body=body)
            | Class(signature=signature, body=body)
            | Constant(signature=signature, body=body)
        ):
            return FrozenList((signature, body))
        case Contract(signature=signature) | Alias(signature=signature):
            return FrozenList((signature,))
        case TopLevel(body=body):
            return FrozenList((body,))
        case File(content=content):
            return FrozenList((content,))
        case _:
            assert_never(symbol)


def _hashed(symbol: Symbol, aspect: Aspect, graph: Graph) -> FrozenList[str]:
    name = str(symbol.id)
    match aspect:
        case Aspect.SIGNATURE:
            return FrozenList((name, signature_of(symbol)))
        case Aspect.BODY:
            return FrozenList((name, aspect, *_bodied(symbol)))
        case Aspect.MEMBERS:
            return FrozenList((name, aspect, *_members(symbol, graph)))
        case _:
            assert_never(aspect)


def fingerprint(claim: Claim, session: KeySession) -> Key:
    tree, graph = session.tree, session.graph
    found = FrozenList(
        (read.aspect, select(read.selection, tree, graph))
        for read in claim.reads
    )
    symbols = FrozenOrderedSet(
        _hashed(symbol, aspect, graph)
        for aspect, nodes in found
        for symbol in symbols_of(nodes)
    )
    files = FrozenOrderedSet(
        (str(file.path), digest)
        for _, nodes in found
        for file in files_of(nodes)
        if (digest := session.digests.get(file.path)) is not None
    )
    document = {
        "holder": _holder(claim.holder),
        "symbols": sorted(symbols),
        "files": sorted(files),
    }
    encoded = dumps(document, separators=(",", ":")).encode()
    return Key(sha256(encoded).hexdigest())


def drifted(hold: Hold, session: KeySession) -> bool:
    return fingerprint(hold.claim, session) != hold.fingerprint
