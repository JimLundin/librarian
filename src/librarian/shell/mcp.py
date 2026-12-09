import os
from dataclasses import dataclass
lazy from collections.abc import Sequence
lazy from pathlib import Path

from mcp.server.mcpserver import MCPServer
from ordered.types import FrozenList

from librarian.core.diff import diff_source
from librarian.core.edges import CONTRACT_KINDS, EdgeKind
from librarian.core.leases import AGENT_ENV, Mode, Request, agent_name
from librarian.core.symbols import extract
from librarian.core.views import (
    ClaimView,
    EdgeView,
    ImpactView,
    LeaseView,
    ReadSuggestion,
    Released,
    Renewed,
    SymbolView,
    claim_view,
    edge_views,
    impact_view,
    lease_views,
    suggested_reads,
    symbol_views,
)
from librarian.shell.files import read_optional
from librarian.shell.git import db_path, head_commit, read_revision, relpath
from librarian.shell.graph import GraphStore
from librarian.shell.leases import LeaseStore
lazy from librarian.core.wire import Listed

NO_AGENT = "pass agent or set LIBRARIAN_AGENT"

CLAIM = 'Claim symbols before editing them. All are granted or none. items: [{"symbol": "path/to/file.py::Class.method", "mode": "read|body|signature|add"}]. Use "body" to change internals, "signature" to change or remove a contract, "read" for code you depend on, "add" on a scope ("path::" or a class) to add new symbols in it. State your intent: other agents see it on conflict.'
RENEW = "Extend all your leases. Call every few minutes while you work."
RELEASE = (
    "Release leases on the given symbols, or all of yours when you finish."
)
WHO_OWNS = "Who holds leases on a symbol, in which mode, and why."
MY_LEASES = "Everything you currently hold."
NOTICES = "Contract changes by other agents that affect code you hold. Check before finishing."
SYMBOLS = "List the symbols in a file with their ids, kinds and line ranges, to know what to claim."
DEPENDENTS = "Who uses this symbol, and how (kind: call | type | member | import | implements | ref; exact: from the SCIP index, else matched by name). These are who gets a notice if you change its signature."
DEPENDENCIES = "What this symbol uses, and how."
SUGGEST_READS = "Read leases worth claiming for the symbols you plan to edit: the contracts they call, construct, read fields of or implement (not mere imports), minus what you already hold. Pass the result to claim()."
IMPACT = "Everything that transitively depends on these symbols (callers of callers, implementors, ...), with distance in hops, plus the tests that reach them. Use it to judge how risky a signature change is and which tests to run."
PREVIEW = (
    "Symbol-level diff of a file against HEAD: what you would need leases for."
)


@dataclass(frozen=True, slots=True)
class ClaimItem:
    symbol: str
    mode: Mode


class MissingAgentError(ValueError):
    def __init__(self) -> None:
        super().__init__(NO_AGENT)


def _who(agent: str | None) -> str:
    name = agent_name(agent, os.environ.get(AGENT_ENV))
    if name is None:
        raise MissingAgentError
    return name


@dataclass(frozen=True, slots=True)
class Tools:
    root: Path
    store: LeaseStore
    graph: GraphStore

    def synced(self) -> GraphStore:
        _ = self.graph.sync()
        return self.graph

    def rel(self, path: str) -> str:
        return relpath(self.root, self.root / path) or path

    def claim(
        self,
        items: Sequence[ClaimItem],
        intent: str = "",
        agent: str | None = None,
    ) -> ClaimView:
        requests = FrozenList(Request(item.symbol, item.mode) for item in items)
        return claim_view(
            self.store.claim(
                _who(agent), requests, intent, head_commit(self.root)
            )
        )

    def renew(self, agent: str | None = None) -> Renewed:
        return Renewed(renewed=self.store.renew(_who(agent)))

    def release(
        self, symbols: Sequence[str] = (), agent: str | None = None
    ) -> Released:
        return Released(released=self.store.release(_who(agent), symbols))

    def who_owns(self, symbol: str) -> Listed[LeaseView]:
        return lease_views(self.store.who_owns(symbol))

    def my_leases(self, agent: str | None = None) -> Listed[LeaseView]:
        return lease_views(self.store.leases_for(_who(agent)))

    def notices(self, agent: str | None = None) -> Listed[str]:
        return FrozenList(
            notice.message for notice in self.store.notices(_who(agent))
        )

    def symbols(self, path: str) -> Listed[SymbolView]:
        found = self.rel(path)
        source = (self.root / found).read_bytes()
        return symbol_views(FrozenList(extract(found, source).values()))

    def dependents(
        self, symbol: str, kinds: Sequence[EdgeKind] | None = None
    ) -> Listed[EdgeView]:
        return edge_views(self.synced().edges_to(symbol, kinds))

    def dependencies(
        self, symbol: str, kinds: Sequence[EdgeKind] | None = None
    ) -> Listed[EdgeView]:
        return edge_views(self.synced().edges_from(symbol, kinds))

    def suggest_reads(
        self, symbols: Sequence[str], agent: str | None = None
    ) -> Listed[ReadSuggestion]:
        current = self.synced()
        held = FrozenList(
            lease.symbol_id for lease in self.store.leases_for(_who(agent))
        )
        uses = FrozenList(
            edge
            for symbol in symbols
            for edge in current.edges_from(symbol, CONTRACT_KINDS)
        )
        return suggested_reads(symbols, uses, held)

    def impact(
        self,
        symbols: Sequence[str],
        depth: int | None = None,
        *,
        tests_only: bool = False,
    ) -> ImpactView:
        current = self.synced()
        return impact_view(
            current.impact(symbols, depth),
            current.affected_tests(symbols, depth),
            tests_only=tests_only,
        )

    def preview(self, path: str) -> Listed[str]:
        found = self.rel(path)
        changes = diff_source(
            found,
            read_revision(self.root, found),
            read_optional(self.root / found),
        )
        return FrozenList(str(change) for change in changes)


def build_server(root: Path) -> MCPServer:
    server = MCPServer("librarian")
    tools = Tools(root, LeaseStore(db_path(root)), GraphStore.open(root))
    server.add_tool(tools.claim, description=CLAIM)
    server.add_tool(tools.renew, description=RENEW)
    server.add_tool(tools.release, description=RELEASE)
    server.add_tool(tools.who_owns, description=WHO_OWNS)
    server.add_tool(tools.my_leases, description=MY_LEASES)
    server.add_tool(tools.notices, description=NOTICES)
    server.add_tool(tools.symbols, description=SYMBOLS)
    server.add_tool(tools.dependents, description=DEPENDENTS)
    server.add_tool(tools.dependencies, description=DEPENDENCIES)
    server.add_tool(tools.suggest_reads, description=SUGGEST_READS)
    server.add_tool(tools.impact, description=IMPACT)
    server.add_tool(tools.preview, description=PREVIEW)
    return server
