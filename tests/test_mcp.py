from asyncio import run
from collections.abc import Mapping
from pathlib import Path
from typing import Final

import pytest
from mcp.client import Client
from mcp.server.mcpserver.exceptions import ToolError
from mcp_types import RequestParamsMeta
from std.collections import FrozenList, FrozenOrderedDict

from librarian.core.agents import Named, Session, SessionId, Subagent, ToolUseId
from librarian.core.holds import AgentName
from librarian.core.writes import Caller
from librarian.shell.interfaces.mcp import TOOL_USE, AspectView, build_server
from tests.fakes import FakeApplication, FakeCallers, FakeWorktrees, call
from tests.support import call_tool

TOTAL: Final = "billing.py::total"
NAMED_A: Final = Named(name=AgentName("a"))
CALLS: Final = FrozenList[tuple[str, Mapping[str, object]]]((
    (
        "claim",
        FrozenOrderedDict({
            "reads": FrozenList(({"symbol": TOTAL, "aspect": "signature"},))
        }),
    ),
    ("who_owns", FrozenOrderedDict({"target": TOTAL})),
    ("my_holds", FrozenOrderedDict()),
    ("renew", FrozenOrderedDict()),
    ("dependents", FrozenOrderedDict({"symbol": TOTAL})),
    ("dependencies", FrozenOrderedDict({"symbol": TOTAL})),
    ("impact", FrozenOrderedDict({"symbols": FrozenList((TOTAL,))})),
    ("symbols", FrozenOrderedDict({"path": "billing.py"})),
    ("preview", FrozenOrderedDict({"path": "billing.py"})),
    ("notices", FrozenOrderedDict()),
    ("release", FrozenOrderedDict()),
))
REACHED: Final = FrozenList((
    "resolve",
    "claim",
    "relative",
    "who_owns",
    "held",
    "renew",
    "dependents",
    "dependencies",
    "impact",
    "relative",
    "symbols",
    "relative",
    "diff",
    "notices",
    "release",
))


def test_every_tool_reaches_the_application_through_the_server() -> None:
    application = FakeApplication()
    server = build_server(
        application, fallback=NAMED_A, worktree=FakeWorktrees()
    )

    async def scenario() -> None:
        for name, arguments in CALLS:
            _ = await server.call_tool(name, {**arguments})

    run(scenario())
    assert (
        FrozenList(found.method for found in application.log.calls) == REACHED
    )


def test_a_read_without_an_aspect_is_refused_before_claiming() -> None:
    application = FakeApplication()
    server = build_server(
        application, fallback=NAMED_A, worktree=FakeWorktrees()
    )
    with pytest.raises(ToolError, match="aspect"):
        _ = run(
            server.call_tool(
                "claim", {"reads": FrozenList(({"symbol": TOTAL},))}
            )
        )
    assert not application.log.calls


def _meta(tool_use: str) -> RequestParamsMeta:
    return RequestParamsMeta(**FrozenOrderedDict({TOOL_USE: tool_use}))


def test_a_tool_acts_for_the_caller_its_hook_recorded() -> None:
    lane = Caller(
        tool_use=ToolUseId("toolu_1"),
        cwd="/repo",
        agent=Subagent(session=SessionId("s"), agent="x"),
    )
    callers = FakeCallers(known=FrozenOrderedDict({lane.tool_use: lane}))
    application = FakeApplication(callers=callers)
    server = build_server(
        application,
        fallback=Session(id=SessionId("s")),
        worktree=FakeWorktrees(),
    )

    async def scenario() -> None:
        async with Client(server) as client:
            _ = await client.call_tool("my_holds", meta=_meta("toolu_1"))
            _ = await client.call_tool("my_holds", meta=_meta("toolu_2"))

    run(scenario())
    assert callers.log.calls == FrozenList((
        call("caller", ToolUseId("toolu_1")),
        call("caller", ToolUseId("toolu_2")),
    ))
    assert application.log.calls == FrozenList((
        call("held", AgentName("s/x")),
        call("held", AgentName("s")),
    ))


def test_a_recorded_caller_acts_in_the_worktree_holding_its_folder() -> None:
    lane = Caller(
        tool_use=ToolUseId("toolu_1"),
        cwd="/repo/wb/src",
        agent=Subagent(session=SessionId("s"), agent="x"),
    )
    application = FakeApplication(
        callers=FakeCallers(known=FrozenOrderedDict({lane.tool_use: lane}))
    )
    wb = FakeApplication()
    worktrees = FakeWorktrees(found=FrozenOrderedDict({Path(lane.cwd): wb}))
    server = build_server(application, fallback=None, worktree=worktrees)

    async def scenario() -> None:
        async with Client(server) as client:
            _ = await call_tool(
                client,
                "claim",
                meta=_meta("toolu_1"),
                writes=FrozenList((AspectView(symbol=TOTAL, aspect="body"),)),
            )

    run(scenario())
    assert worktrees.log.calls == FrozenList((
        call("worktree", Path("/repo/wb/src")),
    ))
    assert FrozenList(found.method for found in wb.log.calls) == FrozenList((
        "resolve",
        "claim",
    ))
    assert not application.log.calls
