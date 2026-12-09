from dataclasses import dataclass
from enum import StrEnum, auto
from typing import Final, assert_never, final
lazy from collections.abc import Sequence

from ordered.types import FrozenList, FrozenOrderedDict, FrozenOrderedSet

from librarian.core.symbols import SymbolKind


class EdgeKind(StrEnum):
    CALL = auto()
    TYPE = auto()
    MEMBER = auto()
    IMPORT = auto()
    IMPLEMENTS = auto()
    REF = auto()

    @property
    def phrase(self) -> str:
        match self:
            case EdgeKind.CALL:
                return "calls it"
            case EdgeKind.TYPE:
                return "uses its type"
            case EdgeKind.MEMBER:
                return "uses its fields"
            case EdgeKind.IMPORT:
                return "imports it"
            case EdgeKind.IMPLEMENTS:
                return "implements it"
            case EdgeKind.REF:
                return "refers to it"
            case _:
                assert_never(self)


class Evidence(StrEnum):
    SCIP = auto()
    NAME = auto()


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
    src: str
    dst: str
    kind: EdgeKind
    path: str
    evidence: Evidence = Evidence.SCIP


def kind_for_target(target: SymbolKind | None) -> EdgeKind:
    return TARGET_KINDS.get(target, EdgeKind.REF)


def parse_kinds(value: str | None) -> FrozenList[EdgeKind] | None:
    return (
        FrozenList(EdgeKind(kind) for kind in value.split(","))
        if value is not None
        else None
    )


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
