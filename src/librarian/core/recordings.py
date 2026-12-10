from dataclasses import dataclass
from typing import final
lazy from collections.abc import Sequence

from ordered.types import FrozenList, FrozenOrderedSet

from librarian.core.digests import Digest
from librarian.core.grouping import group
from librarian.core.holds import Commit
from librarian.core.symbols import (
    TOPLEVEL,
    Constant,
    Declaration,
    SymbolId,
    WireId,
    declarations,
)
from librarian.core.tree import RepoPath, WirePath
lazy from librarian.core.symbols import Symbol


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
    return held.id if held is not None else SymbolId(start.path, TOPLEVEL)


def _module(
    path: RepoPath, found: Sequence[Declaration]
) -> FrozenList[SymbolId]:
    return FrozenList((
        SymbolId(path, TOPLEVEL),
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
