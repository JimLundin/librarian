from dataclasses import replace
from sqlite3 import connect
from typing import Final
lazy from pathlib import Path

import pytest

from librarian.core.holds import AgentName, Aspect
from librarian.shell.infrastructure.holds import HoldStore
from tests.support import FakeClock, claim, librarian_at, read, symbol
lazy from librarian.shell.application import Librarian

TOTAL: Final = symbol("billing.py::total")
VAT: Final = symbol("billing.py::Invoice.vat")
INVOICE: Final = symbol("billing.py::Invoice")
A: Final = AgentName("a")


@pytest.fixture
def clocked(repo: Path, clock: FakeClock) -> Librarian:
    found = librarian_at(repo)
    return replace(
        found, holds=HoldStore(found.holds.path, ttl=600, clock=clock)
    )


def _later(found: Librarian, clock: FakeClock, seconds: float) -> Librarian:
    return replace(
        found, holds=replace(found.holds, clock=FakeClock(clock.now + seconds))
    )


def test_a_claim_is_all_or_nothing(clocked: Librarian) -> None:
    assert claim(clocked, "a", Aspect.BODY, TOTAL).ok
    result = claim(clocked, "b", Aspect.BODY, VAT, TOTAL)
    assert not result.ok
    assert not result.granted
    assert [held.agent for held in clocked.who_owns(VAT)] == []


def test_a_signature_hold_covers_a_body_write(clocked: Librarian) -> None:
    assert claim(clocked, "a", Aspect.SIGNATURE, TOTAL).ok
    covered = claim(clocked, "a", Aspect.BODY, TOTAL)
    assert covered.ok
    assert not covered.granted
    assert claim(clocked, "a", Aspect.SIGNATURE, VAT).granted


def test_holds_expire_and_renew(clocked: Librarian, clock: FakeClock) -> None:
    assert claim(clocked, "a", Aspect.BODY, TOTAL).ok
    assert _later(clocked, clock, 500).renew(A) == 1
    assert _later(clocked, clock, 1000).who_owns(TOTAL)
    later = _later(clocked, clock, 1700)
    assert not later.who_owns(TOTAL)
    assert claim(later, "b", Aspect.BODY, TOTAL).ok


def test_an_expired_hold_is_gone_once_seen_late(
    clocked: Librarian, clock: FakeClock
) -> None:
    assert claim(clocked, "a", Aspect.BODY, TOTAL).ok
    assert not _later(clocked, clock, 700).held(A)
    assert not clocked.held(A)


def test_the_cap_admits_exactly_its_count(clocked: Librarian) -> None:
    capped = replace(clocked, holds=replace(clocked.holds, max_per_agent=2))
    assert claim(capped, "a", Aspect.BODY, TOTAL).ok
    refused = claim(capped, "a", Aspect.BODY, VAT, INVOICE)
    assert refused.error == "hold cap reached: 1 held + 2 asked > 2"
    assert claim(capped, "a", Aspect.BODY, VAT).ok


def test_release_drops_the_named_symbols_then_the_rest(
    clocked: Librarian,
) -> None:
    assert claim(clocked, "a", Aspect.BODY, TOTAL, VAT).ok
    assert read(clocked, "a", INVOICE).ok
    assert clocked.release(A, (TOTAL,)) == 1
    assert [
        [edit.aspect for edit in held.terms.edits] for held in clocked.held(A)
    ] == [[Aspect.BODY], []]
    assert clocked.release(A) == len((VAT, INVOICE))
    assert not clocked.held(A)


def test_a_store_of_an_older_schema_is_rebuilt(tmp_path: Path) -> None:
    path = tmp_path / "holds.db"
    old = connect(path)
    _ = old.executescript(
        "CREATE TABLE leases (id INTEGER); CREATE TABLE notices (symbol_id TEXT);"
    )
    old.close()
    _ = HoldStore(path)
    db = connect(path)
    tables = db.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table' AND name IN ('leases', 'holds', 'notices') ORDER BY name"
    ).fetchall()
    columns = db.execute(
        "SELECT name FROM pragma_table_info('notices')"
    ).fetchall()
    db.close()
    assert tables == [("holds",), ("notices",)]
    assert ("hold",) in columns
