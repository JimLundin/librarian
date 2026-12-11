from dataclasses import replace
from itertools import chain
from typing import final
lazy from collections.abc import Container

from std.collections import FrozenList, FrozenOrderedDict, FrozenOrderedSet
from std.record import record

from librarian.core.edges import Evidence
from librarian.core.grouping import regrouped
from librarian.core.lockfiles import third_party_paths
from librarian.core.selection import ImportGraph, import_edges
from librarian.core.tree import File, InvalidPath, parse_paths
lazy from librarian.core.edges import Edge
lazy from librarian.core.keys import KeySession
lazy from librarian.core.selection import Graph, ImportRows
lazy from librarian.core.symbols import Symbol
lazy from librarian.core.tree import FileTree, RepoPath


@final
@record
class Synced:
    index: str | None
    files: FrozenOrderedDict[str, str]


@final
@record
class Rebuild:
    pass


@final
@record
class Since:
    session: KeySession
    changed: FrozenOrderedSet[RepoPath]


@final
@record
class ChangedRows:
    paths: FrozenOrderedSet[RepoPath]
    imports: ImportRows
    symbols: FrozenList[Symbol]
    touching: FrozenList[Edge]
    fixtures: FrozenList[Edge]


def resync_paths(
    before: Synced, *, after: Synced
) -> FrozenOrderedSet[RepoPath] | Rebuild:
    if before.index != after.index or before.files.keys() != after.files.keys():
        return Rebuild()
    changed = FrozenList(
        path
        for path, digest in after.files.items()
        if before.files.get(path) != digest
    )
    match parse_paths(changed):
        case InvalidPath():
            return Rebuild()
        case paths:
            return FrozenOrderedSet(paths)


def _files(rows: ChangedRows, *, graph: Graph, tree: FileTree) -> ImportGraph:
    changed = FrozenList(
        file for path in rows.paths if isinstance(file := tree.file(path), File)
    )
    edges = import_edges(rows.imports.files, tree=tree, files=changed)
    old = FrozenList(
        (path, target)
        for path in rows.paths
        for target in graph.files.imports.get(path, ())
    )
    return ImportGraph(
        imports=regrouped(graph.files.imports, removed=old, added=edges),
        importers=regrouped(
            graph.files.importers,
            removed=FrozenList((target, path) for path, target in old),
            added=FrozenList((target, path) for path, target in edges),
        ),
    )


def _stale_edges(
    graph: Graph, *, paths: Container[RepoPath]
) -> FrozenList[Edge]:
    return FrozenList(
        chain(
            (
                edge
                for key, edges in graph.uses.items()
                if key.path in paths
                for edge in edges
            ),
            (
                edge
                for key, edges in graph.users.items()
                if key.path in paths
                for edge in edges
            ),
            (
                edge
                for edges in graph.uses.values()
                for edge in edges
                if edge.evidence is Evidence.FIXTURE
            ),
        )
    )


def resynced(graph: Graph, *, rows: ChangedRows, tree: FileTree) -> Graph:
    stale = _stale_edges(graph, paths=rows.paths)
    third_party = graph.configs.third_party
    edges = FrozenList(chain(rows.touching, rows.fixtures))
    defines = regrouped(
        graph.defines,
        removed=FrozenList(
            (path, symbol)
            for path in rows.paths
            for symbol in graph.defines.get(path, ())
        ),
        added=FrozenList((symbol.id.path, symbol) for symbol in rows.symbols),
    )
    return replace(
        graph,
        files=_files(rows, graph=graph, tree=tree),
        configs=replace(
            graph.configs,
            third_party=replace(
                third_party,
                imports=FrozenOrderedDict(
                    chain(
                        (
                            (path, parties)
                            for path, parties in third_party.imports.items()
                            if path not in rows.paths
                        ),
                        third_party_paths(rows.imports.third_party).items(),
                    )
                ),
            ),
        ),
        symbols=FrozenOrderedSet(chain.from_iterable(defines.values())),
        defines=defines,
        uses=regrouped(
            graph.uses,
            removed=FrozenList((edge.src, edge) for edge in stale),
            added=FrozenList((edge.src, edge) for edge in edges),
        ),
        users=regrouped(
            graph.users,
            removed=FrozenList((edge.dst, edge) for edge in stale),
            added=FrozenList((edge.dst, edge) for edge in edges),
        ),
    )
