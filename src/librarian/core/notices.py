from dataclasses import dataclass
from typing import final
lazy from collections.abc import Mapping, Sequence

from ordered.types import FrozenList, FrozenOrderedDict

from librarian.core.diff import CONTRACT_CHANGES, Change, ChangeKind
from librarian.core.grouping import group
lazy from librarian.core.edges import Edge
lazy from librarian.core.leases import Lease
lazy from librarian.core.symbols import SymbolId


@final
@dataclass(frozen=True, slots=True)
class Message:
    agent: str
    symbol_id: SymbolId
    text: str


def contract_changes(changes: Sequence[Change]) -> FrozenList[Change]:
    return FrozenList(
        change for change in changes if change.kind in CONTRACT_CHANGES
    )


def _how(uses: Sequence[Edge]) -> FrozenOrderedDict[SymbolId, str]:
    phrases = group(FrozenList((edge.src, edge.kind.phrase) for edge in uses))
    return FrozenOrderedDict(
        (src, ", ".join(sorted(found)))
        for src, found in sorted(phrases.items())
    )


def subjects(change: Change, uses: Sequence[Edge]) -> FrozenList[SymbolId]:
    return FrozenList((change.symbol_id, *_how(uses)))


def _detail(sid: SymbolId, how: Mapping[SymbolId, str]) -> str:
    phrase = how.get(sid)
    return f"{sid} ({phrase})" if phrase is not None else f"{sid} (you hold it)"


def messages(
    author: str,
    change: Change,
    uses: Sequence[Edge],
    holders: Mapping[SymbolId, Sequence[Lease]],
) -> FrozenList[Message]:
    how = _how(uses)
    recipients = group(
        FrozenList(
            (lease.agent, _detail(sid, how))
            for sid in subjects(change, uses)
            for lease in holders.get(sid, ())
            if lease.agent != author
        )
    )
    verb = (
        "removed"
        if change.kind is ChangeKind.REMOVED
        else "changed the signature of"
    )
    return FrozenList(
        Message(
            agent,
            change.symbol_id,
            f"{author} {verb} {change.symbol_id}. Your leased code depends on it: {'; '.join(details)}. Re-read it before relying on the old contract.",
        )
        for agent, details in recipients.items()
    )
