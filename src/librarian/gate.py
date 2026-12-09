"""Pre-commit gate: the same lease rules as the hook, applied to staged files.

Catches anything that did not go through the hook (a human, a script, another
agent tool). On success it posts change notices for contract changes.
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import IO

from .check import check_changes
from .diff import Change, diff_source
from .leases import LeaseStore
from .notify import notify_contract_changes
from .repo import db_path, read_head, read_staged, staged_paths


def staged_changes(root: Path) -> list[Change]:
    changes: list[Change] = []
    for rel in staged_paths(root):
        changes += diff_source(
            rel, read_head(root, rel), read_staged(root, rel)
        )
    return changes


def run(
    root: Path, agent: str, notify: bool = True, stderr: IO[str] = sys.stderr
) -> int:
    changes = staged_changes(root)
    if not changes:
        return 0
    store = LeaseStore(db_path(root))
    try:
        decision = check_changes(store, agent, changes)
        if not decision.allowed:
            print(decision.message, file=stderr)
            return 1
        if notify:
            notify_contract_changes(store, root, agent, changes)
        return 0
    finally:
        store.close()
