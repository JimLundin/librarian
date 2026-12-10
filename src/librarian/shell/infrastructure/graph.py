import json
import sqlite3
from dataclasses import dataclass
from itertools import chain
from typing import Final, final
lazy from collections.abc import Iterable, Mapping, Sequence
lazy from pathlib import Path

from ordered.types import FrozenList, FrozenOrderedDict
from pydantic import TypeAdapter

from librarian.core.digests import Digest
from librarian.core.edges import (
    CONTRACT_KINDS,
    Edge,
    EdgeKind,
    Evidence,
    of_kinds,
)
from librarian.core.fixtures import Fixture, FixtureRequest, fixture_edges
from librarian.core.graph import (
    NamedTarget,
    NameLink,
    NameUse,
    SymbolImport,
    edges_from_names,
    edges_to,
    file_imports,
    name_edges,
    start_walk,
    step,
)
from librarian.core.imports import ImportedPath, importable
from librarian.core.scip import (
    IndexContents,
    SymbolHashes,
    exact_symbols,
    indexed_hashes,
    symbol_hashes,
)
from librarian.core.selection import FileImport
from librarian.core.symbols import (
    DECLARATIONS,
    Position,
    Span,
    Symbol,
    SymbolId,
    SymbolKind,
    WireId,
)
from librarian.core.sync import (
    StoredFile,
    SyncReport,
    changed,
    parsed,
    removed,
    to_read,
    touched,
)
from librarian.core.tree import (
    InvalidPath,
    RepoPath,
    file_tree,
    parse_path,
    parse_paths,
)
from librarian.core.wire import Listed
from librarian.shell.infrastructure.shared.database import (
    connect,
    fetch,
    first,
    one,
    transaction,
)
lazy from librarian.core.sync import FileStat, ReadFile

SCHEMA_VERSION: Final = "6"
SCHEMA: Final = """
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
    parent      TEXT,
    start_line  INTEGER NOT NULL,
    start_column INTEGER NOT NULL,
    end_line    INTEGER NOT NULL,
    end_column  INTEGER NOT NULL,
    name_line   INTEGER,
    name_column INTEGER,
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
CREATE TABLE IF NOT EXISTS graph_imports (
    path   TEXT NOT NULL,
    target TEXT NOT NULL,
    rooted INTEGER NOT NULL,
    PRIMARY KEY (path, target, rooted)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS graph_fixtures (
    id   TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    path TEXT NOT NULL
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS graph_fixtures_path ON graph_fixtures(path);
CREATE TABLE IF NOT EXISTS graph_requests (
    requester TEXT NOT NULL,
    name TEXT NOT NULL,
    path TEXT NOT NULL,
    PRIMARY KEY (requester, name)
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS graph_requests_path ON graph_requests(path);
CREATE TABLE IF NOT EXISTS graph_fixture_edges (
    src  TEXT NOT NULL,
    dst  TEXT NOT NULL,
    path TEXT NOT NULL,
    PRIMARY KEY (src, dst)
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS graph_fixture_edges_dst ON graph_fixture_edges(dst);
"""
DROP: Final = """
DROP TABLE IF EXISTS graph_files;
DROP TABLE IF EXISTS graph_meta;
DROP TABLE IF EXISTS graph_indexed;
DROP TABLE IF EXISTS graph_symbols;
DROP TABLE IF EXISTS graph_edges;
DROP TABLE IF EXISTS graph_names;
DROP TABLE IF EXISTS graph_imports;
DROP TABLE IF EXISTS graph_fixtures;
DROP TABLE IF EXISTS graph_requests;
DROP TABLE IF EXISTS graph_fixture_edges;
"""


@final
@dataclass(frozen=True, slots=True)
class MetaValue:
    value: str


@final
@dataclass(frozen=True, slots=True)
class Exactness:
    exact: bool


@final
@dataclass(frozen=True, slots=True)
class SymbolRow:
    id: WireId
    kind: SymbolKind
    parent: WireId | None
    start_line: int
    start_column: int
    end_line: int
    end_column: int
    name_line: int | None
    name_column: int | None
    signature: Digest
    body: Digest

    @property
    def name_at(self) -> Position | None:
        match (self.name_line, self.name_column):
            case (int() as line, int() as column):
                return Position(line, column)
            case _:
                return None

    @property
    def symbol(self) -> Symbol:
        return Symbol(
            id=self.id,
            kind=self.kind,
            parent=self.parent,
            span=Span(
                Position(self.start_line, self.start_column),
                Position(self.end_line, self.end_column),
            ),
            name_at=self.name_at,
            signature=self.signature,
            body=self.body,
        )


type SymbolRows = Listed[SymbolRow]
SYMBOL_ROWS: Final = TypeAdapter[SymbolRows](SymbolRows)
type NameLinkRows = Listed[NameLink]
NAME_LINKS: Final = TypeAdapter[NameLinkRows](NameLinkRows)
type EdgeRows = Listed[Edge]
EDGES: Final = TypeAdapter[EdgeRows](EdgeRows)
type SymbolImportRows = Listed[SymbolImport]
SYMBOL_IMPORTS: Final = TypeAdapter[SymbolImportRows](SymbolImportRows)
type ImportedPathRows = Listed[ImportedPath]
IMPORTED_PATHS: Final = TypeAdapter[ImportedPathRows](ImportedPathRows)
type FixtureRows = Listed[Fixture]
FIXTURES: Final = TypeAdapter[FixtureRows](FixtureRows)
type FixtureRequestRows = Listed[FixtureRequest]
FIXTURE_REQUESTS: Final = TypeAdapter[FixtureRequestRows](FixtureRequestRows)
type NameUseRows = Listed[NameUse]
NAME_USES: Final = TypeAdapter[NameUseRows](NameUseRows)
type NamedTargetRows = Listed[NamedTarget]
TARGETS: Final = TypeAdapter[NamedTargetRows](NamedTargetRows)
type StoredFileRows = Listed[StoredFile]
STORED: Final = TypeAdapter[StoredFileRows](StoredFileRows)
type SymbolHashesRows = Listed[SymbolHashes]
HASHES: Final = TypeAdapter[SymbolHashesRows](SymbolHashesRows)
type MetaValueRows = Listed[MetaValue]
META_VALUES: Final = TypeAdapter[MetaValueRows](MetaValueRows)
type ExactnessRows = Listed[Exactness]
EXACTNESS: Final = TypeAdapter[ExactnessRows](ExactnessRows)


def _paths(paths: Iterable[str]) -> str:
    return json.dumps(list(paths))


def _ids(symbol_ids: Iterable[SymbolId]) -> str:
    return _paths(str(symbol_id) for symbol_id in symbol_ids)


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
    _ = db.execute(
        "DELETE FROM graph_imports WHERE path IN (SELECT value FROM json_each(?))",
        listed,
    )
    _ = db.execute(
        "DELETE FROM graph_fixtures WHERE path IN (SELECT value FROM json_each(?))",
        listed,
    )
    _ = db.execute(
        "DELETE FROM graph_requests WHERE path IN (SELECT value FROM json_each(?))",
        listed,
    )


def _mark_exact(
    db: sqlite3.Connection, symbols: Sequence[SymbolHashes]
) -> None:
    ids = _ids(symbol.id for symbol in symbols)
    indexed = fetch(
        db,
        HASHES,
        "SELECT id, header_hash AS signature, body_hash AS body FROM graph_indexed WHERE id IN (SELECT value FROM json_each(?))",
        (ids,),
    )
    _ = db.execute(
        "UPDATE graph_symbols SET exact = id IN (SELECT value FROM json_each(?)) WHERE id IN (SELECT value FROM json_each(?))",
        (_ids(exact_symbols(symbols, indexed)), ids),
    )


def _update_stats(db: sqlite3.Connection, files: Sequence[ReadFile]) -> None:
    _ = db.executemany(
        "UPDATE graph_files SET mtime_ns = ?, size = ? WHERE path = ?",
        ((file.stat.mtime_ns, file.stat.size, file.path) for file in files),
    )


def _insert(db: sqlite3.Connection, files: Sequence[ReadFile]) -> None:
    found = FrozenList(
        (path, parsed(path, file.data))
        for file in files
        if isinstance(path := parse_path(file.path), RepoPath)
    )
    _ = db.executemany(
        "INSERT OR REPLACE INTO graph_symbols VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0)",
        (
            (
                str(symbol.id),
                str(path),
                symbol.name,
                symbol.kind.value,
                symbol.signature,
                symbol.body,
                str(symbol.parent) if symbol.parent is not None else None,
                symbol.span.start.line,
                symbol.span.start.column,
                symbol.span.end.line,
                symbol.span.end.column,
                symbol.name_at.line if symbol.name_at is not None else None,
                symbol.name_at.column if symbol.name_at is not None else None,
            )
            for path, contents in found
            for symbol in contents.symbols
        ),
    )
    _ = db.executemany(
        "INSERT OR IGNORE INTO graph_names VALUES (?, ?, ?)",
        (
            (str(row.src), row.name, str(row.path))
            for _, contents in found
            for row in contents.names
        ),
    )
    _ = db.executemany(
        "INSERT OR IGNORE INTO graph_imports VALUES (?, ?, ?)",
        (
            (row.path, row.target, row.rooted)
            for _, contents in found
            for row in contents.imports
        ),
    )
    _ = db.executemany(
        "INSERT OR REPLACE INTO graph_fixtures VALUES (?, ?, ?)",
        (
            (str(fixture.id), fixture.name, str(path))
            for path, contents in found
            for fixture in contents.fixtures
        ),
    )
    _ = db.executemany(
        "INSERT OR IGNORE INTO graph_requests VALUES (?, ?, ?)",
        (
            (str(request.requester), request.name, str(path))
            for path, contents in found
            for request in contents.requests
        ),
    )
    _ = db.executemany(
        "INSERT INTO graph_files VALUES (?, ?, ?, ?)",
        (
            (file.path, file.hash, file.stat.mtime_ns, file.stat.size)
            for file in files
        ),
    )
    _mark_exact(
        db,
        symbol_hashes(
            FrozenList(
                symbol for _, contents in found for symbol in contents.symbols
            )
        ),
    )


def _stored(db: sqlite3.Connection) -> FrozenOrderedDict[str, StoredFile]:
    return FrozenOrderedDict(
        (file.path, file)
        for file in fetch(
            db, STORED, "SELECT path, hash, mtime_ns, size FROM graph_files"
        )
    )


def _fixture_edges(db: sqlite3.Connection) -> FrozenList[Edge]:
    match parse_paths(FrozenList(_stored(db))):
        case InvalidPath():
            return FrozenList()
        case paths:
            return fixture_edges(
                fetch(
                    db,
                    FIXTURE_REQUESTS,
                    "SELECT requester, name FROM graph_requests",
                ),
                fetch(db, FIXTURES, "SELECT id, name FROM graph_fixtures"),
                file_tree(paths),
            )


def _link_fixtures(db: sqlite3.Connection) -> None:
    _ = db.execute("DELETE FROM graph_fixture_edges")
    _ = db.executemany(
        "INSERT OR IGNORE INTO graph_fixture_edges VALUES (?, ?, ?)",
        (
            (str(edge.src), str(edge.dst), str(edge.path))
            for edge in _fixture_edges(db)
        ),
    )


FIXTURE_USES_FROM: Final = "SELECT src, dst, ? AS kind, path, ? AS evidence FROM graph_fixture_edges WHERE src = ?"
FIXTURE_USES: Final = (
    "SELECT src, dst, ? AS kind, path, ? AS evidence FROM graph_fixture_edges"
)
FIXTURE_USES_TO: Final = "SELECT src, dst, ? AS kind, path, ? AS evidence FROM graph_fixture_edges WHERE dst = ?"


@final
@dataclass(frozen=True, slots=True)
class GraphStore:
    path: Path

    @classmethod
    def open(cls, path: Path) -> GraphStore:
        _migrate(path)
        return cls(path)

    def index_stamp(self) -> str | None:
        with connect(self.path) as db:
            return _meta(db, "stamp")

    def load_index(self, stamp: str, contents: IndexContents) -> None:
        with transaction(self.path) as db:
            _ = db.execute("DELETE FROM graph_edges")
            _ = db.execute("DELETE FROM graph_indexed")
            _ = db.executemany(
                "INSERT OR IGNORE INTO graph_edges VALUES (?, ?, ?, ?)",
                (
                    (
                        str(edge.src),
                        str(edge.dst),
                        edge.kind.value,
                        str(edge.path),
                    )
                    for edge in contents.edges
                ),
            )
            _ = db.executemany(
                "INSERT OR REPLACE INTO graph_indexed VALUES (?, ?, ?)",
                (
                    (str(hashes.id), hashes.signature, hashes.body)
                    for hashes in indexed_hashes(contents.meta)
                ),
            )
            _ = db.execute(
                "INSERT OR REPLACE INTO graph_meta VALUES ('stamp', ?)",
                (stamp,),
            )
            _mark_exact(
                db,
                fetch(
                    db,
                    HASHES,
                    "SELECT id, header_hash AS signature, body_hash AS body FROM graph_symbols",
                ),
            )

    def stale(
        self, present: Mapping[str, FileStat]
    ) -> FrozenOrderedDict[str, FileStat]:
        with connect(self.path) as db:
            return to_read(_stored(db), present)

    def store(
        self, present: Mapping[str, FileStat], read: Sequence[ReadFile]
    ) -> SyncReport:
        with transaction(self.path) as db:
            stored = _stored(db)
            gone = removed(stored, present)
            fresh = changed(stored, read)
            _forget(db, (*gone, *(file.path for file in fresh)))
            _update_stats(db, touched(stored, read))
            _insert(db, fresh)
            if fresh or gone:
                _link_fixtures(db)
            return SyncReport(len(present), len(fresh), len(gone))

    def is_exact(self, symbol_id: SymbolId) -> bool:
        with connect(self.path) as db:
            found = one(
                db,
                EXACTNESS,
                "SELECT COALESCE(MAX(exact), 0) AS exact FROM graph_symbols WHERE id = ?",
                (str(symbol_id),),
            )
        return found.exact

    def kinds(
        self, symbol_ids: Sequence[SymbolId]
    ) -> FrozenOrderedDict[SymbolId, SymbolKind]:
        with connect(self.path) as db:
            found = fetch(
                db,
                TARGETS,
                "SELECT id, kind FROM graph_symbols WHERE id IN (SELECT value FROM json_each(?))",
                (_ids(symbol_ids),),
            )
        return FrozenOrderedDict((target.id, target.kind) for target in found)

    def symbols(self) -> FrozenList[NamedTarget]:
        with connect(self.path) as db:
            return fetch(
                db,
                TARGETS,
                "SELECT id, kind FROM graph_symbols WHERE kind != ? ORDER BY path, id",
                (SymbolKind.FILE.value,),
            )

    def kind_of(self, symbol_id: SymbolId) -> SymbolKind | None:
        return self.kinds((symbol_id,)).get(symbol_id)

    def edges_to(
        self, symbol_id: SymbolId, kinds: Sequence[EdgeKind] | None = None
    ) -> FrozenList[Edge]:
        with connect(self.path) as db:
            scip = fetch(
                db,
                EDGES,
                "SELECT e.src, e.dst, e.kind, e.path FROM graph_edges e JOIN graph_symbols s ON s.id = e.src WHERE e.dst = ? AND s.exact = 1",
                (str(symbol_id),),
            )
            names = fetch(
                db,
                NAME_USES,
                "SELECT n.src, n.path FROM graph_names n JOIN graph_symbols s ON s.id = n.src WHERE n.name = ? AND s.exact = 0",
                (symbol_id.name,),
            )
        return edges_to(
            symbol_id,
            (*scip, *self._fixture_uses(FIXTURE_USES_TO, symbol_id)),
            names,
            self.kind_of(symbol_id),
            kinds,
        )

    def _fixture_uses(self, sql: str, symbol_id: SymbolId) -> FrozenList[Edge]:
        with connect(self.path) as db:
            return fetch(
                db,
                EDGES,
                sql,
                (EdgeKind.CALL.value, Evidence.FIXTURE.value, str(symbol_id)),
            )

    def _scip_from(self, symbol_id: SymbolId) -> FrozenList[Edge]:
        with connect(self.path) as db:
            return fetch(
                db,
                EDGES,
                "SELECT src, dst, kind, path FROM graph_edges WHERE src = ?",
                (str(symbol_id),),
            )

    def _named_targets(self, symbol_id: SymbolId) -> FrozenList[NamedTarget]:
        with connect(self.path) as db:
            return fetch(
                db,
                TARGETS,
                "SELECT s.id, s.kind FROM graph_names n JOIN graph_symbols s ON s.name = n.name WHERE n.src = ? AND s.kind IN (SELECT value FROM json_each(?))",
                (str(symbol_id), _paths(kind.value for kind in DECLARATIONS)),
            )

    def edges_from(
        self, symbol_id: SymbolId, kinds: Sequence[EdgeKind] | None = None
    ) -> FrozenList[Edge]:
        found = (
            self._scip_from(symbol_id)
            if self.is_exact(symbol_id)
            else edges_from_names(
                symbol_id, self._named_targets(symbol_id), None
            )
        )
        return of_kinds(
            (*found, *self._fixture_uses(FIXTURE_USES_FROM, symbol_id)), kinds
        )

    def stored_symbols(self) -> FrozenList[Symbol]:
        with connect(self.path) as db:
            rows = fetch(
                db,
                SYMBOL_ROWS,
                "SELECT id, kind, parent, start_line, start_column, end_line, end_column, name_line, name_column, header_hash AS signature, body_hash AS body FROM graph_symbols ORDER BY path, start_line, start_column, id",
            )
        return FrozenList(row.symbol for row in rows)

    def symbol_edges(self) -> FrozenList[Edge]:
        with connect(self.path) as db:
            scip = fetch(
                db,
                EDGES,
                "SELECT e.src, e.dst, e.kind, e.path FROM graph_edges e JOIN graph_symbols s ON s.id = e.src WHERE s.exact = 1",
            )
            named = fetch(
                db,
                NAME_LINKS,
                "SELECT n.src, s.id, s.kind FROM graph_names n JOIN graph_symbols f ON f.id = n.src JOIN graph_symbols s ON s.name = n.name WHERE f.exact = 0 AND s.kind IN (SELECT value FROM json_each(?))",
                (_paths(kind.value for kind in DECLARATIONS),),
            )
            fixtures = fetch(
                db,
                EDGES,
                FIXTURE_USES,
                (EdgeKind.CALL.value, Evidence.FIXTURE.value),
            )
        return FrozenList(chain(scip, name_edges(named), fixtures))

    def file_imports(self) -> FrozenList[FileImport]:
        with connect(self.path) as db:
            scip = fetch(
                db,
                SYMBOL_IMPORTS,
                "SELECT path, dst AS target FROM graph_edges WHERE kind = ?",
                (EdgeKind.IMPORT.value,),
            )
            names = fetch(
                db,
                SYMBOL_IMPORTS,
                "SELECT DISTINCT n.path, s.id AS target FROM graph_names n JOIN graph_symbols f ON f.id = n.src JOIN graph_symbols s ON s.name = n.name WHERE f.exact = 0 AND s.kind IN (SELECT value FROM json_each(?))",
                (_paths(kind.value for kind in DECLARATIONS),),
            )
            imported = fetch(
                db,
                IMPORTED_PATHS,
                "SELECT path, target, rooted FROM graph_imports",
            )
            files = FrozenList(_stored(db))
        return file_imports(scip, names, importable(imported, files))

    def impact(
        self,
        symbol_ids: Sequence[SymbolId],
        depth: int | None = None,
        kinds: Sequence[EdgeKind] | None = CONTRACT_KINDS,
    ) -> FrozenOrderedDict[SymbolId, int]:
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
