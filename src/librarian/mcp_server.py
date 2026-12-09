"""MCP server: the tools agents use to claim, renew and release their parts.

Run one per agent over stdio (``librarian mcp``) with $LIBRARIAN_AGENT set, or
pass ``agent`` explicitly on each call. All servers share one lease DB.
"""

from __future__ import annotations

import os
from dataclasses import asdict
from pathlib import Path

from .diff import diff_source
from .leases import LeaseStore, Mode
from .repo import db_path, find_root, head_commit, read_head, relpath
from .symbols import DECL_KINDS, extract


def build_server(root: Path):
    try:  # mcp >= 2
        from mcp.server.mcpserver import MCPServer as Server
    except ImportError:  # mcp 1.x
        from mcp.server.fastmcp import FastMCP as Server

    mcp = Server("librarian")
    store = LeaseStore(db_path(root))

    def who(agent: str | None) -> str:
        name = agent or os.environ.get("LIBRARIAN_AGENT")
        if not name:
            raise ValueError("pass agent or set LIBRARIAN_AGENT")
        return name

    def lease_dict(lease) -> dict:
        d = asdict(lease)
        d["mode"] = lease.mode.value
        return d

    @mcp.tool()
    def claim(
        items: list[dict], intent: str = "", agent: str | None = None
    ) -> dict:
        """Claim symbols before editing them. All are granted or none.

        items: [{"symbol": "path/to/file.py::Class.method", "mode": "read|body|signature|add"}]
        Use "body" to change internals, "signature" to change or remove a contract,
        "read" for code you depend on, "add" on a scope ("path::" or a class) to add
        new symbols in it. State your intent: other agents see it on conflict.
        """
        result = store.claim(
            who(agent),
            [(i["symbol"], Mode(i["mode"])) for i in items],
            intent,
            head_commit(root),
        )
        return {
            "ok": result.ok,
            "granted": [lease_dict(l) for l in result.granted],
            "conflicts": [str(c) for c in result.conflicts],
            "error": result.error,
        }

    @mcp.tool()
    def renew(agent: str | None = None) -> dict:
        """Extend all your leases. Call every few minutes while you work."""
        return {"renewed": store.renew(who(agent))}

    @mcp.tool()
    def release(
        symbols: list[str] | None = None, agent: str | None = None
    ) -> dict:
        """Release leases on the given symbols, or all of yours when you finish."""
        return {"released": store.release(who(agent), symbol_ids=symbols)}

    @mcp.tool()
    def who_owns(symbol: str) -> list[dict]:
        """Who holds leases on a symbol, in which mode, and why."""
        return [lease_dict(l) for l in store.who_owns(symbol)]

    @mcp.tool()
    def my_leases(agent: str | None = None) -> list[dict]:
        """Everything you currently hold."""
        return [lease_dict(l) for l in store.leases_for(who(agent))]

    @mcp.tool()
    def notices(agent: str | None = None) -> list[str]:
        """Contract changes by other agents that affect code you hold. Check before finishing."""
        return [n.message for n in store.notices(who(agent))]

    @mcp.tool()
    def symbols(path: str) -> list[dict]:
        """List the symbols in a file with their ids, kinds and line ranges, to know what to claim."""
        rel = relpath(root, root / path) or path
        source = (root / rel).read_bytes()
        return [
            {"id": s.id, "kind": s.kind, "lines": [s.start_line, s.end_line]}
            for s in extract(rel, source).values()
            if s.kind in DECL_KINDS
        ]

    graph_store = None

    def graph():
        nonlocal graph_store
        from .graphdb import GraphStore

        if graph_store is None:
            graph_store = GraphStore(root)
        graph_store.sync()  # incremental: only re-parses files that changed
        return graph_store

    def edge_dict(e) -> dict:
        return {
            "src": e.src,
            "dst": e.dst,
            "kind": e.kind,
            "exact": e.source == "scip",
        }

    @mcp.tool()
    def dependents(symbol: str, kinds: list[str] | None = None) -> list[dict]:
        """Who uses this symbol, and how (kind: call | type | member | import |
        implements | ref; exact: from the SCIP index, else matched by name).
        These are who gets a notice if you change its signature."""
        return [edge_dict(e) for e in graph().edges_to(symbol, kinds)]

    @mcp.tool()
    def dependencies(symbol: str, kinds: list[str] | None = None) -> list[dict]:
        """What this symbol uses, and how."""
        return [edge_dict(e) for e in graph().edges_from(symbol, kinds)]

    @mcp.tool()
    def suggest_reads(
        symbols: list[str], agent: str | None = None
    ) -> list[dict]:
        """Read leases worth claiming for the symbols you plan to edit: the contracts
        they call, construct, read fields of or implement (not mere imports), minus
        what you already hold. Pass the result straight to claim()."""
        from .edges import CONTRACT_KINDS

        g, me = graph(), who(agent)
        mine = {l.symbol_id for l in store.leases_for(me)}
        deps = {e.dst for s in symbols for e in g.edges_from(s, CONTRACT_KINDS)}
        return [
            {"symbol": d, "mode": "read"}
            for d in sorted(deps - mine - set(symbols))
        ]

    @mcp.tool()
    def impact(
        symbols: list[str], depth: int | None = None, tests_only: bool = False
    ) -> dict:
        """Everything that transitively depends on these symbols (callers of callers,
        implementors, ...), with distance in hops, plus the tests that reach them.
        Use it to judge how risky a signature change is and which tests to run."""
        g = graph()
        reach = g.impact(symbols, depth)
        tests = g.affected_tests(symbols, depth)
        if tests_only:
            return {"tests": tests}
        return {
            "affected": [
                {"symbol": s, "hops": d}
                for s, d in sorted(reach.items(), key=lambda x: (x[1], x[0]))
            ],
            "tests": tests,
        }

    @mcp.tool()
    def preview(path: str) -> list[str]:
        """Symbol-level diff of a file against HEAD: what you would need leases for."""
        rel = relpath(root, root / path) or path
        current = (root / rel).read_bytes() if (root / rel).exists() else None
        return [str(c) for c in diff_source(rel, read_head(root, rel), current)]

    return mcp


def main(root: str | None = None) -> None:
    build_server(find_root(root or os.getcwd())).run()
