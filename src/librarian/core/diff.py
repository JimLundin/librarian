from dataclasses import dataclass
from enum import StrEnum, auto
from typing import Final, final, override
lazy from collections.abc import Mapping

from ordered.types import FrozenList, FrozenOrderedDict, FrozenOrderedSet

from librarian.core.symbols import Symbol, extract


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
    symbol_id: str
    kind: ChangeKind
    parent: str

    @override
    def __str__(self) -> str:
        return f"{self.kind.value:<9} {self.symbol_id}"


def _modification(before: Symbol, after: Symbol) -> ChangeKind | None:
    if before.header_hash != after.header_hash:
        return ChangeKind.SIGNATURE
    if before.body_hash != after.body_hash:
        return ChangeKind.BODY
    return None


def _modified(sid: str, before: Symbol, after: Symbol) -> Change | None:
    kind = _modification(before, after)
    return Change(sid, kind, after.parent) if kind is not None else None


def _change(
    sid: str, before: Symbol | None, after: Symbol | None
) -> Change | None:
    match before, after:
        case None, Symbol():
            return Change(sid, ChangeKind.ADDED, after.parent)
        case Symbol(), None:
            return Change(sid, ChangeKind.REMOVED, before.parent)
        case Symbol(), Symbol():
            return _modified(sid, before, after)
        case _:
            return None


def diff_symbols(
    old: Mapping[str, Symbol], new: Mapping[str, Symbol]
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


def _symbols(path: str, source: bytes | None) -> Mapping[str, Symbol]:
    return extract(path, source) if source is not None else FrozenOrderedDict()


def diff_source(
    path: str, old: bytes | None, new: bytes | None
) -> FrozenList[Change]:
    return diff_symbols(_symbols(path, old), _symbols(path, new))
