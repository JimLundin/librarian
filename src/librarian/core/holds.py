from dataclasses import asdict, field, replace
from enum import StrEnum, auto
from hashlib import sha256
from json import dumps
from typing import Final, NewType, assert_never, final
lazy from collections.abc import Sequence

from std.collections import FrozenList, FrozenOrderedDict, FrozenOrderedSet
from std.record import record
lazy from std.collections import OrderedSet

from librarian.core.digests import Digest, FileDigest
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
    settings_of,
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
WorktreeRoot = NewType("WorktreeRoot", str)


class Aspect(StrEnum):
    BODY = auto()
    SIGNATURE = auto()
    MEMBERS = auto()
    PRESENCE = auto()

    def clashes(self, other: Aspect) -> bool:
        return (self, other) in CLASHES


CLASHES: Final = FrozenOrderedSet((
    (Aspect.BODY, Aspect.BODY),
    (Aspect.BODY, Aspect.SIGNATURE),
    (Aspect.SIGNATURE, Aspect.BODY),
    (Aspect.SIGNATURE, Aspect.SIGNATURE),
    (Aspect.SIGNATURE, Aspect.MEMBERS),
    (Aspect.MEMBERS, Aspect.SIGNATURE),
    (Aspect.PRESENCE, Aspect.MEMBERS),
    (Aspect.MEMBERS, Aspect.PRESENCE),
))


@final
@record
class Write:
    selection: Selection
    aspect: Aspect


@final
@record
class Read:
    selection: Selection
    aspect: Aspect


@final
@record
class Agent:
    name: AgentName


@final
@record
class CheckRun:
    check: CheckName
    scope: Scope
    pins: FrozenOrderedDict[Tool, Version]
    inputs: FrozenOrderedDict[InputName, Digest] = field(
        default_factory=FrozenOrderedDict[InputName, Digest]
    )


type Holder = Agent | CheckRun


@final
@record
class Claim:
    holder: Holder
    writes: FrozenList[Write]
    reads: FrozenList[Read]
    intent: Intent


@final
@record
class Hold:
    id: HoldId
    claim: Claim
    fingerprint: Key
    base: Commit | None


@final
@record
class BothWrite:
    hold: Hold
    symbol: SymbolId
    wanted: Aspect
    held: Aspect


@final
@record
class WriteUnderRead:
    hold: Hold
    symbol: SymbolId
    writer: Holder


type Conflict = BothWrite | WriteUnderRead


@final
@record
class Written:
    symbol: SymbolId
    aspect: Aspect


def agent_claim(
    agent: Agent, *, writes: Sequence[Write], intent: Intent, tree: FileTree
) -> Claim:
    written = Union(parts=FrozenList(write.selection for write in writes))
    uses = Uses(
        of=written,
        within=Defines(of=Under(directory=tree.root)),
        kinds=FrozenOrderedSet(EdgeKind),
    )
    reads = FrozenList((Read(selection=uses, aspect=Aspect.SIGNATURE),))
    return Claim(
        holder=agent, writes=FrozenList(writes), reads=reads, intent=intent
    )


def widened(claim: Claim, *, wider: Read) -> Claim:
    return replace(claim, reads=FrozenList((*claim.reads, wider)))


def _targets(
    selection: Selection, *, tree: FileTree, graph: Graph
) -> FrozenOrderedSet[SymbolId]:
    match selection:
        case One(symbol=symbol):
            return FrozenOrderedSet((symbol.id,))
        case _:
            found = select(selection, tree=tree, graph=graph)
            return FrozenOrderedSet((
                *(module_id(file.path) for file in files_of(found)),
                *(symbol.id for symbol in symbols_of(found)),
            ))


def written(
    claim: Claim, *, tree: FileTree, graph: Graph
) -> FrozenOrderedSet[Written]:
    return FrozenOrderedSet(
        Written(symbol=symbol, aspect=write.aspect)
        for write in claim.writes
        for symbol in _targets(write.selection, tree=tree, graph=graph)
    )


def read_symbols(
    claim: Claim, *, tree: FileTree, graph: Graph
) -> FrozenOrderedSet[SymbolId]:
    return FrozenOrderedSet(
        symbol.id
        for read in claim.reads
        for symbol in symbols_of(select(read.selection, tree=tree, graph=graph))
    )


def _signatures(writes: OrderedSet[Written]) -> FrozenOrderedSet[SymbolId]:
    return FrozenOrderedSet(
        write.symbol for write in writes if write.aspect is Aspect.SIGNATURE
    )


def _against(
    claim: Claim, *, hold: Hold, tree: FileTree, graph: Graph
) -> FrozenList[Conflict]:
    wanted = written(claim, tree=tree, graph=graph)
    held = written(hold.claim, tree=tree, graph=graph)
    both = (
        BothWrite(
            hold=hold,
            symbol=mine.symbol,
            wanted=mine.aspect,
            held=theirs.aspect,
        )
        for mine in wanted
        for theirs in held
        if mine.symbol == theirs.symbol and mine.aspect.clashes(theirs.aspect)
    )
    under_their_reads = (
        WriteUnderRead(hold=hold, symbol=symbol, writer=claim.holder)
        for symbol in _signatures(wanted)
        & read_symbols(hold.claim, tree=tree, graph=graph)
    )
    under_my_reads = (
        WriteUnderRead(hold=hold, symbol=symbol, writer=hold.claim.holder)
        for symbol in _signatures(held)
        & read_symbols(claim, tree=tree, graph=graph)
    )
    return FrozenList((*both, *under_their_reads, *under_my_reads))


def conflicts(
    claim: Claim, *, holds: Sequence[Hold], tree: FileTree, graph: Graph
) -> FrozenList[Conflict]:
    return FrozenList(
        conflict
        for hold in holds
        if hold.claim.holder != claim.holder
        for conflict in _against(claim, hold=hold, tree=tree, graph=graph)
    )


@final
@record
class _AgentDocument:
    agent: AgentName


@final
@record
class _ScopeDocument:
    path: str
    part: str | None


@final
@record
class _CheckDocument:
    check: CheckName
    scope: _ScopeDocument
    pins: FrozenList[tuple[Tool, Version]]
    inputs: FrozenList[tuple[InputName, Digest]]


@final
@record
class _SettingDocument:
    file: str
    path: str
    digest: Digest


@final
@record
class _Document:
    holder: _AgentDocument | _CheckDocument
    symbols: FrozenList[FrozenList[str]]
    files: FrozenList[tuple[str, FileDigest]]
    present: FrozenList[str]
    settings: FrozenList[_SettingDocument]


def _setting_order(document: _SettingDocument) -> tuple[str, str]:
    return document.file, document.path


def _holder(holder: Holder) -> _AgentDocument | _CheckDocument:
    match holder:
        case Agent(name=name):
            return _AgentDocument(agent=name)
        case CheckRun(check=check, scope=scope, pins=pins, inputs=inputs):
            part = str(scope.part.path) if scope.part is not None else None
            return _CheckDocument(
                check=check,
                scope=_ScopeDocument(path=str(scope.path), part=part),
                pins=FrozenList(sorted(pins.items())),
                inputs=FrozenList(sorted(inputs.items())),
            )
        case _:
            assert_never(holder)


def _members(symbol: Symbol, *, graph: Graph) -> FrozenList[str]:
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


def _hashed(symbol: Symbol, *, aspect: Aspect, graph: Graph) -> FrozenList[str]:
    name = str(symbol.id)
    match aspect:
        case Aspect.SIGNATURE:
            return FrozenList((name, signature_of(symbol)))
        case Aspect.BODY:
            return FrozenList((name, aspect, *_bodied(symbol)))
        case Aspect.MEMBERS:
            return FrozenList((name, aspect, *_members(symbol, graph=graph)))
        case Aspect.PRESENCE:
            return FrozenList((name, aspect))
        case _:
            assert_never(aspect)


def fingerprint(claim: Claim, *, session: KeySession) -> Key:
    tree, graph = session.tree, session.graph
    found = FrozenList(
        (read.aspect, select(read.selection, tree=tree, graph=graph))
        for read in claim.reads
    )
    symbols = FrozenOrderedSet(
        _hashed(symbol, aspect=aspect, graph=graph)
        for aspect, nodes in found
        for symbol in symbols_of(nodes)
    )
    files = FrozenOrderedDict(
        (str(file.path), digest)
        for aspect, nodes in found
        if aspect is not Aspect.PRESENCE
        for file in files_of(nodes)
        if (digest := session.digests.get(file.path)) is not None
    )
    present = FrozenOrderedSet(
        str(file.path)
        for aspect, nodes in found
        if aspect is Aspect.PRESENCE
        for file in files_of(nodes)
    )
    settings = FrozenOrderedSet(
        _SettingDocument(
            file=str(setting.file.path), path=str(setting.path), digest=digest
        )
        for _, nodes in found
        for setting in settings_of(nodes)
        if (digest := graph.configs.digest_of(setting)) is not None
    )
    document = _Document(
        holder=_holder(claim.holder),
        symbols=FrozenList(sorted(symbols)),
        files=FrozenList(
            (path, digest)
            for path in sorted(files)
            if (digest := files.get(path)) is not None
        ),
        present=FrozenList(sorted(present)),
        settings=FrozenList(sorted(settings, key=_setting_order)),
    )
    encoded = dumps(asdict(document), separators=(",", ":")).encode()
    return Key(sha256(encoded).hexdigest())


def drifted(hold: Hold, *, session: KeySession) -> bool:
    return fingerprint(hold.claim, session=session) != hold.fingerprint
