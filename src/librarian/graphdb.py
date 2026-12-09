"""The persistent reference graph, stored in SQLite next to the leases.

Tables (all in ``leases.db``, so one file holds the repository's coordination
state and any Orchestra component can query it with plain SQL):

    graph_files    one row per source file: content hash, mtime/size
    graph_symbols  every declaration: id, kind, extent, header/body hashes, and
                   ``exact``: 1 if its text is unchanged since indexing
    graph_indexed  each symbol's header/body hashes as of indexing
    graph_edges    typed edges from SCIP: (src, dst, kind, path)
    graph_names    for every symbol, the simple names it calls: the raw
                   material for name-based edges, resolved at query time

Exactness is per *symbol*, not per file. Edges join symbols, not lines, so if a
function's text is unchanged since indexing its outgoing SCIP edges are still
right, however much the rest of its file moved. Queries trust SCIP edges from
exact symbols and fall back to names for edited and new ones. Edits never
rebuild anything; only a new index (``librarian index``) reloads graph_edges.

A sync stats every source file, re-hashes only those whose size or mtime moved,
and re-parses only those whose hash changed.
"""

from __future__ import annotations

import os
import re
import sqlite3
import threading
from collections import deque
from contextlib import contextmanager
from pathlib import Path
from typing import Iterable, Iterator

from .edges import CONTRACT_KINDS, Edge, kind_for_target
from .graph import index_path, references
from .languages import spec_for
from .repo import db_path, tracked_files
from .scip import ScipGraph, content_hash, indexed_hashes, read_meta
from .symbols import DECL_KINDS, extract

SCHEMA = """
CREATE TABLE IF NOT EXISTS graph_files (
    path     TEXT PRIMARY KEY,
    hash     TEXT NOT NULL,
    mtime_ns INTEGER NOT NULL,
    size     INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS graph_meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL              -- 'stamp': which index graph_edges came from
);
CREATE TABLE IF NOT EXISTS graph_indexed (
    id          TEXT PRIMARY KEY,
    header_hash TEXT NOT NULL,
    body_hash   TEXT NOT NULL
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS graph_symbols (
    id          TEXT PRIMARY KEY,
    path        TEXT NOT NULL,
    name        TEXT NOT NULL,
    qualname    TEXT NOT NULL,
    kind        TEXT NOT NULL,       -- function | class | contract | toplevel | file
    parent      TEXT NOT NULL,
    start_line  INTEGER NOT NULL,
    end_line    INTEGER NOT NULL,
    header_hash TEXT NOT NULL,
    body_hash   TEXT NOT NULL,
    exact       INTEGER NOT NULL     -- 1: unchanged since indexing, SCIP edges apply
);
CREATE INDEX IF NOT EXISTS graph_symbols_path ON graph_symbols(path);
CREATE INDEX IF NOT EXISTS graph_symbols_name ON graph_symbols(name);
CREATE TABLE IF NOT EXISTS graph_edges (
    src  TEXT NOT NULL,
    dst  TEXT NOT NULL,
    kind TEXT NOT NULL,              -- call | type | member | import | implements | ref
    path TEXT NOT NULL,              -- file the reference is in
    PRIMARY KEY (src, dst, kind, path)
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS graph_edges_dst ON graph_edges(dst);
CREATE INDEX IF NOT EXISTS graph_edges_path ON graph_edges(path);
CREATE TABLE IF NOT EXISTS graph_names (
    src  TEXT NOT NULL,
    name TEXT NOT NULL,
    path TEXT NOT NULL,
    PRIMARY KEY (src, name)
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS graph_names_name ON graph_names(name);
CREATE INDEX IF NOT EXISTS graph_names_path ON graph_names(path);
"""

NO_INDEX = "none"
SCHEMA_VERSION = "2"
_GRAPH_TABLES = (
    "graph_files",
    "graph_meta",
    "graph_indexed",
    "graph_symbols",
    "graph_edges",
    "graph_names",
)

_TEST_PATH = re.compile(
    r"(^|/)(tests?|__tests__|spec|specs)/"
    r"|(^|/)(test_[^/]*\.py|[^/]*_test\.(py|go|rs)|[^/]*\.(test|spec)\.[cm]?[jt]sx?)$"
)


def is_test(symbol_id: str) -> bool:
    """Heuristic: does this symbol look like a test? (test files, test_* functions,
    functions inside a Rust/inline ``mod tests``)."""
    path, _, qual = symbol_id.partition("::")
    parts = qual.split(".")
    return bool(
        _TEST_PATH.search(path)
        or parts[-1].startswith(("test_", "Test"))
        or any(p in ("tests", "test") for p in parts[:-1])
    )


class GraphStore:
    def __init__(self, root: Path, db: str | Path | None = None) -> None:
        self.root = root
        self._path = str(db or db_path(root))
        self._local = (
            threading.local()
        )  # one connection per thread (MCP runs tools on worker threads)
        self._migrate()

    @property
    def _db(self) -> sqlite3.Connection:
        conn = getattr(self._local, "conn", None)
        if conn is None:
            conn = sqlite3.connect(self._path, isolation_level=None, timeout=60)
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA journal_mode=WAL")
            self._local.conn = conn
        return conn

    def _migrate(self) -> None:
        """The graph is a cache: on a schema change, drop and rebuild it (leases are untouched)."""
        try:
            row = self._db.execute(
                "SELECT value FROM graph_meta WHERE key = 'schema'"
            ).fetchone()
            current = row["value"] if row else None
        except sqlite3.OperationalError:
            current = None
        if current != SCHEMA_VERSION:
            with self._tx() as db:
                for table in _GRAPH_TABLES:
                    db.execute(f"DROP TABLE IF EXISTS {table}")
        self._db.executescript(SCHEMA)
        self._db.execute(
            "INSERT OR REPLACE INTO graph_meta VALUES ('schema', ?)",
            (SCHEMA_VERSION,),
        )

    def close(self) -> None:
        conn = getattr(self._local, "conn", None)
        if conn is not None:
            conn.close()
            self._local.conn = None

    def __enter__(self) -> "GraphStore":
        return self

    def __exit__(self, *exc) -> None:
        self.close()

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

    # -- updating -------------------------------------------------------------

    def _stamp(self) -> str:
        meta = index_path(self.root).with_name(
            index_path(self.root).name + ".json"
        )
        if not index_path(self.root).exists() or not meta.exists():
            return NO_INDEX
        st = meta.stat()
        return f"{st.st_mtime_ns}:{st.st_size}"

    def sync(self) -> dict[str, int | bool]:
        """Bring the graph up to date with the working tree. Cheap when nothing changed."""
        files = [
            f
            for f in tracked_files(self.root, untracked=True)
            if spec_for(f) is not None
        ]
        stamp = self._stamp()
        stats = {
            "files": len(files),
            "parsed": 0,
            "removed": 0,
            "reindexed": False,
        }

        with self._tx() as db:
            row = db.execute(
                "SELECT value FROM graph_meta WHERE key = 'stamp'"
            ).fetchone()
            if (row["value"] if row else None) != stamp:
                self._load_index(db, stamp)
                stats["reindexed"] = True

            stored = {
                r["path"]: r for r in db.execute("SELECT * FROM graph_files")
            }
            present: dict[str, os.stat_result] = {}
            for rel in files:
                try:
                    present[rel] = (
                        self.root / rel
                    ).stat()  # deleted-but-tracked files fail here
                except OSError:
                    pass
            for rel in set(stored) - set(present):
                self._forget(db, rel)
                stats["removed"] += 1
            stats["files"] = len(present)
            for rel, st in present.items():
                row = stored.get(rel)
                if row and (row["mtime_ns"], row["size"]) == (
                    st.st_mtime_ns,
                    st.st_size,
                ):
                    continue
                data = (self.root / rel).read_bytes()
                digest = content_hash(data)
                if row and row["hash"] == digest:
                    db.execute(
                        "UPDATE graph_files SET mtime_ns = ?, size = ? WHERE path = ?",
                        (st.st_mtime_ns, st.st_size, rel),
                    )
                    continue
                self._forget(db, rel)
                db.executemany(
                    "INSERT OR REPLACE INTO graph_symbols VALUES (?,?,?,?,?,?,?,?,?,?,0)",
                    [
                        (
                            s.id,
                            rel,
                            s.name,
                            s.qualname,
                            s.kind,
                            s.parent,
                            s.start_line,
                            s.end_line,
                            s.header_hash,
                            s.body_hash,
                        )
                        for s in extract(rel, data).values()
                    ],
                )
                db.executemany(
                    "INSERT OR IGNORE INTO graph_names VALUES (?,?,?)",
                    [
                        (src, name, rel)
                        for src, names in references(rel, data).items()
                        for name in names
                    ],
                )
                db.execute(
                    "INSERT INTO graph_files VALUES (?,?,?,?)",
                    (rel, digest, st.st_mtime_ns, st.st_size),
                )
                self._mark_exact(db, "path = ?", (rel,))
                stats["parsed"] += 1
        return stats

    def _load_index(self, db: sqlite3.Connection, stamp: str) -> None:
        """(Re)load SCIP edges and the index-time symbol hashes after a new index."""
        db.execute("DELETE FROM graph_edges")
        db.execute("DELETE FROM graph_indexed")
        if stamp != NO_INDEX:
            ipath = index_path(self.root)
            scip = ScipGraph.build(
                self.root, ipath, only_exact=False
            )  # filtered per query instead
            db.executemany(
                "INSERT OR IGNORE INTO graph_edges VALUES (?,?,?,?)",
                [(e.src, e.dst, e.kind, e.path) for e in scip.edges],
            )
            db.executemany(
                "INSERT OR REPLACE INTO graph_indexed VALUES (?,?,?)",
                [
                    (sid, h, b)
                    for sid, (h, b) in indexed_hashes(read_meta(ipath)).items()
                ],
            )
        db.execute(
            "INSERT OR REPLACE INTO graph_meta VALUES ('stamp', ?)", (stamp,)
        )
        self._mark_exact(db, "1", ())

    @staticmethod
    def _mark_exact(db: sqlite3.Connection, where: str, args: tuple) -> None:
        db.execute(
            f"UPDATE graph_symbols SET exact = EXISTS (SELECT 1 FROM graph_indexed i WHERE i.id = graph_symbols.id "
            f"AND i.header_hash = graph_symbols.header_hash AND i.body_hash = graph_symbols.body_hash) WHERE {where}",
            args,
        )

    @staticmethod
    def _forget(db: sqlite3.Connection, rel: str) -> None:
        # graph_edges are index-derived and filtered by exactness at query time: kept.
        for table in ("graph_files", "graph_symbols", "graph_names"):
            db.execute(f"DELETE FROM {table} WHERE path = ?", (rel,))

    # -- queries --------------------------------------------------------------

    def is_exact(self, symbol_id: str) -> bool:
        """True if SCIP describes this symbol as it is now."""
        row = self._db.execute(
            "SELECT exact FROM graph_symbols WHERE id = ?", (symbol_id,)
        ).fetchone()
        return bool(row and row["exact"])

    def file_source(self, path: str) -> str | None:
        """'scip' if every symbol in the file is exact, 'name' if any isn't, None if untracked."""
        row = self._db.execute(
            "SELECT MIN(exact) AS e FROM graph_symbols WHERE path = ?", (path,)
        ).fetchone()
        return None if row["e"] is None else ("scip" if row["e"] else "name")

    def symbol(self, symbol_id: str) -> sqlite3.Row | None:
        return self._db.execute(
            "SELECT * FROM graph_symbols WHERE id = ?", (symbol_id,)
        ).fetchone()

    def symbols(self, path: str | None = None) -> list[sqlite3.Row]:
        if path is None:
            return self._db.execute(
                "SELECT * FROM graph_symbols ORDER BY id"
            ).fetchall()
        return self._db.execute(
            "SELECT * FROM graph_symbols WHERE path = ? ORDER BY start_line",
            (path,),
        ).fetchall()

    def edges_to(
        self, symbol_id: str, kinds: Iterable[str] | None = None
    ) -> list[Edge]:
        """Who uses ``symbol_id``, and how: SCIP edges from unchanged symbols, plus
        name matches from symbols edited or added since indexing."""
        out = {
            (r["src"], r["kind"]): Edge(
                r["src"], symbol_id, r["kind"], r["path"], "scip"
            )
            for r in self._db.execute(
                "SELECT e.src, e.kind, e.path FROM graph_edges e JOIN graph_symbols s ON s.id = e.src "
                "WHERE e.dst = ? AND s.exact = 1",
                (symbol_id,),
            )
        }
        target = self.symbol(symbol_id)
        kind = kind_for_target(target["kind"] if target else None)
        name = symbol_id.split("::", 1)[-1].rsplit(".", 1)[-1]
        for r in self._db.execute(
            "SELECT n.src, n.path FROM graph_names n JOIN graph_symbols s ON s.id = n.src "
            "WHERE n.name = ? AND s.exact = 0",
            (name,),
        ):
            if r["src"] != symbol_id:
                out.setdefault(
                    (r["src"], kind),
                    Edge(r["src"], symbol_id, kind, r["path"], "name"),
                )
        return _filter(out.values(), kinds)

    def edges_from(
        self, symbol_id: str, kinds: Iterable[str] | None = None
    ) -> list[Edge]:
        """What ``symbol_id`` uses, and how."""
        if self.is_exact(symbol_id):
            rows = self._db.execute(
                "SELECT dst, kind, path FROM graph_edges WHERE src = ?",
                (symbol_id,),
            )
            return _filter(
                [
                    Edge(symbol_id, r["dst"], r["kind"], r["path"], "scip")
                    for r in rows
                ],
                kinds,
            )
        path = symbol_id.split("::", 1)[0]
        rows = self._db.execute(
            "SELECT s.id, s.kind FROM graph_names n JOIN graph_symbols s ON s.name = n.name "
            "WHERE n.src = ? AND s.kind IN (?, ?, ?)",
            (symbol_id, *DECL_KINDS),
        )
        return _filter(
            [
                Edge(
                    symbol_id, r["id"], kind_for_target(r["kind"]), path, "name"
                )
                for r in rows
                if r["id"] != symbol_id
            ],
            kinds,
        )

    def dependents(self, symbol_id: str) -> set[str]:
        return {e.src for e in self.edges_to(symbol_id)}

    def dependencies(self, symbol_id: str) -> set[str]:
        return {e.dst for e in self.edges_from(symbol_id)}

    def impact(
        self,
        symbol_ids: Iterable[str],
        depth: int | None = None,
        kinds: Iterable[str] | None = CONTRACT_KINDS,
    ) -> dict[str, int]:
        """Everything that transitively depends on ``symbol_ids``, with its distance.

        Follows edges backwards (dst -> src) breadth-first, up to ``depth`` hops
        (None: no limit), only along ``kinds`` (default: every kind but import).
        The starting symbols are not included.
        """
        seeds = list(dict.fromkeys(symbol_ids))
        seen = set(seeds)
        out: dict[str, int] = {}
        queue = deque((s, 0) for s in seeds)
        while queue:
            sid, dist = queue.popleft()
            if depth is not None and dist >= depth:
                continue
            for e in self.edges_to(sid, kinds):
                if e.src not in seen:
                    seen.add(e.src)
                    out[e.src] = dist + 1
                    queue.append((e.src, dist + 1))
        return out

    def affected_tests(
        self, symbol_ids: Iterable[str], depth: int | None = None
    ) -> list[str]:
        """Test functions that can reach ``symbol_ids``: the ones to run after changing them."""
        seeds = list(symbol_ids)
        reach = set(seeds) | set(self.impact(seeds, depth))
        tests = []
        for sid in sorted(reach):
            row = self.symbol(sid)
            if row is not None and row["kind"] == "function" and is_test(sid):
                tests.append(sid)
        return tests

    def stats(self) -> dict[str, int]:
        row = self._db.execute(
            "SELECT "
            "(SELECT COUNT(*) FROM graph_files) AS files, "
            "(SELECT COUNT(*) FROM graph_symbols) AS symbols, "
            "(SELECT COUNT(*) FROM graph_symbols WHERE exact = 1) AS exact_symbols, "
            "(SELECT COUNT(*) FROM graph_edges) AS scip_edges"
        ).fetchone()
        return dict(row)


def _filter(edges: Iterable[Edge], kinds: Iterable[str] | None) -> list[Edge]:
    wanted = None if kinds is None else set(kinds)
    return sorted(
        (e for e in edges if wanted is None or e.kind in wanted),
        key=lambda e: (e.src, e.dst, e.kind),
    )
