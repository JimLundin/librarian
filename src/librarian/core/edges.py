from dataclasses import dataclass
from enum import StrEnum, auto
from typing import Final, final
lazy from collections.abc import Sequence

from ordered.types import FrozenList, FrozenOrderedDict, FrozenOrderedSet

from librarian.core.symbols import SymbolKind, WireId
from librarian.core.tree import WirePath


class EdgeKind(StrEnum):
    CALL = auto()
    TYPE = auto()
    MEMBER = auto()
    IMPORT = auto()
    IMPLEMENTS = auto()
    REF = auto()


class Evidence(StrEnum):
    SCIP = auto()
    NAME = auto()
    FIXTURE = auto()


CONTRACT_KINDS: Final = FrozenList(
    kind for kind in EdgeKind if kind is not EdgeKind.IMPORT
)


TARGET_KINDS: Final = FrozenOrderedDict[SymbolKind | None, EdgeKind]({
    SymbolKind.FUNCTION: EdgeKind.CALL,
    SymbolKind.CLASS: EdgeKind.TYPE,
    SymbolKind.CONTRACT: EdgeKind.TYPE,
})


@final
@dataclass(frozen=True, slots=True)
class Edge:
    src: WireId
    dst: WireId
    kind: EdgeKind
    path: WirePath
    evidence: Evidence = Evidence.SCIP


def kind_for_target(target: SymbolKind | None) -> EdgeKind:
    return TARGET_KINDS.get(target, EdgeKind.REF)


def of_kinds(
    edges: Sequence[Edge], kinds: Sequence[EdgeKind] | None
) -> FrozenList[Edge]:
    wanted = FrozenOrderedSet(kinds) if kinds is not None else None
    return FrozenList(
        sorted(
            (edge for edge in edges if wanted is None or edge.kind in wanted),
            key=lambda edge: (edge.src, edge.dst, edge.kind),
        )
    )
