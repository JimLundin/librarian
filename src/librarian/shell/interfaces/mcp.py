from dataclasses import dataclass
from pathlib import PurePath
from typing import Final, final
lazy from collections.abc import Sequence

from mcp.server.mcpserver import MCPServer
from ordered.types import FrozenList

from librarian.core.leases import Mode, Request, agent_name
from librarian.core.symbols import read_symbol_id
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
    read_suggestions,
    symbol_views,
)
lazy from librarian.core.edges import EdgeKind
lazy from librarian.core.wire import Listed
lazy from librarian.shell.application import Librarian

NO_AGENT: Final = "pass agent or set LIBRARIAN_AGENT"

CLAIM: Final = 'Claim symbols before editing them. All are granted or none. items: [{"symbol": "path/to/file.py::Class.method", "mode": "read|body|signature|add"}]. Use "body" to change internals, "signature" to change or remove a contract, "read" for code you depend on, "add" on a scope ("path::" or a class) to add new symbols in it. State your intent: other agents see it on conflict.'
RENEW: Final = "Extend all your leases. Call every few minutes while you work."
RELEASE: Final = (
    "Release leases on the given symbols, or all of yours when you finish."
)
WHO_OWNS: Final = "Who holds leases on a symbol, in which mode, and why."
MY_LEASES: Final = "Everything you currently hold."
NOTICES: Final = "Contract changes by other agents that affect code you hold. Check before finishing."
SYMBOLS: Final = "List the symbols in a file with their ids, kinds and line ranges, to know what to claim."
DEPENDENTS: Final = "Who uses this symbol, and how (kind: call | type | member | import | implements | ref; exact: from the SCIP index, else matched by name). These are who gets a notice if you change its signature."
DEPENDENCIES: Final = "What this symbol uses, and how."
SUGGEST_READS: Final = "Read leases worth claiming for the symbols you plan to edit: the contracts they call, construct, read fields of or implement (not mere imports), minus what you already hold. Pass the result to claim()."
IMPACT: Final = "Everything that transitively depends on these symbols (callers of callers, implementors, ...), with distance in hops, plus the tests that reach them. Use it to judge how risky a signature change is and which tests to run."
PREVIEW: Final = (
    "Symbol-level diff of a file against HEAD: what you would need leases for."
)


@final
@dataclass(frozen=True, slots=True)
class ClaimItem:
    symbol: str
    mode: Mode


@final
class MissingAgentError(ValueError):
    def __init__(self) -> None:
        super().__init__(NO_AGENT)


@final
@dataclass(frozen=True, slots=True)
class Tools:
    librarian: Librarian
    agent: str | None

    def _who(self, agent: str | None) -> str:
        name = agent_name(agent, self.agent)
        if name is None:
            raise MissingAgentError
        return name

    def _path(self, path: str) -> str:
        return self.librarian.relative(PurePath(path))

    def claim(
        self,
        items: Sequence[ClaimItem],
        intent: str = "",
        agent: str | None = None,
    ) -> ClaimView:
        requests = FrozenList(
            Request(read_symbol_id(item.symbol), item.mode) for item in items
        )
        return claim_view(
            self.librarian.claim(self._who(agent), requests, intent)
        )

    def renew(self, agent: str | None = None) -> Renewed:
        return Renewed(renewed=self.librarian.renew(self._who(agent)))

    def release(
        self, symbols: Sequence[str] = (), agent: str | None = None
    ) -> Released:
        return Released(
            released=self.librarian.release(
                self._who(agent), FrozenList(map(read_symbol_id, symbols))
            )
        )

    def who_owns(self, symbol: str) -> Listed[LeaseView]:
        return lease_views(self.librarian.who_owns(read_symbol_id(symbol)))

    def my_leases(self, agent: str | None = None) -> Listed[LeaseView]:
        return lease_views(self.librarian.held(self._who(agent)))

    def notices(self, agent: str | None = None) -> Listed[str]:
        return FrozenList(
            notice.message
            for notice in self.librarian.notices(self._who(agent))
        )

    def symbols(self, path: str) -> Listed[SymbolView]:
        return symbol_views(self.librarian.symbols(self._path(path)))

    def dependents(
        self, symbol: str, kinds: Sequence[EdgeKind] | None = None
    ) -> Listed[EdgeView]:
        return edge_views(
            self.librarian.dependents(read_symbol_id(symbol), kinds)
        )

    def dependencies(
        self, symbol: str, kinds: Sequence[EdgeKind] | None = None
    ) -> Listed[EdgeView]:
        return edge_views(
            self.librarian.dependencies(read_symbol_id(symbol), kinds)
        )

    def suggest_reads(
        self, symbols: Sequence[str], agent: str | None = None
    ) -> Listed[ReadSuggestion]:
        return read_suggestions(
            self.librarian.reads_to_claim(
                self._who(agent), FrozenList(map(read_symbol_id, symbols))
            )
        )

    def impact(
        self,
        symbols: Sequence[str],
        depth: int | None = None,
        *,
        tests_only: bool = False,
    ) -> ImpactView:
        return impact_view(
            self.librarian.impact(
                FrozenList(map(read_symbol_id, symbols)), depth
            ),
            tests_only=tests_only,
        )

    def preview(self, path: str) -> Listed[str]:
        return FrozenList(
            str(change) for change in self.librarian.diff(self._path(path))
        )


def build_server(librarian: Librarian, agent: str | None) -> MCPServer:
    server = MCPServer("librarian")
    tools = Tools(librarian, agent)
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
