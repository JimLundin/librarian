from typing import assert_never, final
lazy from collections.abc import Sequence

from std.collections import FrozenList, FrozenOrderedDict, FrozenOrderedSet
from std.record import record
lazy from std.collections import OrderedSet

from librarian.core.digests import Digest
from librarian.core.edges import EdgeKind
from librarian.core.grouping import group
from librarian.core.holds import Aspect, Commit, Read
from librarian.core.selection import (
    Closure,
    Defines,
    Exactly,
    One,
    UsedBy,
    Uses,
    all_symbols,
)
from librarian.core.symbols import (
    TOPLEVEL,
    Class,
    Constant,
    Declaration,
    SymbolId,
    declarations,
    scope_of,
)
from librarian.core.tree import File, RepoPath
lazy from librarian.core.keys import KeySession
lazy from librarian.core.selection import Graph
lazy from librarian.core.symbols import Symbol
lazy from librarian.core.tree import FileTree


@final
@record
class ModuleStart:
    path: RepoPath


@final
@record
class CodeStart:
    path: RepoPath
    line: int


type Start = ModuleStart | CodeStart


@final
@record
class Recording:
    test: RepoPath
    content: Digest
    commit: Commit
    symbols: FrozenOrderedSet[SymbolId]
    opened: FrozenOrderedSet[RepoPath]


def _holds(declaration: Declaration, *, line: int) -> bool:
    return declaration.span.start.line <= line <= declaration.span.end.line


def _lines(declaration: Declaration) -> int:
    return declaration.span.end.line - declaration.span.start.line


def _enclosing(found: Sequence[Declaration], *, start: CodeStart) -> SymbolId:
    held = min(
        (each for each in found if _holds(each, line=start.line)),
        key=_lines,
        default=None,
    )
    return (
        held.id
        if held is not None
        else SymbolId(path=start.path, qualname=TOPLEVEL)
    )


def _module(
    path: RepoPath, *, found: Sequence[Declaration]
) -> FrozenList[SymbolId]:
    return FrozenList((
        SymbolId(path=path, qualname=TOPLEVEL),
        *(each.id for each in found if isinstance(each, Constant)),
    ))


def _file_ran(
    path: RepoPath, *, found: Sequence[Declaration], starts: Sequence[Start]
) -> FrozenList[SymbolId]:
    if not starts:
        return FrozenList()
    return FrozenList((
        *(
            _enclosing(found, start=start)
            for start in starts
            if isinstance(start, CodeStart)
        ),
        *_module(path, found=found),
    ))


def ran(
    symbols: Sequence[Symbol], *, starts: Sequence[Start]
) -> FrozenOrderedSet[SymbolId]:
    started = group(FrozenList((start.path, start) for start in starts))
    return FrozenOrderedSet(
        symbol_id
        for path, found in group(
            FrozenList((each.id.path, each) for each in symbols)
        ).items()
        for symbol_id in _file_ran(
            path,
            found=declarations(FrozenList(found)),
            starts=FrozenList(started.get(path, ())),
        )
    )


def _owners(
    ran: OrderedSet[Symbol], *, graph: Graph
) -> FrozenOrderedSet[Class]:
    scopes = FrozenOrderedSet(scope_of(symbol) for symbol in ran)
    return FrozenOrderedSet(
        owner
        for scope in scopes
        if isinstance(owner := graph.by_id.get(scope), Class)
    )


def _subclasses(owner: Class, *, tree: FileTree) -> Closure:
    return Closure(
        step=UsedBy(
            of=One(symbol=owner),
            within=all_symbols(tree),
            kinds=FrozenOrderedSet((EdgeKind.IMPLEMENTS,)),
        )
    )


def _owned(owner: Class, *, tree: FileTree) -> FrozenList[Read]:
    return FrozenList((
        Read(selection=One(symbol=owner), aspect=Aspect.BODY),
        Read(selection=One(symbol=owner), aspect=Aspect.MEMBERS),
        Read(selection=_subclasses(owner, tree=tree), aspect=Aspect.MEMBERS),
    ))


def _opened(path: RepoPath, *, tree: FileTree) -> FrozenList[Read]:
    match tree.file(path):
        case File() as file:
            return FrozenList((
                Read(selection=Exactly(file=file), aspect=Aspect.BODY),
            ))
        case _:
            return FrozenList()


def _recorded(
    test: File, *, recording: Recording, session: KeySession
) -> FrozenList[Read]:
    graph = session.graph
    ran = FrozenOrderedSet(
        symbol
        for symbol_id in recording.symbols
        if (symbol := graph.by_id.get(symbol_id)) is not None
    )
    return FrozenList((
        *(
            Read(selection=One(symbol=symbol), aspect=Aspect.BODY)
            for symbol in ran
        ),
        *(
            read
            for owner in _owners(ran, graph=graph)
            for read in _owned(owner, tree=session.tree)
        ),
        Read(selection=Exactly(file=test), aspect=Aspect.BODY),
        *(
            read
            for path in recording.opened
            for read in _opened(path, tree=session.tree)
        ),
    ))


def _static(test: File, *, tree: FileTree) -> FrozenList[Read]:
    uses = Uses(of=Defines(of=Exactly(file=test)), within=all_symbols(tree))
    return FrozenList((
        Read(selection=Exactly(file=test), aspect=Aspect.BODY),
        Read(selection=Closure(step=uses), aspect=Aspect.BODY),
    ))


def reads_for_test(
    test: File, *, recording: Recording | None, session: KeySession
) -> FrozenList[Read]:
    match recording:
        case Recording(content=content) if content == session.content(
            test.path
        ):
            return _recorded(test, recording=recording, session=session)
        case _:
            return _static(test, tree=session.tree)


@final
@record
class Covered:
    symbol: Symbol
    tests: FrozenOrderedDict[File, Recording]


@final
@record
class Uncovered:
    symbol: Symbol


type Coverage = Covered | Uncovered


def coverage(
    symbol: Symbol, *, recordings: Sequence[Recording], tree: FileTree
) -> Coverage:
    tests = FrozenOrderedDict(
        (test, recording)
        for recording in recordings
        if symbol.id in recording.symbols
        and isinstance(test := tree.file(recording.test), File)
    )
    if not tests:
        return Uncovered(symbol=symbol)
    return Covered(symbol=symbol, tests=tests)


def reads_for_coverage(
    coverage: Coverage, *, session: KeySession
) -> FrozenList[Read]:
    own = Read(selection=One(symbol=coverage.symbol), aspect=Aspect.BODY)
    match coverage:
        case Covered(tests=tests):
            return FrozenList((
                own,
                *(
                    read
                    for test, recording in tests.items()
                    for read in reads_for_test(
                        test, recording=recording, session=session
                    )
                ),
            ))
        case Uncovered():
            return FrozenList((own,))
        case _:
            assert_never(coverage)
