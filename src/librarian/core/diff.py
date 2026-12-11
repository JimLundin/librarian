from enum import StrEnum, auto
from typing import Final, final, override
lazy from collections.abc import Mapping

from standards_runtime.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
)
from standards_runtime.records import record

from librarian.core.symbols import (
    SymbolId,
    body_of,
    extract,
    scope_of,
    signature_of,
)
lazy from librarian.core.symbols import Symbol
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
@record
class Change:
    symbol_id: SymbolId
    kind: ChangeKind
    parent: SymbolId

    @override
    def __str__(self) -> str:
        return f"{self.kind.value:<9} {self.symbol_id}"


def _modification(before: Symbol, *, after: Symbol) -> ChangeKind | None:
    if signature_of(before) != signature_of(after):
        return ChangeKind.SIGNATURE
    if body_of(before) != body_of(after):
        return ChangeKind.BODY
    return None


def _modified(sid: SymbolId, *, before: Symbol, after: Symbol) -> Change | None:
    kind = _modification(before, after=after)
    return (
        Change(symbol_id=sid, kind=kind, parent=scope_of(after))
        if kind is not None
        else None
    )


def _change(
    sid: SymbolId, *, before: Symbol | None, after: Symbol | None
) -> Change | None:
    match before, after:
        case None, None:
            return None
        case None, added:
            return Change(
                symbol_id=sid, kind=ChangeKind.ADDED, parent=scope_of(added)
            )
        case removed, None:
            return Change(
                symbol_id=sid, kind=ChangeKind.REMOVED, parent=scope_of(removed)
            )
        case _, _:
            return _modified(sid, before=before, after=after)


def diff_symbols(
    old: Mapping[SymbolId, Symbol], *, new: Mapping[SymbolId, Symbol]
) -> FrozenList[Change]:
    changes = (
        _change(sid, before=old.get(sid), after=new.get(sid))
        for sid in FrozenOrderedSet((*new, *old))
    )
    return FrozenList(
        sorted(
            (change for change in changes if change is not None),
            key=lambda change: (change.symbol_id, change.kind.value),
        )
    )


def source_symbols(
    path: RepoPath, *, source: bytes | None
) -> Mapping[SymbolId, Symbol]:
    return (
        extract(path, source=source)
        if source is not None
        else FrozenOrderedDict()
    )
