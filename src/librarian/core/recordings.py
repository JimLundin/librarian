from dataclasses import dataclass
from typing import final
lazy from collections.abc import Sequence

from standards_runtime.collections import FrozenList, FrozenOrderedSet
lazy from standards_runtime.collections import OrderedSet

from librarian.core.digests import Digest
from librarian.core.edges import EdgeKind
from librarian.core.grouping import group
from librarian.core.holds import Aspect, Commit, Read
from librarian.core.selection import (
    Closure,
    Defines,
    Exactly,
    One,
    Under,
    UsedBy,
    Uses,
)
from librarian.core.symbols import (
    TOPLEVEL,
    Class,
    Constant,
    Declaration,
    SymbolId,
    WireId,
    declarations,
    scope_of,
)
from librarian.core.tree import File, RepoPath, WirePath
lazy from librarian.core.keys import KeySession
lazy from librarian.core.selection import Graph
lazy from librarian.core.symbols import Symbol
lazy from librarian.core.tree import FileTree


@final
@dataclass(frozen=True, slots=True)
class ModuleStart:
    path: RepoPath


@final
@dataclass(frozen=True, slots=True)
class CodeStart:
    path: RepoPath
    line: int


type Start = ModuleStart | CodeStart


@final
@dataclass(frozen=True, slots=True)
class Recording:
    test: WirePath
    content: Digest
    commit: Commit
    symbols: FrozenOrderedSet[WireId]
    opened: FrozenOrderedSet[WirePath]


def _holds(declaration: Declaration, line: int) -> bool:
    return declaration.span.start.line <= line <= declaration.span.end.line


def _lines(declaration: Declaration) -> int:
    return declaration.span.end.line - declaration.span.start.line


def _enclosing(found: Sequence[Declaration], start: CodeStart) -> SymbolId:
    held = min(
        (each for each in found if _holds(each, start.line)),
        key=_lines,
        default=None,
    )
    return (
        held.id
        if held is not None
        else SymbolId(path=start.path, qualname=TOPLEVEL)
    )


def _module(
    path: RepoPath, found: Sequence[Declaration]
) -> FrozenList[SymbolId]:
    return FrozenList((
        SymbolId(path=path, qualname=TOPLEVEL),
        *(each.id for each in found if isinstance(each, Constant)),
    ))


def _file_ran(
    path: RepoPath, found: Sequence[Declaration], starts: Sequence[Start]
) -> FrozenList[SymbolId]:
    if not starts:
        return FrozenList()
    return FrozenList((
        *(
            _enclosing(found, start)
            for start in starts
            if isinstance(start, CodeStart)
        ),
        *_module(path, found),
    ))


def ran(
    symbols: Sequence[Symbol], starts: Sequence[Start]
) -> FrozenOrderedSet[SymbolId]:
    started = group(FrozenList((start.path, start) for start in starts))
    return FrozenOrderedSet(
        symbol_id
        for path, found in group(
            FrozenList((each.id.path, each) for each in symbols)
        ).items()
        for symbol_id in _file_ran(
            path,
            declarations(FrozenList(found)),
            FrozenList(started.get(path, ())),
        )
    )


def _owners(ran: OrderedSet[Symbol], graph: Graph) -> FrozenOrderedSet[Class]:
    scopes = FrozenOrderedSet(scope_of(symbol) for symbol in ran)
    return FrozenOrderedSet(
        symbol
        for symbol in graph.symbols
        if isinstance(symbol, Class) and symbol.id in scopes
    )


def _subclasses(owner: Class, tree: FileTree) -> Closure:
    return Closure(
        UsedBy(
            One(owner),
            Defines(Under(tree.root)),
            FrozenOrderedSet((EdgeKind.IMPLEMENTS,)),
        )
    )


def _owned(owner: Class, tree: FileTree) -> FrozenList[Read]:
    return FrozenList((
        Read(One(owner), Aspect.BODY),
        Read(One(owner), Aspect.MEMBERS),
        Read(_subclasses(owner, tree), Aspect.MEMBERS),
    ))


def _opened(path: RepoPath, tree: FileTree) -> FrozenList[Read]:
    match tree.file(path):
        case File() as file:
            return FrozenList((Read(Exactly(file), Aspect.BODY),))
        case _:
            return FrozenList()


def _recorded(
    test: File, recording: Recording, session: KeySession
) -> FrozenList[Read]:
    graph = session.graph
    ran = FrozenOrderedSet(
        symbol for symbol in graph.symbols if symbol.id in recording.symbols
    )
    return FrozenList((
        *(Read(One(symbol), Aspect.BODY) for symbol in ran),
        *(
            read
            for owner in _owners(ran, graph)
            for read in _owned(owner, session.tree)
        ),
        Read(Exactly(test), Aspect.BODY),
        *(
            read
            for path in recording.opened
            for read in _opened(path, session.tree)
        ),
    ))


def _static(test: File, tree: FileTree) -> FrozenList[Read]:
    uses = Uses(
        Defines(Exactly(test)),
        Defines(Under(tree.root)),
        FrozenOrderedSet(EdgeKind),
    )
    return FrozenList((
        Read(Exactly(test), Aspect.BODY),
        Read(Closure(uses), Aspect.BODY),
    ))


def reads_for_test(
    test: File, recording: Recording | None, session: KeySession
) -> FrozenList[Read]:
    match recording:
        case Recording(content=content) if content == session.digests.get(
            test.path
        ):
            return _recorded(test, recording, session)
        case _:
            return _static(test, session.tree)
