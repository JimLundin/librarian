from pathlib import Path, PurePath
from typing import Final, NotRequired, Protocol, TypedDict, final
lazy from collections.abc import Callable, Sequence

from std.collections import FrozenList, FrozenOrderedDict
from std.record import record
lazy from mcp.server.mcpserver import Context, MCPServer

from librarian.core.agents import Named, ToolUseId, name_of
from librarian.core.claims import (
    ClaimResult,
    Edit,
    Reading,
    Terms,
    UnknownSymbol,
    describe,
    parse_owned,
    target_subject,
)
from librarian.core.diff import change_line
from librarian.core.graph import nearest_first
from librarian.core.holds import Aspect, Stated
from librarian.core.symbols import (
    ID_SEPARATOR,
    InvalidSymbolId,
    declarations,
    kind_of,
)
from librarian.core.tree import InvalidPath
from librarian.core.views import EdgeView, Hop, edge_views
from librarian.core.writes import Caller
from librarian.shell.wire import Listed, WireIntent, read_symbol_id, wire_intent
lazy from librarian.core.agents import Committer, Identity
lazy from librarian.core.check import Decision
lazy from librarian.core.claims import Held, Owned, Target
lazy from librarian.core.codemap import CodeMap, NoMergeBase
lazy from librarian.core.diff import Change
lazy from librarian.core.edges import Edge, EdgeKind
lazy from librarian.core.graph import Impact
lazy from librarian.core.holds import AgentName
lazy from librarian.core.notices import Notice
lazy from librarian.core.symbols import Symbol, SymbolId

TOOL_USE: Final = "claudecode/toolUseId"
NO_AGENT: Final = "pass agent, set LIBRARIAN_AGENT or run under Claude Code"

CLAIM: Final = 'Claim what you will edit before editing it. All of it is granted or none. writes: [{"symbol": "path/to/file.py::Class.method", "aspect": "body|signature|members"}]. Use "body" to change internals, "signature" to change or remove a contract, "members" on a scope ("path::" or a class) to add symbols to it. Librarian reads the signatures of what your writes use. List in reads any other symbol you rely on, with the aspect you rely on: [{"symbol": "path/to/file.py::price", "aspect": "signature|body"}]. Read a function you call as "signature": a change to its internals then does not notify you. Read "body" only when you rely on how it works, and "path::" for a whole file. Name a config setting by its key path in its file, such as "pyproject.toml::tool.ruff"; it has one aspect, its value, and a write to it clashes with any write or read of a setting above or below it. State your intent: other agents see it on conflict.'
RENEW: Final = "Extend the holds you claimed. Call every few minutes while you work. Holds the write hook took for your edits are not extended: they expire on their own."
RELEASE: Final = (
    "Release your holds on the given symbols, or all of them when you finish."
)
WHO_OWNS: Final = "Which holds write or read a symbol, or any symbol in a file, by whom and why. Pass a symbol id (path/to/file.py::Class.method) or a file path (path/to/file.py)."
OWNED_FORM: Final = "expected a file path such as 'src/pkg/mod.py' or a symbol id such as 'src/pkg/mod.py::Class.method'"
MY_HOLDS: Final = "Everything you currently hold."
NOTICES: Final = (
    "Changes by other agents to code your holds read. Check before finishing."
)
SYMBOLS: Final = "List the symbols in a file with their ids, kinds and line ranges, to know what to claim."
DEPENDENTS: Final = "Who uses this symbol, and how (kind: call | type | member | import | implements | ref; exact: from the SCIP index, else matched by name). Their holds read it, so changing its signature clashes with them."
DEPENDENCIES: Final = "What this symbol uses, and how."
IMPACT: Final = "Everything that transitively depends on these symbols (callers of callers, implementors, ...), with distance in hops, plus the tests that reach them. Use it to judge how risky a signature change is and which tests to run."
PREVIEW: Final = (
    "Symbol-level diff of a file against HEAD: what you would need to hold."
)


class AspectView(TypedDict, closed=True):
    symbol: str
    aspect: str


class HoldView(TypedDict, closed=True):
    id: int
    agent: str
    writes: Listed[AspectView]
    reads: Listed[AspectView]
    intent: WireIntent
    base: str | None
    expires_at: float


class ClaimView(TypedDict, closed=True):
    ok: bool
    granted: Listed[HoldView]
    conflicts: Listed[str]
    error: str | None
    tests: Listed[str]
    unlinked: str | None


class Refused(TypedDict, closed=True):
    error: str


class Renewed(TypedDict, closed=True):
    renewed: int


class Released(TypedDict, closed=True):
    released: int


class SymbolView(TypedDict, closed=True):
    id: str
    kind: str
    lines: tuple[int, int]


class ImpactView(TypedDict, closed=True):
    affected: NotRequired[Listed[Hop]]
    tests: Listed[str]


def _aspect_view(target: Target, *, aspect: Aspect) -> AspectView:
    return AspectView(symbol=str(target_subject(target)), aspect=aspect.value)


def hold_views(holds: Sequence[Held]) -> Listed[HoldView]:
    return FrozenList(
        HoldView(
            id=held.id,
            agent=held.agent,
            writes=FrozenList(
                _aspect_view(edit.target, aspect=edit.aspect)
                for edit in held.terms.edits
            ),
            reads=FrozenList(
                _aspect_view(reading.target, aspect=reading.aspect)
                for reading in held.terms.reads
            ),
            intent=wire_intent(held.terms.intent),
            base=held.base,
            expires_at=held.expires_at,
        )
        for held in holds
    )


def claim_view(result: ClaimResult) -> ClaimView:
    return ClaimView(
        ok=result.ok,
        granted=hold_views(result.granted),
        conflicts=FrozenList(map(describe, result.conflicts)),
        error=result.error,
        tests=FrozenList(map(str, result.tests)),
        unlinked=f"{result.unlinked}; holds see no package edges"
        if result.unlinked is not None
        else None,
    )


def symbol_views(symbols: Sequence[Symbol]) -> Listed[SymbolView]:
    return FrozenList(
        SymbolView(
            id=str(symbol.id),
            kind=kind_of(symbol).value,
            lines=(symbol.span.start.line, symbol.span.end.line),
        )
        for symbol in declarations(symbols)
    )


def impact_view(impact: Impact, *, tests_only: bool) -> ImpactView:
    tests = FrozenList(str(test) for test in impact.tests)
    if tests_only:
        return ImpactView(tests=tests)
    return ImpactView(
        affected=FrozenList(
            Hop(symbol=str(sid), hops=hops)
            for sid, hops in nearest_first(impact.reach)
        ),
        tests=tests,
    )


class Callers(Protocol):
    def caller(self, tool_use: ToolUseId) -> Caller | None: ...


class Application(Protocol):
    def relative(self, path: PurePath) -> str: ...

    def resolve(
        self, symbols: Sequence[SymbolId]
    ) -> FrozenOrderedDict[SymbolId, Target] | UnknownSymbol | InvalidPath: ...

    def claim(self, agent: Identity, *, terms: Terms) -> ClaimResult: ...

    @property
    def callers(self) -> Callers: ...

    def renew(self, agent: AgentName) -> int: ...

    def release(
        self, agent: AgentName, *, symbols: Sequence[SymbolId]
    ) -> int: ...

    def held(self, agent: AgentName) -> FrozenList[Held]: ...

    def who_owns(self, owned: Owned) -> FrozenList[Held]: ...

    def notices(self, agent: AgentName) -> FrozenList[Notice]: ...

    def symbols(self, path: str) -> FrozenList[Symbol]: ...

    def dependents(
        self, symbol: SymbolId, *, kinds: Sequence[EdgeKind] | None
    ) -> FrozenList[Edge]: ...

    def dependencies(
        self, symbol: SymbolId, *, kinds: Sequence[EdgeKind] | None
    ) -> FrozenList[Edge]: ...

    def impact(
        self, symbols: Sequence[SymbolId], *, depth: int | None
    ) -> Impact: ...

    def diff(self, path: str) -> FrozenList[Change]: ...

    def gate(self, committer: Committer, *, notify: bool) -> Decision: ...

    def codemap(self, base: str | None) -> CodeMap | NoMergeBase: ...


@final
@record
class AspectItem:
    symbol: str
    aspect: Aspect


@final
class MissingAgentError(ValueError):
    def __init__(self) -> None:
        super().__init__(NO_AGENT)


def _tool_use(context: Context | None) -> ToolUseId | None:
    if context is None:
        return None
    try:
        meta = context.request_context.meta
    except ValueError:
        return None
    match meta and meta.get(TOOL_USE):
        case str() as found:
            return ToolUseId(found)
        case _:
            return None


@final
@record
class Acting:
    agent: Identity
    librarian: Application

    @property
    def name(self) -> AgentName:
        return name_of(self.agent)

    def resolve(
        self, symbols: Sequence[str]
    ) -> FrozenOrderedDict[SymbolId, Target] | UnknownSymbol | InvalidPath:
        return self.librarian.resolve(FrozenList(map(read_symbol_id, symbols)))


@final
@record
class Tools:
    librarian: Application
    fallback: Committer | None
    worktree: Callable[[Path], Application | None]

    def _caller(self, context: Context | None) -> Caller | None:
        match _tool_use(context):
            case None:
                return None
            case tool_use:
                return self.librarian.callers.caller(tool_use)

    def _acting(self, agent: str | None, *, context: Context | None) -> Acting:
        if agent:
            return Acting(
                agent=Named(name=AgentName(agent)), librarian=self.librarian
            )
        match self._caller(context), self.fallback:
            case Caller(cwd=cwd, agent=found), _:
                return Acting(
                    agent=found,
                    librarian=self.worktree(Path(cwd)) or self.librarian,
                )
            case None, None:
                raise MissingAgentError
            case None, fallback:
                return Acting(agent=fallback, librarian=self.librarian)

    def _path(self, path: str) -> str:
        return self.librarian.relative(PurePath(path))

    def claim(
        self,
        writes: Sequence[AspectItem] = (),
        *,
        reads: Sequence[AspectItem] = (),
        intent: str = "",
        agent: str | None = None,
        context: Context | None = None,
    ) -> ClaimView:
        acting = self._acting(agent, context=context)
        match acting.resolve(
            FrozenList(item.symbol for item in (*writes, *reads))
        ):
            case UnknownSymbol() | InvalidPath() as refused:
                return claim_view(
                    ClaimResult(
                        granted=FrozenList(),
                        conflicts=FrozenList(),
                        error=str(refused),
                    )
                )
            case targets:
                terms = Terms(
                    edits=FrozenList(
                        Edit(target=target, aspect=item.aspect)
                        for item in writes
                        if (target := targets.get(read_symbol_id(item.symbol)))
                        is not None
                    ),
                    reads=FrozenList(
                        Reading(target=target, aspect=item.aspect)
                        for item in reads
                        if (target := targets.get(read_symbol_id(item.symbol)))
                        is not None
                    ),
                    intent=Stated(text=intent),
                )
                return claim_view(
                    acting.librarian.claim(acting.agent, terms=terms)
                )

    def renew(
        self, agent: str | None = None, *, context: Context | None = None
    ) -> Renewed:
        acting = self._acting(agent, context=context)
        return Renewed(renewed=acting.librarian.renew(acting.name))

    def release(
        self,
        symbols: Sequence[str] = (),
        *,
        agent: str | None = None,
        context: Context | None = None,
    ) -> Released:
        acting = self._acting(agent, context=context)
        return Released(
            released=acting.librarian.release(
                acting.name, symbols=FrozenList(map(read_symbol_id, symbols))
            )
        )

    def who_owns(self, target: str) -> Listed[HoldView] | Refused:
        path, separator, qualname = target.partition(ID_SEPARATOR)
        match parse_owned(f"{self._path(path)}{separator}{qualname}"):
            case InvalidSymbolId() | InvalidPath() as refused:
                return Refused(error=f"{refused}; {OWNED_FORM}")
            case owned:
                return hold_views(self.librarian.who_owns(owned))

    def my_holds(
        self, agent: str | None = None, *, context: Context | None = None
    ) -> Listed[HoldView]:
        acting = self._acting(agent, context=context)
        return hold_views(acting.librarian.held(acting.name))

    def notices(
        self, agent: str | None = None, *, context: Context | None = None
    ) -> Listed[str]:
        acting = self._acting(agent, context=context)
        return FrozenList(
            notice.message for notice in acting.librarian.notices(acting.name)
        )

    def symbols(self, path: str) -> Listed[SymbolView]:
        return symbol_views(self.librarian.symbols(self._path(path)))

    def dependents(
        self, symbol: str, *, kinds: Sequence[EdgeKind] | None = None
    ) -> Listed[EdgeView]:
        return edge_views(
            self.librarian.dependents(read_symbol_id(symbol), kinds=kinds)
        )

    def dependencies(
        self, symbol: str, *, kinds: Sequence[EdgeKind] | None = None
    ) -> Listed[EdgeView]:
        return edge_views(
            self.librarian.dependencies(read_symbol_id(symbol), kinds=kinds)
        )

    def impact(
        self,
        symbols: Sequence[str],
        *,
        depth: int | None = None,
        tests_only: bool = False,
    ) -> ImpactView:
        return impact_view(
            self.librarian.impact(
                FrozenList(map(read_symbol_id, symbols)), depth=depth
            ),
            tests_only=tests_only,
        )

    def preview(self, path: str) -> Listed[str]:
        return FrozenList(
            change_line(change)
            for change in self.librarian.diff(self._path(path))
        )


def build_server(
    librarian: Application,
    *,
    fallback: Committer | None,
    worktree: Callable[[Path], Application | None],
) -> MCPServer:
    server = MCPServer("librarian")
    tools = Tools(librarian=librarian, fallback=fallback, worktree=worktree)
    server.add_tool(tools.claim, description=CLAIM)
    server.add_tool(tools.renew, description=RENEW)
    server.add_tool(tools.release, description=RELEASE)
    server.add_tool(tools.who_owns, description=WHO_OWNS)
    server.add_tool(tools.my_holds, description=MY_HOLDS)
    server.add_tool(tools.notices, description=NOTICES)
    server.add_tool(tools.symbols, description=SYMBOLS)
    server.add_tool(tools.dependents, description=DEPENDENTS)
    server.add_tool(tools.dependencies, description=DEPENDENCIES)
    server.add_tool(tools.impact, description=IMPACT)
    server.add_tool(tools.preview, description=PREVIEW)
    return server
