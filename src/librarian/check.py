"""Decide whether an edit is allowed, given the agent's leases.

Used by the write hook (every edit) and the commit gate (every commit), so
both enforce exactly the same rules.

Policy: an edit to a free symbol is auto-claimed (optimistic, no ceremony);
an edit to a symbol another agent holds in a conflicting mode is blocked with
a message naming the holder and their intent, so the agent can re-plan.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .diff import Change, ChangeKind, diff_source
from .leases import Conflict, Lease, LeaseStore, Mode

AUTO_INTENT = "auto-claimed by write hook"


def required(change: Change) -> list[tuple[str, Mode]]:
    """Leases needed to make ``change``."""
    if change.kind is ChangeKind.BODY:
        return [(change.symbol_id, Mode.BODY)]
    if change.kind in (ChangeKind.SIGNATURE, ChangeKind.REMOVED):
        return [(change.symbol_id, Mode.SIGNATURE)]
    # ADDED: an add lease on the scope (compatible with almost everything) and
    # the new name itself, so two agents cannot add the same symbol.
    return [(change.parent, Mode.ADD), (change.symbol_id, Mode.SIGNATURE)]


@dataclass
class Decision:
    allowed: bool
    changes: list[Change]
    auto_claimed: list[Lease] = field(default_factory=list)
    conflicts: list[Conflict] = field(default_factory=list)
    message: str = ""


def check_changes(
    store: LeaseStore,
    agent: str,
    changes: list[Change],
    auto_claim: bool = True,
    intent: str = AUTO_INTENT,
) -> Decision:
    needs = list(dict.fromkeys(n for c in changes for n in required(c)))
    missing = [
        (sid, mode) for sid, mode in needs if not store.holds(agent, sid, mode)
    ]
    if not missing:
        return Decision(True, changes)

    if not auto_claim:
        lines = "\n".join(f"  - {mode.value} on {sid}" for sid, mode in missing)
        return Decision(
            False,
            changes,
            message=f"Librarian: you hold no lease for:\n{lines}",
        )

    result = store.claim(agent, missing, intent=intent)
    if result.ok:
        return Decision(True, changes, auto_claimed=result.granted)
    if result.error:
        return Decision(False, changes, message=f"Librarian: {result.error}")
    return Decision(
        False,
        changes,
        conflicts=result.conflicts,
        message=format_conflicts(result.conflicts),
    )


def check_write(
    store: LeaseStore,
    agent: str,
    path: str,
    old: bytes | None,
    new: bytes | None,
    **kwargs,
) -> Decision:
    return check_changes(store, agent, diff_source(path, old, new), **kwargs)


def format_conflicts(conflicts: list[Conflict]) -> str:
    lines = [
        "Librarian blocked this edit: another agent holds part of what you changed."
    ]
    lines += [f"  - {c}" for c in conflicts]
    lines.append(
        "Options: leave these symbols alone and do the rest of your task, "
        "wait and retry later, or ask the holder via the Conductor. "
        "Changing a body only conflicts with other body or signature holders; "
        "adding new functions never conflicts."
    )
    return "\n".join(lines)
