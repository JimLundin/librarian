"""Symbol-level diff between two versions of a file."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from .symbols import Symbol, extract


class ChangeKind(str, Enum):
    ADDED = "added"
    REMOVED = "removed"
    SIGNATURE = "signature"
    BODY = "body"


@dataclass(frozen=True)
class Change:
    symbol_id: str
    kind: ChangeKind
    parent: str

    def __str__(self) -> str:
        return f"{self.kind.value:<9} {self.symbol_id}"


def diff_symbols(
    old: dict[str, Symbol], new: dict[str, Symbol]
) -> list[Change]:
    changes: list[Change] = []
    for sid, sym in new.items():
        before = old.get(sid)
        if before is None:
            changes.append(Change(sid, ChangeKind.ADDED, sym.parent))
        elif before.header_hash != sym.header_hash:
            changes.append(Change(sid, ChangeKind.SIGNATURE, sym.parent))
        elif before.body_hash != sym.body_hash:
            changes.append(Change(sid, ChangeKind.BODY, sym.parent))
    for sid, sym in old.items():
        if sid not in new:
            changes.append(Change(sid, ChangeKind.REMOVED, sym.parent))
    return sorted(changes, key=lambda c: (c.symbol_id, c.kind.value))


def diff_source(
    path: str, old: bytes | None, new: bytes | None
) -> list[Change]:
    """Diff two versions of ``path``. ``None`` means the file does not exist."""
    before = extract(path, old) if old is not None else {}
    after = extract(path, new) if new is not None else {}
    return diff_symbols(before, after)
