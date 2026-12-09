from dataclasses import dataclass
from typing import Literal
lazy from pathlib import Path

from ordered.types import FrozenList

from librarian.core import render
from librarian.core.leases import Mode, Request
from librarian.shell.console import OK, REFUSED, agent, write
from librarian.shell.git import db_path, head_commit
from librarian.shell.leases import LeaseStore
lazy from librarian.core.wire import Listed


def _store(root: Path) -> LeaseStore:
    return LeaseStore(db_path(root))


@dataclass(frozen=True, slots=True)
class ClaimCommand:
    command: Literal["claim"]
    repo: str
    symbols: Listed[str]
    mode: Mode
    intent: str
    agent: str | None

    def run(self, root: Path) -> int:
        result = _store(root).claim(
            agent(self.agent),
            FrozenList(Request(sid, self.mode) for sid in self.symbols),
            self.intent,
            head_commit(root),
        )
        write(render.claim(result))
        return OK if result.ok else REFUSED


@dataclass(frozen=True, slots=True)
class ReleaseCommand:
    command: Literal["release"]
    repo: str
    symbols: Listed[str]
    agent: str | None

    def run(self, root: Path) -> int:
        count = _store(root).release(agent(self.agent), self.symbols)
        write(f"released {count}\n")
        return OK


@dataclass(frozen=True, slots=True)
class RenewCommand:
    command: Literal["renew"]
    repo: str
    agent: str | None

    def run(self, root: Path) -> int:
        write(f"renewed {_store(root).renew(agent(self.agent))}\n")
        return OK


@dataclass(frozen=True, slots=True)
class StatusCommand:
    command: Literal["status"]
    repo: str
    agent: str | None

    def run(self, root: Path) -> int:
        store = _store(root)
        leases = store.leases_for(self.agent) if self.agent else store.active()
        write(render.status(leases))
        return OK


@dataclass(frozen=True, slots=True)
class NoticesCommand:
    command: Literal["notices"]
    repo: str
    agent: str | None
    peek: bool

    def run(self, root: Path) -> int:
        found = _store(root).notices(agent(self.agent), mark_seen=not self.peek)
        write(render.lines(FrozenList(notice.message for notice in found)))
        return OK


@dataclass(frozen=True, slots=True)
class ExpireCommand:
    command: Literal["expire"]
    repo: str

    @staticmethod
    def run(root: Path) -> int:
        write(f"expired {_store(root).expire()}\n")
        return OK
