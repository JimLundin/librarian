import sqlite3
from contextlib import contextmanager
lazy from collections.abc import Generator, Sequence
lazy from pathlib import Path

from ordered.types import FrozenList
lazy from pydantic import TypeAdapter

type Parameters = Sequence[str | int | float | None]
TIMEOUT = 60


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
    columns = FrozenList(name for name, *_ in cursor.description)
    rows: list[Sequence[object]] = cursor.fetchall()
    return adapter.validate_python(
        FrozenList(dict(zip(columns, row, strict=True)) for row in rows)
    )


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
