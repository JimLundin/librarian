from librarian.leases import Mode, compatible

S = "billing.py::total"


def test_matrix_is_symmetric():
    for a in Mode:
        for b in Mode:
            assert compatible(a, b) == compatible(b, a)


def test_body_vs_body_conflicts_but_read_does_not(store):
    assert store.claim("a", [(S, Mode.BODY)], intent="fsum").ok
    blocked = store.claim("b", [(S, Mode.BODY)])
    assert not blocked.ok and blocked.conflicts[0].holder == "a"
    assert blocked.conflicts[0].intent == "fsum"
    assert store.claim("b", [(S, Mode.READ)]).ok


def test_signature_conflicts_with_readers(store):
    assert store.claim("reader", [(S, Mode.READ)]).ok
    assert not store.claim("writer", [(S, Mode.SIGNATURE)]).ok


def test_add_is_compatible_with_everything(store):
    scope = "billing.py::"
    assert store.claim("a", [(scope, Mode.SIGNATURE)]).ok
    assert store.claim("b", [(scope, Mode.ADD)]).ok


def test_claim_is_all_or_nothing(store):
    assert store.claim("a", [("x::f", Mode.BODY)]).ok
    result = store.claim("b", [("x::g", Mode.BODY), ("x::f", Mode.BODY)])
    assert not result.ok and not result.granted
    assert store.who_owns("x::g") == []


def test_stronger_lease_covers_weaker(store):
    assert store.claim("a", [(S, Mode.SIGNATURE)]).ok
    assert store.holds("a", S, Mode.BODY)
    assert store.claim("a", [(S, Mode.BODY)]).granted == []  # already covered


def test_leases_expire_and_renew(store, clock):
    store.claim("a", [(S, Mode.BODY)])
    clock.t += 500
    assert store.renew("a") == 1
    clock.t += 500
    assert store.who_owns(S)  # renewed, still alive
    clock.t += 700
    assert store.who_owns(S) == []
    assert store.claim("b", [(S, Mode.BODY)]).ok


def test_cap(store):
    store.max_per_agent = 2
    assert not store.claim(
        "a", [("x::1", Mode.BODY), ("x::2", Mode.BODY), ("x::3", Mode.BODY)]
    ).ok


def test_release(store):
    store.claim("a", [("x::1", Mode.BODY), ("x::2", Mode.BODY)])
    assert store.release("a", symbol_ids=["x::1"]) == 1
    assert store.release("a") == 1
    assert store.active() == []


def test_notices(store):
    store.post_notice("b", S, "a changed total")
    assert [n.message for n in store.notices("b")] == ["a changed total"]
    assert store.notices("b") == []
