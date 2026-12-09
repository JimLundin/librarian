import json
import sqlite3
from dataclasses import dataclass
lazy from collections.abc import Iterable, Sequence
lazy from pathlib import Path

from ordered.types import FrozenList, FrozenOrderedDict
from pydantic import TypeAdapter

from librarian.core.edges import CONTRACT_KINDS, Edge, of_kinds
from librarian.core.graph import (
    NO_INDEX,
    GraphStats,
    NamedTarget,
    NameUse,
    affected_tests,
    edges_from_names,
    edges_to,
    start_walk,
    step,
)
from librarian.core.languages import spec_for
from librarian.core.scip import (
    IndexMeta,
    content_hash,
    decode_index,
    indexed_hashes,
    scip_edges,
)
from librarian.core.symbols import DECLARATIONS, SymbolKind, simple_name
from librarian.core.sync import (
    ReadFile,
    StoredFile,
    SyncReport,
    changed,
    parsed,
    removed,
    to_read,
    touched,
)
from librarian.core.wire import Listed
from librarian.shell.database import connect, fetch, first, one, transaction
from librarian.shell.files import stat_optional
from librarian.shell.git import db_path, tracked_files
from librarian.shell.index import index_path, meta_path, read_meta
lazy from librarian.core.edges import EdgeKind
lazy from librarian.core.sync import FileStat

SCHEMA_VERSION = "3"
SCHEMA = """
CREATE TABLE IF NOT EXISTS graph_files (
    path     TEXT PRIMARY KEY,
    hash     TEXT NOT NULL,
    mtime_ns INTEGER NOT NULL,
    size     INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS graph_meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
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
    kind        TEXT NOT NULL,
    header_hash TEXT NOT NULL,
    body_hash   TEXT NOT NULL,
    exact       INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS graph_symbols_path ON graph_symbols(path);
CREATE INDEX IF NOT EXISTS graph_symbols_name ON graph_symbols(name);
CREATE TABLE IF NOT EXISTS graph_edges (
    src  TEXT NOT NULL,
    dst  TEXT NOT NULL,
    kind TEXT NOT NULL,
    path TEXT NOT NULL,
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
DROP = """
DROP TABLE IF EXISTS graph_files;
DROP TABLE IF EXISTS graph_meta;
DROP TABLE IF EXISTS graph_indexed;
DROP TABLE IF EXISTS graph_symbols;
DROP TABLE IF EXISTS graph_edges;
DROP TABLE IF EXISTS graph_names;
"""
MARK_EXACT = """
UPDATE graph_symbols SET exact = EXISTS (
    SELECT 1 FROM graph_indexed i
    WHERE i.id = graph_symbols.id
    AND i.header_hash = graph_symbols.header_hash
    AND i.body_hash = graph_symbols.body_hash
)
"""
MARK_EXACT_IN = """
UPDATE graph_symbols SET exact = EXISTS (
    SELECT 1 FROM graph_indexed i
    WHERE i.id = graph_symbols.id
    AND i.header_hash = graph_symbols.header_hash
    AND i.body_hash = graph_symbols.body_hash
)
WHERE path IN (SELECT value FROM json_each(?))
"""


@dataclass(frozen=True, slots=True)
class MetaValue:
    value: str


@dataclass(frozen=True, slots=True)
class Exactness:
    exact: bool


type EdgeRows = Listed[Edge]
EDGES = TypeAdapter[EdgeRows](EdgeRows)
type NameUseRows = Listed[NameUse]
NAME_USES = TypeAdapter[NameUseRows](NameUseRows)
type NamedTargetRows = Listed[NamedTarget]
TARGETS = TypeAdapter[NamedTargetRows](NamedTargetRows)
type StoredFileRows = Listed[StoredFile]
STORED = TypeAdapter[StoredFileRows](StoredFileRows)
type MetaValueRows = Listed[MetaValue]
META_VALUES = TypeAdapter[MetaValueRows](MetaValueRows)
type ExactnessRows = Listed[Exactness]
EXACTNESS = TypeAdapter[ExactnessRows](ExactnessRows)
type GraphStatsRows = Listed[GraphStats]
STATS = TypeAdapter[GraphStatsRows](GraphStatsRows)


def _paths(paths: Iterable[str]) -> str:
    return json.dumps(list(paths))


def _meta(db: sqlite3.Connection, key: str) -> str | None:
    found = first(
        db, META_VALUES, "SELECT value FROM graph_meta WHERE key = ?", (key,)
    )
    return found.value if found else None


def schema_version(db: sqlite3.Connection) -> str | None:
    try:
        return _meta(db, "schema")
    except sqlite3.OperationalError:
        return None


def _migrate(path: Path) -> None:
    with connect(path) as db:
        _ = db.executescript(
            DROP if schema_version(db) != SCHEMA_VERSION else ""
        )
        _ = db.executescript(SCHEMA)
        _ = db.execute(
            "INSERT OR REPLACE INTO graph_meta VALUES ('schema', ?)",
            (SCHEMA_VERSION,),
        )


def _forget(db: sqlite3.Connection, paths: Sequence[str]) -> None:
    listed = (_paths(paths),)
    _ = db.execute(
        "DELETE FROM graph_files WHERE path IN (SELECT value FROM json_each(?))",
        listed,
    )
    _ = db.execute(
        "DELETE FROM graph_symbols WHERE path IN (SELECT value FROM json_each(?))",
        listed,
    )
    _ = db.execute(
        "DELETE FROM graph_names WHERE path IN (SELECT value FROM json_each(?))",
        listed,
    )


def _update_stats(db: sqlite3.Connection, files: Sequence[ReadFile]) -> None:
    _ = db.executemany(
        "UPDATE graph_files SET mtime_ns = ?, size = ? WHERE path = ?",
        ((file.stat.mtime_ns, file.stat.size, file.path) for file in files),
    )


def _insert(db: sqlite3.Connection, files: Sequence[ReadFile]) -> None:
    found = FrozenList((file, parsed(file.path, file.data)) for file in files)
    _ = db.executemany(
        "INSERT OR REPLACE INTO graph_symbols VALUES (?, ?, ?, ?, ?, ?, 0)",
        (
            (
                symbol.id,
                file.path,
                symbol.name,
                symbol.kind.value,
                symbol.header_hash,
                symbol.body_hash,
            )
            for file, contents in found
            for symbol in contents.symbols
        ),
    )
    _ = db.executemany(
        "INSERT OR IGNORE INTO graph_names VALUES (?, ?, ?)",
        (
            (row.src, row.name, row.path)
            for _, contents in found
            for row in contents.names
        ),
    )
    _ = db.executemany(
        "INSERT INTO graph_files VALUES (?, ?, ?, ?)",
        (
            (file.path, file.hash, file.stat.mtime_ns, file.stat.size)
            for file in files
        ),
    )
    _ = db.execute(MARK_EXACT_IN, (_paths(file.path for file in files),))


def _index_contents(
    index: Path, stamp: str
) -> tuple[FrozenList[Edge], IndexMeta]:
    if stamp == NO_INDEX:
        return FrozenList(), IndexMeta(None, FrozenList())
    meta = read_meta(index)
    return scip_edges(decode_index(index.read_bytes()), meta), meta


def _read(root: Path, path: str, stat: FileStat) -> ReadFile:
    data = (root / path).read_bytes()
    return ReadFile(path, content_hash(data), stat, data)


@dataclass(frozen=True, slots=True)
class GraphStore:
    root: Path
    path: Path

    @classmethod
    def open(cls, root: Path) -> GraphStore:
        store = cls(root, db_path(root))
        _migrate(store.path)
        return store

    def _stamp(self) -> str:
        index = index_path(self.root)
        meta = meta_path(index)
        if not index.exists() or not meta.exists():
            return NO_INDEX
        found = meta.stat()
        return f"{found.st_mtime_ns}:{found.st_size}"

    def _load_index(self, db: sqlite3.Connection, stamp: str) -> None:
        _ = db.execute("DELETE FROM graph_edges")
        _ = db.execute("DELETE FROM graph_indexed")
        edges, meta = _index_contents(index_path(self.root), stamp)
        _ = db.executemany(
            "INSERT OR IGNORE INTO graph_edges VALUES (?, ?, ?, ?)",
            (
                (edge.src, edge.dst, edge.kind.value, edge.path)
                for edge in edges
            ),
        )
        _ = db.executemany(
            "INSERT OR REPLACE INTO graph_indexed VALUES (?, ?, ?)",
            (
                (sid, hashes.header, hashes.body)
                for sid, hashes in indexed_hashes(meta).items()
            ),
        )
        _ = db.execute(
            "INSERT OR REPLACE INTO graph_meta VALUES ('stamp', ?)", (stamp,)
        )
        _ = db.execute(MARK_EXACT)

    def _refresh_index(self, db: sqlite3.Connection) -> bool:
        stamp = self._stamp()
        if _meta(db, "stamp") == stamp:
            return False
        self._load_index(db, stamp)
        return True

    def sync(self) -> SyncReport:
        files = FrozenList(
            path
            for path in tracked_files(self.root, untracked=True)
            if spec_for(path) is not None
        )
        with transaction(self.path) as db:
            reindexed = self._refresh_index(db)
            stored = FrozenOrderedDict(
                (file.path, file)
                for file in fetch(
                    db,
                    STORED,
                    "SELECT path, hash, mtime_ns, size FROM graph_files",
                )
            )
            present = FrozenOrderedDict(
                (path, found)
                for path in files
                if (found := stat_optional(self.root / path)) is not None
            )
            gone = removed(stored, present)
            read = FrozenList(
                _read(self.root, path, stat)
                for path, stat in to_read(stored, present).items()
            )
            fresh = changed(stored, read)
            _forget(db, (*gone, *(file.path for file in fresh)))
            _update_stats(db, touched(stored, read))
            _insert(db, fresh)
            return SyncReport(len(present), len(fresh), len(gone), reindexed)

    def is_exact(self, symbol_id: str) -> bool:
        with connect(self.path) as db:
            found = one(
                db,
                EXACTNESS,
                "SELECT COALESCE(MAX(exact), 0) AS exact FROM graph_symbols WHERE id = ?",
                (symbol_id,),
            )
        return found.exact

    def kinds(
        self, symbol_ids: Sequence[str]
    ) -> FrozenOrderedDict[str, SymbolKind]:
        with connect(self.path) as db:
            found = fetch(
                db,
                TARGETS,
                "SELECT id, kind FROM graph_symbols WHERE id IN (SELECT value FROM json_each(?))",
                (_paths(symbol_ids),),
            )
        return FrozenOrderedDict((target.id, target.kind) for target in found)

    def kind_of(self, symbol_id: str) -> SymbolKind | None:
        return self.kinds((symbol_id,)).get(symbol_id)

    def edges_to(
        self, symbol_id: str, kinds: Sequence[EdgeKind] | None = None
    ) -> FrozenList[Edge]:
        with connect(self.path) as db:
            scip = fetch(
                db,
                EDGES,
                "SELECT e.src, e.dst, e.kind, e.path FROM graph_edges e JOIN graph_symbols s ON s.id = e.src WHERE e.dst = ? AND s.exact = 1",
                (symbol_id,),
            )
            names = fetch(
                db,
                NAME_USES,
                "SELECT n.src, n.path FROM graph_names n JOIN graph_symbols s ON s.id = n.src WHERE n.name = ? AND s.exact = 0",
                (simple_name(symbol_id),),
            )
        return edges_to(symbol_id, scip, names, self.kind_of(symbol_id), kinds)

    def _scip_from(self, symbol_id: str) -> FrozenList[Edge]:
        with connect(self.path) as db:
            return fetch(
                db,
                EDGES,
                "SELECT src, dst, kind, path FROM graph_edges WHERE src = ?",
                (symbol_id,),
            )

    def _named_targets(self, symbol_id: str) -> FrozenList[NamedTarget]:
        with connect(self.path) as db:
            return fetch(
                db,
                TARGETS,
                "SELECT s.id, s.kind FROM graph_names n JOIN graph_symbols s ON s.name = n.name WHERE n.src = ? AND s.kind IN (SELECT value FROM json_each(?))",
                (symbol_id, _paths(kind.value for kind in DECLARATIONS)),
            )

    def edges_from(
        self, symbol_id: str, kinds: Sequence[EdgeKind] | None = None
    ) -> FrozenList[Edge]:
        if self.is_exact(symbol_id):
            return of_kinds(self._scip_from(symbol_id), kinds)
        return edges_from_names(
            symbol_id, self._named_targets(symbol_id), kinds
        )

    def impact(
        self,
        symbol_ids: Sequence[str],
        depth: int | None = None,
        kinds: Sequence[EdgeKind] | None = CONTRACT_KINDS,
    ) -> FrozenOrderedDict[str, int]:
        walk = start_walk(symbol_ids, depth)
        while walk.frontier:
            walk = step(
                walk,
                FrozenOrderedDict(
                    (sid, self.edges_to(sid, kinds)) for sid in walk.frontier
                ),
                depth,
            )
        return walk.reached

    def affected_tests(
        self, symbol_ids: Sequence[str], depth: int | None = None
    ) -> FrozenList[str]:
        reach = (*symbol_ids, *self.impact(symbol_ids, depth))
        return affected_tests(self.kinds(reach))

    def stats(self) -> GraphStats:
        with connect(self.path) as db:
            return one(
                db,
                STATS,
                "SELECT (SELECT COUNT(*) FROM graph_files) AS files, (SELECT COUNT(*) FROM graph_symbols) AS symbols, (SELECT COUNT(*) FROM graph_symbols WHERE exact = 1) AS exact_symbols, (SELECT COUNT(*) FROM graph_edges) AS scip_edges",
            )


def load_graph(root: Path) -> GraphStore:
    store = GraphStore.open(root)
    _ = store.sync()
    return store
