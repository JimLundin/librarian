import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Final
lazy from collections.abc import Generator, Sequence

from ordered.types import FrozenList
lazy from pydantic import TypeAdapter

type Parameters = Sequence[str | int | float | None]
TIMEOUT: Final = 60


def locate(shared: Path, override: str | None) -> Path:
    path = Path(override) if override else shared / "librarian" / "leases.db"
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


@contextmanager
def connect(path: Path) -> Generator[sqlite3.Connection]:
    db = sqlite3.connect(path, isolation_level=None, timeout=TIMEOUT)
    _ = db.execute("PRAGMA journal_mode=WAL").fetchall()
    try:
        yield db
    finally:
        db.close()


@contextmanager
def transaction(path: Path) -> Generator[sqlite3.Connection]:
    with connect(path) as db:
        _ = db.execute("BEGIN IMMEDIATE")
        try:
            yield db
        except BaseException:
            _ = db.execute("ROLLBACK")
            raise
        _ = db.execute("COMMIT")


def fetch[T](
    db: sqlite3.Connection,
    adapter: TypeAdapter[FrozenList[T]],
    sql: str,
    parameters: Parameters = (),
) -> FrozenList[T]:
    cursor = db.execute(sql, parameters)
    fetched: list[Sequence[object]] = cursor.fetchall()
    rows = (sqlite3.Row(cursor, tuple(row)) for row in fetched)
    return adapter.validate_python(FrozenList(map(dict, rows)))


def one[T](
    db: sqlite3.Connection,
    adapter: TypeAdapter[FrozenList[T]],
    sql: str,
    parameters: Parameters = (),
) -> T:
    (row,) = fetch(db, adapter, sql, parameters)
    return row


def first[T](
    db: sqlite3.Connection,
    adapter: TypeAdapter[FrozenList[T]],
    sql: str,
    parameters: Parameters = (),
) -> T | None:
    return next(iter(fetch(db, adapter, sql, parameters)), None)
