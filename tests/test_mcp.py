import asyncio
from collections.abc import Mapping
from typing import Final
lazy from collections.abc import Awaitable, Callable
lazy from pathlib import Path

import pytest
from mcp.types import CallToolResult
from pydantic import JsonValue, TypeAdapter

from librarian.shell.interfaces.mcp import build_server
from tests.program import librarian_at, make_repo

type Called = Mapping[str, JsonValue]
CALLED: Final = TypeAdapter[Called](Called)


def _structured(raw: object) -> JsonValue:
    match raw:
        case CallToolResult():
            return CALLED.validate_json(raw.model_dump_json(by_alias=True)).get(
                "structuredContent"
            )
        case _:
            return None


def _result(raw: object) -> JsonValue:
    match _structured(raw):
        case {"result": inner}:
            return inner
        case found:
            return found


type Call = Callable[..., Awaitable[JsonValue]]


async def _claim_and_own(call: Call) -> None:
    match claimed := await call(
        "claim",
        writes=[{"symbol": "billing.py::total", "aspect": "body"}],
        reads=["caller.py::report"],
        intent="fsum",
    ):
        case {
            "ok": True,
            "granted": [
                {
                    "agent": "a",
                    "writes": [
                        {"symbol": "billing.py::total", "aspect": "body"}
                    ],
                    "reads": ["caller.py::report"],
                }
            ],
        }:
            pass
        case _:
            pytest.fail(f"claim was not granted: {claimed}")
    match await call("who_owns", symbol="billing.py::total"):
        case [{"agent": "a", "intent": "fsum"}]:
            pass
        case owners:
            pytest.fail(f"unexpected owners: {owners}")
    assert await call("my_holds")
    assert await call("renew") == {"renewed": 1}


async def _read_the_graph(call: Call) -> None:
    deps = await call("dependents", symbol="billing.py::total")
    assert isinstance(deps, list)
    assert {
        "src": "caller.py::report",
        "dst": "billing.py::total",
        "kind": "call",
        "exact": True,
    } in deps
    assert await call("dependencies", symbol="caller.py::report")
    impact = await call(
        "impact", symbols=["billing.py::total"], tests_only=True
    )
    assert impact == {"tests": ["tests/test_billing.py::test_amount"]}


async def _read_files_and_finish(call: Call) -> None:
    assert await call("symbols", path="billing.py")
    assert await call("preview", path="billing.py") == []
    assert await call("notices") == []
    assert await call("release") == {"released": 2}


def test_every_tool_works_through_the_server(repo: Path) -> None:
    server = build_server(librarian_at(make_repo(repo)), "a")

    async def call(name: str, **arguments: JsonValue) -> JsonValue:
        return _result(await server.call_tool(name, arguments))

    async def scenario() -> None:
        await _claim_and_own(call)
        await _read_the_graph(call)
        await _read_files_and_finish(call)

    asyncio.run(scenario())
