import operator
from typing import NotRequired, TypedDict
lazy from collections.abc import Sequence

from ordered.types import FrozenList

from librarian.core.edges import Edge, Evidence
from librarian.core.leases import ClaimResult, Lease, Mode
from librarian.core.symbols import DECLARATIONS, Symbol
lazy from librarian.core.graph import Impact
lazy from librarian.core.wire import Listed


class LeaseView(TypedDict, closed=True):
    id: int
    agent: str
    symbol: str
    mode: str
    intent: str
    base_commit: str | None
    expires_at: float


class ClaimView(TypedDict, closed=True):
    ok: bool
    granted: Listed[LeaseView]
    conflicts: Listed[str]
    error: str | None


class Renewed(TypedDict, closed=True):
    renewed: int


class Released(TypedDict, closed=True):
    released: int


class SymbolView(TypedDict, closed=True):
    id: str
    kind: str
    lines: tuple[int, int]


class EdgeView(TypedDict, closed=True):
    src: str
    dst: str
    kind: str
    exact: bool


class ReadSuggestion(TypedDict, closed=True):
    symbol: str
    mode: str


class Hop(TypedDict, closed=True):
    symbol: str
    hops: int


class ImpactView(TypedDict, closed=True):
    affected: NotRequired[Listed[Hop]]
    tests: Listed[str]


def lease_views(leases: Sequence[Lease]) -> Listed[LeaseView]:
    return FrozenList(
        LeaseView(
            id=lease.id,
            agent=lease.agent,
            symbol=lease.symbol_id,
            mode=lease.mode.value,
            intent=lease.intent,
            base_commit=lease.base_commit,
            expires_at=lease.expires_at,
        )
        for lease in leases
    )


def claim_view(result: ClaimResult) -> ClaimView:
    return ClaimView(
        ok=result.ok,
        granted=lease_views(result.granted),
        conflicts=FrozenList(str(conflict) for conflict in result.conflicts),
        error=result.error,
    )


def symbol_views(symbols: Sequence[Symbol]) -> Listed[SymbolView]:
    return FrozenList(
        SymbolView(
            id=symbol.id,
            kind=symbol.kind.value,
            lines=(symbol.start.line, symbol.end.line),
        )
        for symbol in symbols
        if symbol.kind in DECLARATIONS
    )


def edge_views(edges: Sequence[Edge]) -> Listed[EdgeView]:
    return FrozenList(
        EdgeView(
            src=edge.src,
            dst=edge.dst,
            kind=edge.kind.value,
            exact=edge.evidence is Evidence.SCIP,
        )
        for edge in edges
    )


def read_suggestions(symbols: Sequence[str]) -> Listed[ReadSuggestion]:
    return FrozenList(
        ReadSuggestion(symbol=symbol, mode=Mode.READ.value)
        for symbol in symbols
    )


def impact_view(impact: Impact, *, tests_only: bool) -> ImpactView:
    if tests_only:
        return ImpactView(tests=impact.tests)
    return ImpactView(
        affected=FrozenList(
            Hop(symbol=sid, hops=hops)
            for sid, hops in sorted(
                impact.reach.items(), key=operator.itemgetter(1, 0)
            )
        ),
        tests=impact.tests,
    )
