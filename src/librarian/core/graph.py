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
from librarian.core.grouping import group
from librarian.core.symbols import SymbolKind, module_id, path_of

NO_INDEX: Final = "none"
TEST_PATH: Final = re.compile(
    r"(^|/)(tests?|__tests__|spec|specs)/|(^|/)(test_[^/]*\.py|[^/]*_test\.(py|go|rs)|[^/]*\.(test|spec)\.[cm]?[jt]sx?)$"
)
TEST_PREFIXES: Final = ("test_", "Test")
TEST_MODULES: Final = FrozenOrderedSet(("tests", "test"))


@final
@dataclass(frozen=True, slots=True)
class NameUse:
    src: str
    path: str


@final
@dataclass(frozen=True, slots=True)
class NamedTarget:
    id: str
    kind: SymbolKind


@final
@dataclass(frozen=True, slots=True, order=True)
class FileImport:
    path: str
    target: str


@final
@dataclass(frozen=True, slots=True)
class Walk:
    reached: FrozenOrderedDict[str, int]
    seen: FrozenOrderedSet[str]
    frontier: FrozenList[str]
    distance: int


@final
@dataclass(frozen=True, slots=True)
class Impact:
    reach: FrozenOrderedDict[str, int]
    tests: FrozenList[str]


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


def reads_to_claim(
    symbols: Sequence[str], dependencies: Sequence[Edge], held: Sequence[str]
) -> FrozenList[str]:
    skip = FrozenOrderedSet((*held, *symbols))
    return FrozenList(
        dst
        for dst in sorted(FrozenOrderedSet(edge.dst for edge in dependencies))
        if dst not in skip
    )


def affected_tests(kinds: Mapping[str, SymbolKind]) -> FrozenList[str]:
    return FrozenList(
        sid
        for sid, kind in sorted(kinds.items())
        if kind is SymbolKind.FUNCTION and is_test(sid)
    )


def _distance_first(hop: tuple[str, int]) -> tuple[int, str]:
    symbol, distance = hop
    return distance, symbol


def nearest_first(reach: Mapping[str, int]) -> FrozenList[tuple[str, int]]:
    return FrozenList(sorted(reach.items(), key=_distance_first))


def _reach(
    seeds: Sequence[str], links: Mapping[str, FrozenOrderedSet[str]]
) -> FrozenOrderedSet[str]:
    seen = FrozenOrderedSet(seeds)
    frontier = FrozenList(seen)
    while frontier:
        new = FrozenOrderedSet(
            linked
            for path in frontier
            for linked in links.get(path, FrozenOrderedSet[str]())
            if linked not in seen
        )
        seen |= new
        frontier = FrozenList(new)
    return seen


def _tests_reaching(
    closure: Sequence[str], pairs: Sequence[tuple[str, str]]
) -> FrozenOrderedSet[str]:
    importers = group(FrozenList((imported, path) for path, imported in pairs))
    return FrozenOrderedSet(
        path for path in _reach(closure, importers) if is_test(module_id(path))
    )


def file_imports(
    scip: Sequence[FileImport],
    names: Sequence[FileImport],
    reach: Mapping[str, FrozenOrderedSet[str]],
) -> FrozenList[FileImport]:
    imported = (
        use
        for use in names
        if path_of(use.target) == use.path
        or path_of(use.target) in reach.get(use.path, FrozenOrderedSet[str]())
    )
    return FrozenList(sorted(FrozenOrderedSet((*scip, *imported))))


def import_closure(
    files: Sequence[str], imports: Sequence[FileImport], *, tests: bool
) -> FrozenList[str]:
    pairs = FrozenList((use.path, path_of(use.target)) for use in imports)
    closure = _reach(files, group(pairs))
    reaching = (
        _tests_reaching(FrozenList(closure), pairs)
        if tests
        else FrozenOrderedSet[str]()
    )
    return FrozenList(sorted(closure | reaching))
