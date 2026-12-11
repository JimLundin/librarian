from typing import final
lazy from collections.abc import Sequence

from std.collections import FrozenList
from std.record import record

from librarian.core.claims import hold_of
from librarian.core.diff import CONTRACT_CHANGES, Change, ChangeKind
from librarian.core.holds import drifted, fingerprint
lazy from librarian.core.claims import Held
lazy from librarian.core.holds import AgentName, Commit, HoldId, WorktreeRoot
lazy from librarian.core.keys import Key, KeySession


@final
@record
class Message:
    hold: HoldId
    agent: AgentName
    text: str


@final
@record
class Notice:
    id: int
    hold: HoldId
    agent: AgentName
    message: str


@final
@record
class Rebased:
    hold: HoldId
    fingerprint: Key
    base: Commit | None


@final
@record
class Drift:
    messages: FrozenList[Message]
    rebased: FrozenList[Rebased]


def contract_changes(changes: Sequence[Change]) -> FrozenList[Change]:
    return FrozenList(
        change for change in changes if change.kind in CONTRACT_CHANGES
    )


def _verb(change: Change) -> str:
    match change.kind:
        case ChangeKind.REMOVED:
            return "removed"
        case _:
            return "changed the signature of"


def committed(author: AgentName, *, changes: Sequence[Change]) -> str:
    contract = contract_changes(changes)
    if not contract:
        return f"{author} changed code"
    return f"{author} " + "; ".join(
        f"{_verb(change)} {change.symbol_id}" for change in contract
    )


def moved(head: Commit | None) -> str:
    return f"HEAD moved to {head}"


def drift(
    cause: str,
    *,
    considered: Sequence[Held],
    session: KeySession,
    base: Commit | None,
) -> Drift:
    tree = session.tree
    return Drift(
        messages=FrozenList(
            Message(
                hold=held.id,
                agent=held.agent,
                text=f"{cause}. Your hold {held.id} reads what changed: re-read it before relying on the old contract.",
            )
            for held in considered
            if drifted(hold_of(held, tree=tree), session=session)
        ),
        rebased=FrozenList(
            Rebased(
                hold=held.id,
                fingerprint=fingerprint(
                    hold_of(held, tree=tree).claim, session=session
                ),
                base=base,
            )
            for held in considered
        ),
    )


@final
@record
class AgentAt:
    agent: AgentName
    worktree: WorktreeRoot


def _others_here(held: Held, *, author: AgentAt) -> bool:
    return held.agent != author.agent and held.worktree == author.worktree


def _behind(held: Held, *, holder: AgentAt, head: Commit | None) -> bool:
    return (
        held.agent == holder.agent
        and held.worktree == holder.worktree
        and held.base != head
    )


def by_others(
    live: Sequence[Held],
    *,
    author: AgentAt,
    changes: Sequence[Change],
    session: KeySession,
    base: Commit | None,
) -> Drift:
    return drift(
        committed(author.agent, changes=changes),
        considered=FrozenList(
            held for held in live if _others_here(held, author=author)
        ),
        session=session,
        base=base,
    )


def since_base(
    live: Sequence[Held],
    *,
    holder: AgentAt,
    session: KeySession,
    head: Commit | None,
) -> Drift:
    return drift(
        moved(head),
        considered=FrozenList(
            held for held in live if _behind(held, holder=holder, head=head)
        ),
        session=session,
        base=head,
    )
