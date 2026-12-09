"""Call every MCP tool through the real server, the way agents do (worker threads included)."""

import asyncio
import json

import pytest

pytest.importorskip("mcp")

from librarian.mcp_server import build_server

from test_graphdb import make_repo


def _result(r):
    structured = getattr(r, "structuredContent", None)  # mcp 2.x CallToolResult
    if structured is not None:
        return structured.get("result", structured)
    content = getattr(r, "content", None) or (
        r[0] if isinstance(r, tuple) else r
    )
    if isinstance(content, list) and content and hasattr(content[0], "text"):
        texts = [c.text for c in content]
        try:
            return (
                [json.loads(t) for t in texts]
                if len(texts) > 1
                else json.loads(texts[0])
            )
        except json.JSONDecodeError:
            return texts
    return content


def test_every_tool_works_through_the_server(repo, monkeypatch):
    make_repo(repo)
    monkeypatch.setenv("LIBRARIAN_AGENT", "a")
    server = build_server(repo)

    async def call(name, **args):
        return _result(await server.call_tool(name, args))

    async def scenario():
        claimed = await call(
            "claim",
            items=[{"symbol": "billing.py::total", "mode": "body"}],
            intent="fsum",
        )
        assert claimed["ok"]
        assert await call("my_leases")
        owners = await call("who_owns", symbol="billing.py::total")
        owners = owners if isinstance(owners, list) else [owners]
        assert owners[0]["agent"] == "a"
        assert await call("renew") == {"renewed": 1}
        deps = await call("dependents", symbol="billing.py::total")
        deps = deps if isinstance(deps, list) else [deps]
        assert {
            "src": "caller.py::report",
            "dst": "billing.py::total",
            "kind": "call",
            "exact": True,
        } in deps
        assert await call("dependencies", symbol="caller.py::report")
        reads = await call("suggest_reads", symbols=["caller.py::report"])
        reads = reads if isinstance(reads, list) else [reads]
        assert {
            "symbol": "billing.py::total",
            "mode": "read",
        } not in reads  # a already holds it
        impact = await call(
            "impact", symbols=["billing.py::total"], tests_only=True
        )
        assert impact == {"tests": ["tests/test_billing.py::test_amount"]}
        assert await call("symbols", path="billing.py")
        await call("preview", path="billing.py")
        await call("notices")
        assert await call("release") == {"released": 1}

    asyncio.run(scenario())
