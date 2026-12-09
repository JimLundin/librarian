import json
import time
from dataclasses import dataclass, field
lazy from collections.abc import Callable, Sequence
lazy from pathlib import Path
lazy from sqlite3 import Connection

from ordered.types import FrozenList, FrozenOrderedDict
from pydantic import TypeAdapter

from librarian.core.check import AUTO_INTENT, Decision, decide, needed
from librarian.core.diff import diff_source
from librarian.core.edges import CONTRACT_KINDS
from librarian.core.leases import (
    DEFAULT_MAX_PER_AGENT,
    DEFAULT_TTL,
    ClaimResult,
    Lease,
    Notice,
    Request,
    plan_claim,
)
from librarian.core.notices import contract_changes, messages, subjects
from librarian.core.wire import Listed
from librarian.shell.database import connect, fetch, one, transaction
lazy from librarian.core.diff import Change
lazy from librarian.core.notices import Message
lazy from librarian.shell.graph import GraphStore

SCHEMA = """
CREATE TABLE IF NOT EXISTS leases (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    agent       TEXT NOT NULL,
    symbol_id   TEXT NOT NULL,
    mode        TEXT NOT NULL,
    intent      TEXT NOT NULL DEFAULT '',
    base_commit TEXT,
    created_at  REAL NOT NULL,
    expires_at  REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS leases_symbol ON leases(symbol_id);
CREATE INDEX IF NOT EXISTS leases_agent  ON leases(agent);
CREATE TABLE IF NOT EXISTS notices (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    agent      TEXT NOT NULL,
    symbol_id  TEXT NOT NULL,
    message    TEXT NOT NULL,
    created_at REAL NOT NULL,
    seen       INTEGER NOT NULL DEFAULT 0
);
"""

type LeaseRows = Listed[Lease]
LEASES = TypeAdapter[LeaseRows](LeaseRows)
type NoticeRows = Listed[Notice]
NOTICES = TypeAdapter[NoticeRows](NoticeRows)


@dataclass(frozen=True, slots=True)
class Count:
    count: int


type CountRows = Listed[Count]
COUNTS = TypeAdapter[CountRows](CountRows)


def _purge(db: Connection, now: float) -> None:
    _ = db.execute("DELETE FROM leases WHERE expires_at <= ?", (now,))


def _ids(values: Sequence[str]) -> str:
    return json.dumps(list(values))


@dataclass(frozen=True, slots=True)
class LeaseStore:
    path: Path
    ttl: float = DEFAULT_TTL
    max_per_agent: int = DEFAULT_MAX_PER_AGENT
    clock: Callable[[], float] = field(default=time.time)

    def __post_init__(self) -> None:
        with connect(self.path) as db:
            _ = db.executescript(SCHEMA)

    def claim(
        self,
        agent: str,
        requests: Sequence[Request],
        intent: str = "",
        base_commit: str | None = None,
    ) -> ClaimResult:
        now = self.clock()
        with transaction(self.path) as db:
            _purge(db, now)
            leases = fetch(
                db,
                LEASES,
                "SELECT id, agent, symbol_id, mode, intent, base_commit, expires_at FROM leases WHERE symbol_id IN (SELECT value FROM json_each(?))",
                (_ids([request.symbol_id for request in requests]),),
            )
            held = one(
                db,
                COUNTS,
                "SELECT COUNT(*) AS count FROM leases WHERE agent = ?",
                (agent,),
            )
            plan = plan_claim(
                agent, requests, leases, held.count, self.max_per_agent
            )
            granted = FrozenList(
                lease
                for request in plan.inserts
                for lease in fetch(
                    db,
                    LEASES,
                    "INSERT INTO leases(agent, symbol_id, mode, intent, base_commit, created_at, expires_at) VALUES (?, ?, ?, ?, ?, ?, ?) RETURNING id, agent, symbol_id, mode, intent, base_commit, expires_at",
                    (
                        agent,
                        request.symbol_id,
                        request.mode.value,
                        intent,
                        base_commit,
                        now,
                        now + self.ttl,
                    ),
                )
            )
            return ClaimResult(granted, plan.conflicts, plan.error)

    def renew(self, agent: str) -> int:
        now = self.clock()
        with transaction(self.path) as db:
            _purge(db, now)
            return db.execute(
                "UPDATE leases SET expires_at = ? WHERE agent = ?",
                (now + self.ttl, agent),
            ).rowcount

    def release(self, agent: str, symbol_ids: Sequence[str] = ()) -> int:
        with transaction(self.path) as db:
            if not symbol_ids:
                return db.execute(
                    "DELETE FROM leases WHERE agent = ?", (agent,)
                ).rowcount
            return db.execute(
                "DELETE FROM leases WHERE agent = ? AND symbol_id IN (SELECT value FROM json_each(?))",
                (agent, _ids(symbol_ids)),
            ).rowcount

    def who_owns(self, symbol_id: str) -> FrozenList[Lease]:
        with connect(self.path) as db:
            return fetch(
                db,
                LEASES,
                "SELECT id, agent, symbol_id, mode, intent, base_commit, expires_at FROM leases WHERE symbol_id = ? AND expires_at > ? ORDER BY id",
                (symbol_id, self.clock()),
            )

    def leases_for(self, agent: str) -> FrozenList[Lease]:
        with connect(self.path) as db:
            return fetch(
                db,
                LEASES,
                "SELECT id, agent, symbol_id, mode, intent, base_commit, expires_at FROM leases WHERE agent = ? AND expires_at > ? ORDER BY symbol_id",
                (agent, self.clock()),
            )

    def active(self) -> FrozenList[Lease]:
        with connect(self.path) as db:
            return fetch(
                db,
                LEASES,
                "SELECT id, agent, symbol_id, mode, intent, base_commit, expires_at FROM leases WHERE expires_at > ? ORDER BY symbol_id, agent",
                (self.clock(),),
            )

    def expire(self) -> int:
        with transaction(self.path) as db:
            return db.execute(
                "DELETE FROM leases WHERE expires_at <= ?", (self.clock(),)
            ).rowcount

    def post(self, found: Sequence[Message]) -> int:
        now = self.clock()
        with transaction(self.path) as db:
            _ = db.executemany(
                "INSERT INTO notices(agent, symbol_id, message, created_at) VALUES (?, ?, ?, ?)",
                (
                    (message.agent, message.symbol_id, message.text, now)
                    for message in found
                ),
            )
        return len(found)

    def notices(
        self, agent: str, *, mark_seen: bool = True
    ) -> FrozenList[Notice]:
        with transaction(self.path) as db:
            found = fetch(
                db,
                NOTICES,
                "SELECT id, agent, symbol_id, message FROM notices WHERE agent = ? AND seen = 0 ORDER BY id",
                (agent,),
            )
            _ = db.execute(
                "UPDATE notices SET seen = 1 WHERE agent = ? AND seen = 0 AND ?",
                (agent, mark_seen),
            )
            return found


def check(store: LeaseStore, agent: str, changes: Sequence[Change]) -> Decision:
    return decide(changes, store.claim(agent, needed(changes), AUTO_INTENT))


def check_write(
    store: LeaseStore,
    agent: str,
    path: str,
    old: bytes | None,
    new: bytes | None,
) -> Decision:
    return check(store, agent, diff_source(path, old, new))


def _notify_one(
    store: LeaseStore, graph: GraphStore, author: str, change: Change
) -> int:
    uses = graph.edges_to(change.symbol_id, CONTRACT_KINDS)
    holders = FrozenOrderedDict(
        (sid, store.who_owns(sid)) for sid in subjects(change, uses)
    )
    return store.post(messages(author, change, uses, holders))


def notify(
    store: LeaseStore, graph: GraphStore, author: str, changes: Sequence[Change]
) -> int:
    return sum(
        _notify_one(store, graph, author, change)
        for change in contract_changes(changes)
    )
