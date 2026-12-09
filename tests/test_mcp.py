import asyncio
from collections.abc import Mapping
lazy from pathlib import Path

import pytest
from mcp.types import CallToolResult
from pydantic import JsonValue, TypeAdapter

from librarian.shell.mcp import build_server
from tests.support import make_repo

type Called = Mapping[str, JsonValue]
CALLED = TypeAdapter[Called](Called)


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


def test_every_tool_works_through_the_server(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("LIBRARIAN_AGENT", "a")
    server = build_server(make_repo(repo))

    async def call(name: str, **arguments: JsonValue) -> JsonValue:
        return _result(await server.call_tool(name, arguments))

    async def scenario() -> None:
        claimed = await call(
            "claim",
            items=[{"symbol": "billing.py::total", "mode": "body"}],
            intent="fsum",
        )
        match claimed:
            case {"ok": True, "granted": [{"agent": "a", "mode": "body"}]}:
                pass
            case _:
                pytest.fail(f"claim was not granted: {claimed}")
        match await call("who_owns", symbol="billing.py::total"):
            case [{"agent": "a", "intent": "fsum"}]:
                pass
            case owners:
                pytest.fail(f"unexpected owners: {owners}")
        assert await call("my_leases")
        assert await call("renew") == {"renewed": 1}
        deps = await call("dependents", symbol="billing.py::total")
        assert isinstance(deps, list)
        assert {
            "src": "caller.py::report",
            "dst": "billing.py::total",
            "kind": "call",
            "exact": True,
        } in deps
        assert await call("dependencies", symbol="caller.py::report")
        reads = await call("suggest_reads", symbols=["caller.py::report"])
        assert isinstance(reads, list)
        assert {"symbol": "billing.py::total", "mode": "read"} not in reads
        impact = await call(
            "impact", symbols=["billing.py::total"], tests_only=True
        )
        assert impact == {"tests": ["tests/test_billing.py::test_amount"]}
        assert await call("symbols", path="billing.py")
        assert await call("preview", path="billing.py") == []
        assert await call("notices") == []
        assert await call("release") == {"released": 1}

    asyncio.run(scenario())
