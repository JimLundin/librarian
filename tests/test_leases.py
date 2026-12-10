from dataclasses import replace
from typing import Final

from librarian.core.leases import Mode, Request, compatible, covered
from librarian.core.notices import Message
from tests.support import FakeClock, requests, symbol, symbols
lazy from librarian.shell.infrastructure.leases import LeaseStore

S: Final = symbol("billing.py::total")
SCOPE: Final = symbol("billing.py::")


def test_matrix_is_symmetric() -> None:
    assert all(compatible(a, b) == compatible(b, a) for a in Mode for b in Mode)


def test_body_vs_body_conflicts_but_read_does_not(store: LeaseStore) -> None:
    assert store.claim("a", requests(Mode.BODY, S), intent="fsum").ok
    blocked = store.claim("b", requests(Mode.BODY, S))
    assert not blocked.ok
    (conflict,) = blocked.conflicts
    assert (conflict.holder, conflict.intent) == ("a", "fsum")
    assert store.claim("b", requests(Mode.READ, S)).ok


def test_signature_conflicts_with_readers(store: LeaseStore) -> None:
    assert store.claim("reader", requests(Mode.READ, S)).ok
    assert not store.claim("writer", requests(Mode.SIGNATURE, S)).ok


def test_add_is_compatible_with_everything(store: LeaseStore) -> None:
    assert store.claim("a", requests(Mode.SIGNATURE, SCOPE)).ok
    assert store.claim("b", requests(Mode.ADD, SCOPE)).ok


def test_claim_is_all_or_nothing(store: LeaseStore) -> None:
    assert store.claim("a", requests(Mode.BODY, *symbols("x::f"))).ok
    result = store.claim("b", requests(Mode.BODY, *symbols("x::g", "x::f")))
    assert not result.ok
    assert not result.granted
    assert not store.who_owns(symbol("x::g"))


def test_stronger_lease_covers_weaker(store: LeaseStore) -> None:
    assert store.claim("a", requests(Mode.SIGNATURE, S)).ok
    assert covered("a", Request(S, Mode.BODY), store.who_owns(S))
    assert not store.claim("a", requests(Mode.BODY, S)).granted


def test_leases_expire_and_renew(store: LeaseStore, clock: FakeClock) -> None:
    _ = store.claim("a", requests(Mode.BODY, S))
    renewing = replace(store, clock=FakeClock(clock.now + 500))
    assert renewing.renew("a") == 1
    assert replace(store, clock=FakeClock(clock.now + 1000)).who_owns(S)
    later = replace(store, clock=FakeClock(clock.now + 1700))
    assert not later.who_owns(S)
    assert later.claim("b", requests(Mode.BODY, S)).ok


def test_an_expired_lease_is_gone_once_seen_late(
    store: LeaseStore, clock: FakeClock
) -> None:
    _ = store.claim("a", requests(Mode.BODY, S))
    assert not replace(store, clock=FakeClock(clock.now + 700)).active()
    assert not store.who_owns(S)


def test_cap(store: LeaseStore) -> None:
    capped = replace(store, max_per_agent=2)
    assert not capped.claim(
        "a", requests(Mode.BODY, *symbols("x::1", "x::2", "x::3"))
    ).ok


def test_release(store: LeaseStore) -> None:
    _ = store.claim("a", requests(Mode.BODY, *symbols("x::1", "x::2")))
    assert store.release("a", symbols("x::1")) == 1
    assert store.release("a") == 1
    assert not store.active()


def test_notices(store: LeaseStore) -> None:
    assert store.post((Message("b", S, "a changed total"),)) == 1
    assert [notice.message for notice in store.notices("b")] == [
        "a changed total"
    ]
    assert not store.notices("b")
