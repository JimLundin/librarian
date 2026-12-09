"""Lease store: who holds which symbol, in which mode, until when.

SQLite in WAL mode, shared by every agent working on the repository (see
repo.db_path: it lives in the git common dir, so all worktrees share it).
Claims are all-or-nothing inside one IMMEDIATE transaction, so two agents
racing for overlapping symbols cannot both win.

Compatibility (held -> requested):

                 read   body   signature   add
    read          ok     ok       NO        ok
    body          ok     NO       NO        ok
    signature     NO     NO       NO        ok
    add           ok     ok       ok        ok
"""

from __future__ import annotations

import sqlite3
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Callable, Iterable, Iterator

DEFAULT_TTL = 15 * 60  # seconds; agents renew while they work
DEFAULT_MAX_PER_AGENT = 200


class Mode(str, Enum):
    READ = "read"  # I depend on this symbol's contract
    BODY = "body"  # I will change its internals
    SIGNATURE = "signature"  # I will change its contract (or remove it)
    ADD = "add"  # I will add new symbols inside this scope


_CONFLICTS = {
    (Mode.READ, Mode.SIGNATURE),
    (Mode.BODY, Mode.BODY),
    (Mode.BODY, Mode.SIGNATURE),
    (Mode.SIGNATURE, Mode.READ),
    (Mode.SIGNATURE, Mode.BODY),
    (Mode.SIGNATURE, Mode.SIGNATURE),
}

# Which held modes satisfy a needed mode for the same agent.
_COVERS = {
    Mode.READ: {Mode.READ, Mode.BODY, Mode.SIGNATURE},
    Mode.BODY: {Mode.BODY, Mode.SIGNATURE},
    Mode.SIGNATURE: {Mode.SIGNATURE},
    Mode.ADD: {Mode.ADD, Mode.SIGNATURE},
}


def compatible(held: Mode, requested: Mode) -> bool:
    return (held, requested) not in _CONFLICTS


@dataclass(frozen=True)
class Lease:
    id: int
    agent: str
    symbol_id: str
    mode: Mode
    intent: str
    base_commit: str | None
    expires_at: float


@dataclass(frozen=True)
class Conflict:
    symbol_id: str
    requested: Mode
    holder: str
    held_mode: Mode
    intent: str

    def __str__(self) -> str:
        why = f" (intent: {self.intent!r})" if self.intent else ""
        return f"{self.symbol_id}: you need {self.requested.value}, {self.holder} holds {self.held_mode.value}{why}"


@dataclass
class ClaimResult:
    granted: list[Lease] = field(default_factory=list)
    conflicts: list[Conflict] = field(default_factory=list)
    error: str | None = None

    @property
    def ok(self) -> bool:
        return not self.conflicts and self.error is None


@dataclass(frozen=True)
class Notice:
    id: int
    agent: str
    symbol_id: str
    message: str
    created_at: float


_SCHEMA = """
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


class LeaseStore:
    def __init__(
        self,
        db_path: str | Path,
        ttl: float = DEFAULT_TTL,
        max_per_agent: int = DEFAULT_MAX_PER_AGENT,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.ttl = ttl
        self.max_per_agent = max_per_agent
        self.clock = clock
        self._path = str(db_path)
        self._local = (
            threading.local()
        )  # one connection per thread (MCP runs tools on worker threads)
        self._db.executescript(_SCHEMA)

    @property
    def _db(self) -> sqlite3.Connection:
        conn = getattr(self._local, "conn", None)
        if conn is None:
            conn = sqlite3.connect(self._path, isolation_level=None, timeout=30)
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA journal_mode=WAL")
            self._local.conn = conn
        return conn

    def close(self) -> None:
        conn = getattr(self._local, "conn", None)
        if conn is not None:
            conn.close()
            self._local.conn = None

    @contextmanager
    def _tx(self) -> Iterator[sqlite3.Connection]:
        self._db.execute("BEGIN IMMEDIATE")
        try:
            yield self._db
        except BaseException:
            self._db.execute("ROLLBACK")
            raise
        else:
            self._db.execute("COMMIT")

    # -- leases ---------------------------------------------------------------

    def _purge(self, db: sqlite3.Connection) -> None:
        db.execute("DELETE FROM leases WHERE expires_at <= ?", (self.clock(),))

    @staticmethod
    def _lease(row: sqlite3.Row) -> Lease:
        return Lease(
            row["id"],
            row["agent"],
            row["symbol_id"],
            Mode(row["mode"]),
            row["intent"],
            row["base_commit"],
            row["expires_at"],
        )

    def claim(
        self,
        agent: str,
        items: Iterable[tuple[str, Mode]],
        intent: str = "",
        base_commit: str | None = None,
    ) -> ClaimResult:
        """Grant every item or none of them."""
        wanted = list(dict.fromkeys((sid, Mode(mode)) for sid, mode in items))
        with self._tx() as db:
            self._purge(db)
            result = ClaimResult()
            to_insert: list[tuple[str, Mode]] = []
            for sid, mode in wanted:
                rows = db.execute(
                    "SELECT * FROM leases WHERE symbol_id = ?", (sid,)
                ).fetchall()
                mine = [r for r in rows if r["agent"] == agent]
                if any(Mode(r["mode"]) in _COVERS[mode] for r in mine):
                    continue  # already covered
                for r in rows:
                    if r["agent"] != agent and not compatible(
                        Mode(r["mode"]), mode
                    ):
                        result.conflicts.append(
                            Conflict(
                                sid,
                                mode,
                                r["agent"],
                                Mode(r["mode"]),
                                r["intent"],
                            )
                        )
                to_insert.append((sid, mode))
            if result.conflicts:
                return result
            held = db.execute(
                "SELECT COUNT(*) FROM leases WHERE agent = ?", (agent,)
            ).fetchone()[0]
            if held + len(to_insert) > self.max_per_agent:
                result.error = f"lease cap reached: {held} held + {len(to_insert)} requested > {self.max_per_agent}"
                return result
            now = self.clock()
            for sid, mode in to_insert:
                cur = db.execute(
                    "INSERT INTO leases(agent, symbol_id, mode, intent, base_commit, created_at, expires_at)"
                    " VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (
                        agent,
                        sid,
                        mode.value,
                        intent,
                        base_commit,
                        now,
                        now + self.ttl,
                    ),
                )
                result.granted.append(
                    Lease(
                        cur.lastrowid,
                        agent,
                        sid,
                        mode,
                        intent,
                        base_commit,
                        now + self.ttl,
                    )
                )
            return result

    def renew(self, agent: str, lease_ids: Iterable[int] | None = None) -> int:
        """Extend the agent's leases (all of them if ``lease_ids`` is None)."""
        with self._tx() as db:
            self._purge(db)
            expires = self.clock() + self.ttl
            if lease_ids is None:
                cur = db.execute(
                    "UPDATE leases SET expires_at = ? WHERE agent = ?",
                    (expires, agent),
                )
            else:
                ids = list(lease_ids)
                marks = ",".join("?" * len(ids)) or "NULL"
                cur = db.execute(
                    f"UPDATE leases SET expires_at = ? WHERE agent = ? AND id IN ({marks})",
                    (expires, agent, *ids),
                )
            return cur.rowcount

    def release(
        self,
        agent: str,
        lease_ids: Iterable[int] | None = None,
        symbol_ids: Iterable[str] | None = None,
    ) -> int:
        """Release by lease id, by symbol, or everything the agent holds."""
        with self._tx() as db:
            if lease_ids is None and symbol_ids is None:
                return db.execute(
                    "DELETE FROM leases WHERE agent = ?", (agent,)
                ).rowcount
            n = 0
            for lid in lease_ids or []:
                n += db.execute(
                    "DELETE FROM leases WHERE agent = ? AND id = ?",
                    (agent, lid),
                ).rowcount
            for sid in symbol_ids or []:
                n += db.execute(
                    "DELETE FROM leases WHERE agent = ? AND symbol_id = ?",
                    (agent, sid),
                ).rowcount
            return n

    def who_owns(self, symbol_id: str) -> list[Lease]:
        rows = self._db.execute(
            "SELECT * FROM leases WHERE symbol_id = ? AND expires_at > ?",
            (symbol_id, self.clock()),
        ).fetchall()
        return [self._lease(r) for r in rows]

    def leases_for(self, agent: str) -> list[Lease]:
        rows = self._db.execute(
            "SELECT * FROM leases WHERE agent = ? AND expires_at > ? ORDER BY symbol_id",
            (agent, self.clock()),
        ).fetchall()
        return [self._lease(r) for r in rows]

    def active(self) -> list[Lease]:
        rows = self._db.execute(
            "SELECT * FROM leases WHERE expires_at > ? ORDER BY symbol_id, agent",
            (self.clock(),),
        ).fetchall()
        return [self._lease(r) for r in rows]

    def holds(self, agent: str, symbol_id: str, needed: Mode) -> bool:
        return any(
            l.agent == agent and l.mode in _COVERS[needed]
            for l in self.who_owns(symbol_id)
        )

    def expire(self) -> int:
        with self._tx() as db:
            return db.execute(
                "DELETE FROM leases WHERE expires_at <= ?", (self.clock(),)
            ).rowcount

    # -- notices --------------------------------------------------------------

    def post_notice(self, agent: str, symbol_id: str, message: str) -> None:
        with self._tx() as db:
            db.execute(
                "INSERT INTO notices(agent, symbol_id, message, created_at) VALUES (?, ?, ?, ?)",
                (agent, symbol_id, message, self.clock()),
            )

    def notices(self, agent: str, mark_seen: bool = True) -> list[Notice]:
        with self._tx() as db:
            rows = db.execute(
                "SELECT * FROM notices WHERE agent = ? AND seen = 0 ORDER BY id",
                (agent,),
            ).fetchall()
            if mark_seen and rows:
                db.execute(
                    "UPDATE notices SET seen = 1 WHERE agent = ? AND seen = 0",
                    (agent,),
                )
        return [
            Notice(
                r["id"],
                r["agent"],
                r["symbol_id"],
                r["message"],
                r["created_at"],
            )
            for r in rows
        ]
