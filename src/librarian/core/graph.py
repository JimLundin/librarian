import re
from dataclasses import dataclass
from itertools import chain
lazy from collections.abc import Mapping, Sequence

from ordered.types import FrozenList, FrozenOrderedDict, FrozenOrderedSet

from librarian.core.edges import (
    Edge,
    EdgeKind,
    Evidence,
    kind_for_target,
    of_kinds,
)
from librarian.core.symbols import SymbolKind, path_of

NO_INDEX = "none"
TEST_PATH = re.compile(
    r"(^|/)(tests?|__tests__|spec|specs)/|(^|/)(test_[^/]*\.py|[^/]*_test\.(py|go|rs)|[^/]*\.(test|spec)\.[cm]?[jt]sx?)$"
)
TEST_PREFIXES = ("test_", "Test")
TEST_MODULES = FrozenOrderedSet(("tests", "test"))


@dataclass(frozen=True, slots=True)
class NameUse:
    src: str
    path: str


@dataclass(frozen=True, slots=True)
class NamedTarget:
    id: str
    kind: SymbolKind


@dataclass(frozen=True, slots=True)
class Walk:
    reached: FrozenOrderedDict[str, int]
    seen: FrozenOrderedSet[str]
    frontier: FrozenList[str]
    distance: int


@dataclass(frozen=True, slots=True)
class GraphStats:
    files: int
    symbols: int
    exact_symbols: int
    scip_edges: int


def edges_to(
    symbol_id: str,
    scip: Sequence[Edge],
    names: Sequence[NameUse],
    target: SymbolKind | None,
    kinds: Sequence[EdgeKind] | None,
) -> FrozenList[Edge]:
    kind = kind_for_target(target)
    by_name = (
        Edge(use.src, symbol_id, kind, use.path, Evidence.NAME)
        for use in names
        if use.src != symbol_id
    )
    first = FrozenOrderedDict(
        ((edge.src, edge.kind), edge)
        for edge in reversed(FrozenList(chain(scip, by_name)))
    )
    return of_kinds(FrozenList(first.values()), kinds)


def edges_from_names(
    symbol_id: str,
    targets: Sequence[NamedTarget],
    kinds: Sequence[EdgeKind] | None,
) -> FrozenList[Edge]:
    return of_kinds(
        FrozenList(
            Edge(
                symbol_id,
                target.id,
                kind_for_target(target.kind),
                path_of(symbol_id),
                Evidence.NAME,
            )
            for target in targets
            if target.id != symbol_id
        ),
        kinds,
    )


def start_walk(seeds: Sequence[str], depth: int | None) -> Walk:
    start = FrozenOrderedSet(seeds)
    frontier = start if depth is None or depth > 0 else FrozenOrderedSet()
    return Walk(FrozenOrderedDict(), start, FrozenList(frontier), 0)


def step(
    walk: Walk, uses: Mapping[str, Sequence[Edge]], depth: int | None
) -> Walk:
    new = FrozenOrderedSet(
        edge.src
        for sid in walk.frontier
        for edge in uses.get(sid, ())
        if edge.src not in walk.seen
    )
    distance = walk.distance + 1
    expand = depth is None or distance < depth
    return Walk(
        walk.reached | FrozenOrderedDict((sid, distance) for sid in new),
        walk.seen | new,
        FrozenList(new if expand else ()),
        distance,
    )


def is_test(symbol_id: str) -> bool:
    path, _, qualname = symbol_id.partition("::")
    *scopes, name = qualname.split(".")
    return bool(
        TEST_PATH.search(path)
        or name.startswith(TEST_PREFIXES)
        or any(scope in TEST_MODULES for scope in scopes)
    )


def affected_tests(kinds: Mapping[str, SymbolKind]) -> FrozenList[str]:
    return FrozenList(
        sid
        for sid, kind in sorted(kinds.items())
        if kind is SymbolKind.FUNCTION and is_test(sid)
    )
