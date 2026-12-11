from typing import TypedDict
lazy from collections.abc import Sequence

from standards_runtime.collections import FrozenList

from librarian.core.edges import Edge, Evidence


class EdgeView(TypedDict, closed=True):
    src: str
    dst: str
    kind: str
    exact: bool


class Hop(TypedDict, closed=True):
    symbol: str
    hops: int


def edge_views(edges: Sequence[Edge]) -> FrozenList[EdgeView]:
    return FrozenList(
        EdgeView(
            src=str(edge.src),
            dst=str(edge.dst),
            kind=edge.kind.value,
            exact=edge.evidence is Evidence.SCIP,
        )
        for edge in edges
    )
