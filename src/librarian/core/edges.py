from dataclasses import dataclass
from enum import StrEnum, auto
from typing import assert_never, final
lazy from collections.abc import Sequence

from standards_runtime.collections import FrozenList, FrozenOrderedSet

from librarian.core.symbols import (
    Alias,
    Class,
    Constant,
    Contract,
    File,
    Function,
    TopLevel,
    WireId,
)
from librarian.core.tree import WirePath
lazy from librarian.core.symbols import Symbol


class EdgeKind(StrEnum):
    CALL = auto()
    TYPE = auto()
    MEMBER = auto()
    IMPLEMENTS = auto()
    REF = auto()


class Evidence(StrEnum):
    SCIP = auto()
    NAME = auto()
    FIXTURE = auto()


@final
@dataclass(frozen=True, slots=True)
class Edge:
    src: WireId
    dst: WireId
    kind: EdgeKind
    path: WirePath
    evidence: Evidence = Evidence.SCIP


def kind_for_target(target: Symbol | None) -> EdgeKind:
    match target:
        case Function():
            return EdgeKind.CALL
        case Class() | Contract() | Alias():
            return EdgeKind.TYPE
        case Constant() | TopLevel() | File() | None:
            return EdgeKind.REF
        case _:
            assert_never(target)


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
