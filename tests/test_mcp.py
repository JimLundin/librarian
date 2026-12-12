from asyncio import run
from collections.abc import Mapping
from typing import Final

from std.collections import FrozenList, FrozenOrderedDict

from librarian.shell.interfaces.mcp import build_server
from tests.fakes import FakeApplication

TOTAL: Final = "billing.py::total"
CALLS: Final = FrozenList[tuple[str, Mapping[str, object]]]((
    ("claim", FrozenOrderedDict({"reads": FrozenList((TOTAL,))})),
    ("who_owns", FrozenOrderedDict({"symbol": TOTAL})),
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
    server = build_server(application, agent="a")

    async def scenario() -> None:
        for name, arguments in CALLS:
            _ = await server.call_tool(name, {**arguments})

    run(scenario())
    assert (
        FrozenList(found.method for found in application.log.calls) == REACHED
    )
