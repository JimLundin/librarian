from dataclasses import dataclass
from typing import Final, assert_never, final
lazy from collections.abc import Sequence

from ordered.types import FrozenList, FrozenOrderedSet

from librarian.core.diff import Change, ChangeKind
from librarian.core.leases import ClaimResult, Conflict, Mode, Request

AUTO_INTENT: Final = "auto-claimed by write hook"
BLOCKED: Final = (
    "Librarian blocked this edit: another agent holds part of what you changed."
)
OPTIONS: Final = "Options: leave these symbols alone and do the rest of your task, wait and retry later, or ask the holder via the Conductor. Changing a body only conflicts with other body or signature holders; adding new functions never conflicts."


@final
@dataclass(frozen=True, slots=True)
class Decision:
    allowed: bool
    changes: FrozenList[Change]
    conflicts: FrozenList[Conflict]
    message: str


def required(change: Change) -> FrozenList[Request]:
    match change.kind:
        case ChangeKind.BODY:
            return FrozenList((Request(change.symbol_id, Mode.BODY),))
        case ChangeKind.SIGNATURE | ChangeKind.REMOVED:
            return FrozenList((Request(change.symbol_id, Mode.SIGNATURE),))
        case ChangeKind.ADDED:
            return FrozenList((
                Request(change.parent, Mode.ADD),
                Request(change.symbol_id, Mode.SIGNATURE),
            ))
        case _:
            assert_never(change.kind)


def needed(changes: Sequence[Change]) -> FrozenList[Request]:
    return FrozenList(
        FrozenOrderedSet(
            request for change in changes for request in required(change)
        )
    )


def decide(changes: Sequence[Change], result: ClaimResult) -> Decision:
    if result.ok:
        return Decision(
            allowed=True,
            changes=FrozenList(changes),
            conflicts=FrozenList(),
            message="",
        )
    message = (
        f"Librarian: {result.error}"
        if result.error is not None
        else format_conflicts(result.conflicts)
    )
    return Decision(
        allowed=False,
        changes=FrozenList(changes),
        conflicts=result.conflicts,
        message=message,
    )


def format_conflicts(conflicts: Sequence[Conflict]) -> str:
    return "\n".join((
        BLOCKED,
        *(f"  - {conflict}" for conflict in conflicts),
        OPTIONS,
    ))
