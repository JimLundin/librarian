from dataclasses import dataclass
from enum import StrEnum, auto
from typing import Final, final, override
lazy from collections.abc import Mapping

from ordered.types import FrozenList, FrozenOrderedDict, FrozenOrderedSet

from librarian.core.symbols import Symbol, SymbolId, extract
lazy from librarian.core.tree import RepoPath


class ChangeKind(StrEnum):
    ADDED = auto()
    REMOVED = auto()
    SIGNATURE = auto()
    BODY = auto()


CONTRACT_CHANGES: Final = FrozenOrderedSet((
    ChangeKind.SIGNATURE,
    ChangeKind.REMOVED,
))


@final
@dataclass(frozen=True, slots=True)
class Change:
    symbol_id: SymbolId
    kind: ChangeKind
    parent: SymbolId

    @override
    def __str__(self) -> str:
        return f"{self.kind.value:<9} {self.symbol_id}"


def _modification(before: Symbol, after: Symbol) -> ChangeKind | None:
    if before.signature != after.signature:
        return ChangeKind.SIGNATURE
    if before.body != after.body:
        return ChangeKind.BODY
    return None


def _modified(sid: SymbolId, before: Symbol, after: Symbol) -> Change | None:
    kind = _modification(before, after)
    return Change(sid, kind, after.scope) if kind is not None else None


def _change(
    sid: SymbolId, before: Symbol | None, after: Symbol | None
) -> Change | None:
    match before, after:
        case None, Symbol():
            return Change(sid, ChangeKind.ADDED, after.scope)
        case Symbol(), None:
            return Change(sid, ChangeKind.REMOVED, before.scope)
        case Symbol(), Symbol():
            return _modified(sid, before, after)
        case _:
            return None


def diff_symbols(
    old: Mapping[SymbolId, Symbol], new: Mapping[SymbolId, Symbol]
) -> FrozenList[Change]:
    changes = (
        _change(sid, old.get(sid), new.get(sid))
        for sid in FrozenOrderedSet((*new, *old))
    )
    return FrozenList(
        sorted(
            (change for change in changes if change is not None),
            key=lambda change: (change.symbol_id, change.kind.value),
        )
    )


def _symbols(path: RepoPath, source: bytes | None) -> Mapping[SymbolId, Symbol]:
    return extract(path, source) if source is not None else FrozenOrderedDict()


def diff_source(
    path: RepoPath, old: bytes | None, new: bytes | None
) -> FrozenList[Change]:
    return diff_symbols(_symbols(path, old), _symbols(path, new))
