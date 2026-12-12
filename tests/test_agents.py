from dataclasses import replace
from typing import Final

import pytest
from std.collections import FrozenList

from librarian.core.agents import (
    Named,
    Session,
    SessionId,
    Subagent,
    identity,
    name_of,
    session_of,
)
from librarian.core.claims import Held, Terms, owner_of, owns
from librarian.core.holds import AgentName, HoldId, Stated, WorktreeRoot
from librarian.core.keys import Key

S: Final = SessionId("s")
HERE: Final = WorktreeRoot("/repo")
THERE: Final = WorktreeRoot("/lane")
LANE: Final = Subagent(session=S, agent="x")
HELD: Final = Held(
    id=HoldId(1),
    holder=LANE,
    terms=Terms(edits=FrozenList(), reads=FrozenList(), intent=Stated(text="")),
    fingerprint=Key("k"),
    base=None,
    worktree=HERE,
    expires_at=0.0,
)


def test_librarian_agent_wins_then_the_subagent_then_the_session() -> None:
    assert identity(named="a", session="s", agent="x") == Named(
        name=AgentName("a")
    )
    assert identity(named=None, session="s", agent="x") == LANE
    assert identity(named="", session="s", agent="") == Session(id=S)
    assert identity(named=None, session=None, agent="x") is None


@pytest.mark.parametrize(
    ("agent", "name", "session"),
    FrozenList((
        (Named(name=AgentName("a")), "a", None),
        (Session(id=S), "s", S),
        (LANE, "s/x", S),
    )),
)
def test_a_name_joins_the_session_and_the_subagent(
    agent: Named | Session | Subagent, name: str, session: SessionId | None
) -> None:
    assert (name_of(agent), session_of(agent)) == (name, session)


def test_a_session_owns_its_subagents_holds_in_its_worktree_only() -> None:
    owner = owner_of(Session(id=S), worktree=HERE)
    assert owns(owner, held=HELD)
    assert not owns(owner, held=replace(HELD, worktree=THERE))
    assert not owns(
        owner,
        held=replace(HELD, holder=Subagent(session=SessionId("t"), agent="x")),
    )
    assert not owns(
        owner, held=replace(HELD, holder=Named(name=AgentName("s")))
    )


def test_a_named_committer_owns_its_named_holds_anywhere() -> None:
    owner = owner_of(Named(name=AgentName("s/x")), worktree=THERE)
    assert owns(owner, held=HELD)
    assert not owns(owner, held=replace(HELD, holder=Session(id=S)))
