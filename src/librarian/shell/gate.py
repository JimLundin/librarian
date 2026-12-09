import sys
lazy from collections.abc import Sequence
lazy from pathlib import Path
lazy from typing import IO

from ordered.types import FrozenList

from librarian.core.diff import diff_source
from librarian.core.notices import contract_changes
from librarian.shell.git import (
    db_path,
    read_revision,
    read_staged,
    staged_paths,
)
from librarian.shell.graph import load_graph
from librarian.shell.leases import LeaseStore, check, notify
lazy from librarian.core.diff import Change

PASSED = 0
FAILED = 1


def staged_changes(root: Path) -> FrozenList[Change]:
    return FrozenList(
        change
        for rel in staged_paths(root)
        for change in diff_source(
            rel, read_revision(root, rel), read_staged(root, rel)
        )
    )


def _notify(
    root: Path, store: LeaseStore, agent: str, changes: Sequence[Change]
) -> None:
    contract = contract_changes(changes)
    if contract:
        _ = notify(store, load_graph(root), agent, contract)


def run(
    root: Path,
    agent: str,
    *,
    notify_agents: bool = True,
    stderr: IO[str] = sys.stderr,
) -> int:
    changes = staged_changes(root)
    store = LeaseStore(db_path(root))
    decision = check(store, agent, changes)
    if not decision.allowed:
        _ = stderr.write(f"{decision.message}\n")
        return FAILED
    _notify(root, store, agent, changes if notify_agents else ())
    return PASSED
