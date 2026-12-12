import sqlite3
from typing import Final
lazy from pathlib import Path

from librarian.core.agents import Named
from librarian.core.holds import AgentName, Aspect
from librarian.shell.infrastructure.graph import SCHEMA_VERSION, schema_version
from librarian.shell.infrastructure.shared.database import connect
from tests.program import (
    claim,
    dependents,
    holds_path,
    librarian_at,
    make_repo,
    write_index,
)
from tests.scip_fixtures import billing_index
from tests.support import (
    BILLING,
    add_worktree,
    commit,
    stage,
    symbol,
    write_file,
)

TOTAL: Final = symbol("billing.py::total")
AMOUNT: Final = symbol("billing.py::Invoice.amount")
CALLER: Final = symbol("a.py::caller")
ONLY_IN_WT: Final = symbol("a.py::only_in_wt")
PRICE: Final = symbol("shop/pricing.py::price")
LINE: Final = symbol("shop/report.py::line")
PRICING: Final = (
    "def price(amount: int, rate: float) -> float:\n    return amount * rate\n"
)
REPORT: Final = "from shop.pricing import price\n\n\ndef line(amount: int) -> str:\n    return str(price(amount, 1.25))\n"
SIG_EDIT: Final = BILLING.replace(
    "def total(items):", "def total(items, discount=0):"
).encode()


def test_graph_lives_next_to_holds_and_queries_with_sql(repo: Path) -> None:
    found = librarian_at(make_repo(repo))
    assert claim(found, "b", Aspect.BODY, AMOUNT).ok
    db = sqlite3.connect(holds_path(found))
    rows = db.execute(
        "SELECT h.agent, e.src FROM graph_edges e JOIN holds h JOIN json_each(h.terms, '$.edits') w ON json_extract(w.value, '$.target.id') = e.src WHERE e.dst = 'billing.py::total' AND e.kind = 'call'"
    ).fetchall()
    db.close()
    assert rows == [("b", "billing.py::Invoice.amount")]


def test_old_graph_schema_is_rebuilt_without_touching_holds(repo: Path) -> None:
    found = librarian_at(make_repo(repo))
    path = holds_path(found)
    assert claim(found, "a", Aspect.BODY, TOTAL).ok
    db = sqlite3.connect(path)
    _ = db.executescript(
        "DROP TABLE graph_files; CREATE TABLE graph_files (path TEXT, hash TEXT, source TEXT); DELETE FROM graph_meta;"
    )
    db.commit()
    db.close()
    graph = librarian_at(repo)
    _ = graph.refresh()
    assert TOTAL in graph.graph.symbols_by_id((TOTAL,))
    with connect(path) as db:
        assert schema_version(db) == SCHEMA_VERSION
    (held,) = found.who_owns(TOTAL)
    assert held.agent == "a"


def test_a_signature_change_under_a_dependent_hold_is_refused(
    repo: Path,
) -> None:
    found = librarian_at(repo)
    assert AMOUNT in dependents(found, TOTAL)
    assert claim(found, "b", Aspect.BODY, AMOUNT).ok
    _ = (repo / "billing.py").write_bytes(SIG_EDIT)
    stage(repo, "billing.py")
    decision = found.gate(Named(name=AgentName("a")), notify=True)
    assert not decision.allowed
    assert "billing.py::total: you change its signature, which b reads" in (
        decision.message
    )


def test_worktrees_keep_their_own_graph_and_hear_no_unread_change(
    repo: Path, tmp_path: Path
) -> None:
    write_file(
        repo,
        "a.py",
        "def shared(x: int) -> int:\n    return x\n\n\ndef caller() -> int:\n    return shared(1)\n",
    )
    stage(repo)
    commit(repo, "a")
    other = tmp_path / "wt"
    add_worktree(repo, "wt", other)
    write_file(
        other,
        "a.py",
        "def shared(x: int, y: int) -> int:\n    return x + y\n\n\ndef only_in_wt() -> int:\n    return shared(1, 2)\n",
    )
    stage(other)
    commit(other, "wt")
    main, branch = librarian_at(repo), librarian_at(other)
    _ = main.refresh()
    _ = branch.refresh()
    stored = main.graph.stored_symbols()
    assert CALLER in (each.id for each in stored)
    assert ONLY_IN_WT not in (each.id for each in stored)
    assert claim(main, "a", Aspect.BODY, CALLER).ok
    write_file(other, "b.py", "def unrelated() -> int:\n    return 1\n")
    stage(other)
    for _ in range(2):
        assert branch.gate(Named(name=AgentName("b")), notify=True).allowed
        assert main.notices(AgentName("a")) == ()


def _shop(repo: Path, tmp_path: Path) -> tuple[Path, Path]:
    write_file(repo, "shop/pricing.py", PRICING)
    write_file(repo, "shop/report.py", REPORT)
    stage(repo)
    commit(repo, "shop")
    wa, wb = tmp_path / "wa", tmp_path / "wb"
    add_worktree(repo, "wa", wa)
    add_worktree(repo, "wb", wb)
    return wa, wb


def test_a_commit_in_another_worktree_notifies_the_holds_reading_it(
    repo: Path, tmp_path: Path
) -> None:
    wa, wb = _shop(repo, tmp_path)
    a, b = librarian_at(wa), librarian_at(wb)
    assert claim(a, "a", Aspect.BODY, PRICE).ok
    assert claim(
        b, "b", Aspect.BODY, LINE, reads=(PRICE,), read_as=Aspect.BODY
    ).ok
    write_file(
        wa,
        "shop/pricing.py",
        PRICING.replace("amount * rate", "round(amount * rate, 2)"),
    )
    stage(wa)
    assert a.gate(Named(name=AgentName("a")), notify=True).allowed
    assert [notice.message for notice in b.notices(AgentName("b"))] == [
        f"a changed the body of {PRICE}. Your hold 2 reads what changed: re-read it before relying on the old contract."
    ]


def test_an_agents_own_commit_does_not_notify_its_holds(
    repo: Path, tmp_path: Path
) -> None:
    _, wb = _shop(repo, tmp_path)
    b = librarian_at(wb)
    assert claim(
        b, "b", Aspect.BODY, LINE, reads=(PRICE,), read_as=Aspect.BODY
    ).ok
    write_file(wb, "shop/report.py", REPORT.replace("1.25", "1.5"))
    stage(wb)
    assert b.gate(Named(name=AgentName("b")), notify=True).allowed
    commit(wb, "b")
    write_index(wb, billing_index())
    assert b.notices(AgentName("b")) == ()
