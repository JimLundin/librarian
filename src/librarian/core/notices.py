from dataclasses import dataclass
from typing import final
lazy from collections.abc import Sequence

from standards_runtime.collections import FrozenList

from librarian.core.claims import hold_of
from librarian.core.diff import CONTRACT_CHANGES, Change, ChangeKind
from librarian.core.holds import drifted, fingerprint
lazy from librarian.core.claims import Held
lazy from librarian.core.holds import AgentName, Commit, HoldId
lazy from librarian.core.keys import Key, KeySession


@final
@dataclass(frozen=True, slots=True)
class Message:
    hold: HoldId
    agent: AgentName
    text: str


@final
@dataclass(frozen=True, slots=True)
class Notice:
    id: int
    hold: HoldId
    agent: AgentName
    message: str


@final
@dataclass(frozen=True, slots=True)
class Rebased:
    hold: HoldId
    fingerprint: Key
    base: Commit | None


@final
@dataclass(frozen=True, slots=True)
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


def committed(author: AgentName, changes: Sequence[Change]) -> str:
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
    considered: Sequence[Held],
    session: KeySession,
    base: Commit | None,
) -> Drift:
    tree = session.tree
    return Drift(
        FrozenList(
            Message(
                held.id,
                held.agent,
                f"{cause}. Your hold {held.id} reads what changed: re-read it before relying on the old contract.",
            )
            for held in considered
            if drifted(hold_of(held, tree), session)
        ),
        FrozenList(
            Rebased(
                held.id, fingerprint(hold_of(held, tree).claim, session), base
            )
            for held in considered
        ),
    )


def by_others(
    author: AgentName,
    changes: Sequence[Change],
    session: KeySession,
    base: Commit | None,
    live: Sequence[Held],
) -> Drift:
    return drift(
        committed(author, changes),
        FrozenList(held for held in live if held.agent != author),
        session,
        base,
    )


def since_base(
    agent: AgentName,
    session: KeySession,
    head: Commit | None,
    live: Sequence[Held],
) -> Drift:
    return drift(
        moved(head),
        FrozenList(
            held for held in live if held.agent == agent and held.base != head
        ),
        session,
        head,
    )
