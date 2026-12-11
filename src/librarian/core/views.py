from typing import NotRequired, TypedDict
lazy from collections.abc import Sequence

from standards_runtime.collections import FrozenList

from librarian.core.claims import describe, target_id
from librarian.core.edges import Edge, Evidence
from librarian.core.graph import nearest_first
from librarian.core.symbols import declarations, kind_of
lazy from librarian.core.claims import ClaimResult, Held
lazy from librarian.core.graph import Impact
lazy from librarian.core.symbols import Symbol
lazy from librarian.core.wire import Listed


class WriteView(TypedDict, closed=True):
    symbol: str
    aspect: str


class HoldView(TypedDict, closed=True):
    id: int
    agent: str
    writes: Listed[WriteView]
    reads: Listed[str]
    intent: str
    base: str | None
    expires_at: float


class ClaimView(TypedDict, closed=True):
    ok: bool
    granted: Listed[HoldView]
    conflicts: Listed[str]
    error: str | None
    tests: Listed[str]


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


class Hop(TypedDict, closed=True):
    symbol: str
    hops: int


class ImpactView(TypedDict, closed=True):
    affected: NotRequired[Listed[Hop]]
    tests: Listed[str]


def hold_views(holds: Sequence[Held]) -> Listed[HoldView]:
    return FrozenList(
        HoldView(
            id=held.id,
            agent=held.agent,
            writes=FrozenList(
                WriteView(
                    symbol=str(target_id(edit.target)), aspect=edit.aspect.value
                )
                for edit in held.terms.edits
            ),
            reads=FrozenList(
                str(target_id(target)) for target in held.terms.reads
            ),
            intent=held.terms.intent,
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


def edge_views(edges: Sequence[Edge]) -> Listed[EdgeView]:
    return FrozenList(
        EdgeView(
            src=str(edge.src),
            dst=str(edge.dst),
            kind=edge.kind.value,
            exact=edge.evidence is Evidence.SCIP,
        )
        for edge in edges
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
