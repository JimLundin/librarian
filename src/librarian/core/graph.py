import re
from dataclasses import dataclass
from itertools import chain
from typing import Final, final
lazy from collections.abc import Mapping, Sequence

from ordered.types import FrozenList, FrozenOrderedDict, FrozenOrderedSet

from librarian.core.edges import (
    Edge,
    EdgeKind,
    Evidence,
    kind_for_target,
    of_kinds,
)
from librarian.core.selection import FileImport
from librarian.core.symbols import SymbolId, SymbolKind, WireId
from librarian.core.tree import WirePath

NO_INDEX: Final = "none"
TEST_PATH: Final = re.compile(
    r"(^|/)(tests?|__tests__|spec|specs)/|(^|/)(test_[^/]*\.py|[^/]*_test\.(py|go|rs)|[^/]*\.(test|spec)\.[cm]?[jt]sx?)$"
)
TEST_PREFIXES: Final = ("test_", "Test")
TEST_MODULES: Final = FrozenOrderedSet(("tests", "test"))


@final
@dataclass(frozen=True, slots=True)
class NameUse:
    src: WireId
    path: WirePath


@final
@dataclass(frozen=True, slots=True)
class NamedTarget:
    id: WireId
    kind: SymbolKind


@final
@dataclass(frozen=True, slots=True)
class NameLink:
    src: WireId
    id: WireId
    kind: SymbolKind


@final
@dataclass(frozen=True, slots=True)
class SymbolImport:
    path: WirePath
    target: WireId


@final
@dataclass(frozen=True, slots=True)
class Walk:
    reached: FrozenOrderedDict[SymbolId, int]
    seen: FrozenOrderedSet[SymbolId]
    frontier: FrozenList[SymbolId]
    distance: int


@final
@dataclass(frozen=True, slots=True)
class Impact:
    reach: FrozenOrderedDict[SymbolId, int]
    tests: FrozenList[SymbolId]


def edges_to(
    symbol_id: SymbolId,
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


def name_edges(links: Sequence[NameLink]) -> FrozenList[Edge]:
    return FrozenList(
        Edge(
            link.src,
            link.id,
            kind_for_target(link.kind),
            link.src.path,
            Evidence.NAME,
        )
        for link in links
        if link.id != link.src
    )


def edges_from_names(
    symbol_id: SymbolId,
    targets: Sequence[NamedTarget],
    kinds: Sequence[EdgeKind] | None,
) -> FrozenList[Edge]:
    return of_kinds(
        name_edges(
            FrozenList(
                NameLink(symbol_id, target.id, target.kind)
                for target in targets
            )
        ),
        kinds,
    )


def start_walk(seeds: Sequence[SymbolId], depth: int | None) -> Walk:
    start = FrozenOrderedSet(seeds)
    frontier = start if depth is None or depth > 0 else FrozenOrderedSet()
    return Walk(FrozenOrderedDict(), start, FrozenList(frontier), 0)


def step(
    walk: Walk, uses: Mapping[SymbolId, Sequence[Edge]], depth: int | None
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


def _scopes(symbol_id: SymbolId) -> FrozenList[str]:
    match symbol_id.qualname.parts:
        case [*scopes, _]:
            return FrozenList(scopes)
        case _:
            return FrozenList()


def is_test(symbol_id: SymbolId) -> bool:
    return bool(
        TEST_PATH.search(str(symbol_id.path))
        or symbol_id.name.startswith(TEST_PREFIXES)
        or any(scope in TEST_MODULES for scope in _scopes(symbol_id))
    )


def reads_to_claim(
    symbols: Sequence[SymbolId],
    dependencies: Sequence[Edge],
    held: Sequence[SymbolId],
) -> FrozenList[SymbolId]:
    skip = FrozenOrderedSet((*held, *symbols))
    return FrozenList(
        dst
        for dst in sorted(FrozenOrderedSet(edge.dst for edge in dependencies))
        if dst not in skip
    )


def affected_tests(
    kinds: Mapping[SymbolId, SymbolKind],
) -> FrozenList[SymbolId]:
    return FrozenList(
        sid
        for sid, kind in sorted(kinds.items())
        if kind is SymbolKind.FUNCTION and is_test(sid)
    )


def _distance_first(hop: tuple[SymbolId, int]) -> tuple[int, SymbolId]:
    symbol, distance = hop
    return distance, symbol


def nearest_first(
    reach: Mapping[SymbolId, int],
) -> FrozenList[tuple[SymbolId, int]]:
    return FrozenList(sorted(reach.items(), key=_distance_first))


def _file_import(use: SymbolImport) -> FileImport:
    return FileImport(str(use.path), str(use.target.path))


def file_imports(
    scip: Sequence[SymbolImport],
    names: Sequence[SymbolImport],
    reach: Mapping[str, FrozenOrderedSet[str]],
) -> FrozenList[FileImport]:
    found = (_file_import(use) for use in names)
    imported = (
        use
        for use in found
        if use.target == use.path
        or use.target in reach.get(use.path, FrozenOrderedSet[str]())
    )
    resolved = (
        FileImport(path, target)
        for path, targets in reach.items()
        for target in targets
        if target != path
    )
    return FrozenList(
        sorted(
            FrozenOrderedSet((
                *(_file_import(use) for use in scip),
                *imported,
                *resolved,
            ))
        )
    )
