from asyncio import run
from collections.abc import Mapping
from typing import Final

from pydantic import JsonValue
from standards_runtime.collections import FrozenList

from librarian.shell.interfaces.mcp import build_server
from tests.fakes import FakeApplication

TOTAL: Final = "billing.py::total"
CALLS: Final = FrozenList[tuple[str, Mapping[str, JsonValue]]]((
    ("claim", {"reads": [TOTAL]}),
    ("who_owns", {"symbol": TOTAL}),
    ("my_holds", {}),
    ("renew", {}),
    ("dependents", {"symbol": TOTAL}),
    ("dependencies", {"symbol": TOTAL}),
    ("impact", {"symbols": [TOTAL]}),
    ("symbols", {"path": "billing.py"}),
    ("preview", {"path": "billing.py"}),
    ("notices", {}),
    ("release", {}),
))
REACHED: Final = FrozenList((
    "resolve",
    "resolve",
    "claim",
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
    server = build_server(application, agent="a")

    async def scenario() -> None:
        for name, arguments in CALLS:
            _ = await server.call_tool(name, {**arguments})

    run(scenario())
    assert (
        FrozenList(found.method for found in application.log.calls) == REACHED
    )
