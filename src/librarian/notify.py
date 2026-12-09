"""Change notices: tell agents when a contract they work against moved.

Research on parallel agents found that a short note describing a concurrent
change rescues most runs that would otherwise break after a clean merge, so
this is cheap and high-value. Notices say *how* each recipient's code depends
on the change ("Invoice.amount calls it", "Item as Priced.price implements it"),
so the agent knows what to re-check.
"""

from __future__ import annotations

from pathlib import Path

from .diff import Change, ChangeKind
from .edges import CONTRACT_KINDS, PHRASES
from .graph import Graph, load_graph
from .leases import LeaseStore


def notify_contract_changes(
    store: LeaseStore,
    root: Path,
    author: str,
    changes: list[Change],
    graph: Graph | None = None,
) -> int:
    """Post a notice to every other agent holding a lease on the changed symbol
    or on code that depends on its contract. Returns notices posted."""
    contract = [
        c
        for c in changes
        if c.kind in (ChangeKind.SIGNATURE, ChangeKind.REMOVED)
    ]
    if not contract:
        return 0
    graph = graph or load_graph(root)
    posted = 0
    for change in contract:
        # Imports alone don't break on a signature change; calls, types, fields and impls do.
        uses = [
            e
            for e in graph.edges_to(change.symbol_id)
            if e.kind in CONTRACT_KINDS
        ]
        how: dict[str, set[str]] = {}
        for e in uses:
            how.setdefault(e.src, set()).add(PHRASES[e.kind])
        verb = (
            "removed"
            if change.kind is ChangeKind.REMOVED
            else "changed the signature of"
        )
        recipients: dict[str, list[str]] = {}
        for sid in [change.symbol_id, *sorted(how)]:
            for lease in store.who_owns(sid):
                if lease.agent != author:
                    detail = (
                        f"{sid} ({', '.join(sorted(how[sid]))})"
                        if sid in how
                        else f"{sid} (you hold it)"
                    )
                    recipients.setdefault(lease.agent, [])
                    if detail not in recipients[lease.agent]:
                        recipients[lease.agent].append(detail)
        for agent, touched in recipients.items():
            msg = (
                f"{author} {verb} {change.symbol_id}. "
                f"Your leased code depends on it: {'; '.join(touched)}. "
                "Re-read it before relying on the old contract."
            )
            store.post_notice(agent, change.symbol_id, msg)
            posted += 1
    return posted
