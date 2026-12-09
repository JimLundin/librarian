from dataclasses import dataclass
from typing import Final, final
lazy from collections.abc import Mapping, Sequence

from ordered.types import FrozenList, FrozenOrderedDict, FrozenOrderedSet
lazy from ordered.types import OrderedSet

from librarian.core.grouping import group
from librarian.core.symbols import path_of
from librarian.core.tree import (
    Directory,
    File,
    FileTree,
    Language,
    RepoPath,
    Role,
    parse_path,
)
lazy from librarian.core.graph import FileImport

NO_LINKS: Final = FrozenOrderedSet[RepoPath]()


@final
@dataclass(frozen=True, slots=True)
class Under:
    directory: Directory


@final
@dataclass(frozen=True, slots=True)
class Exactly:
    file: File


@final
@dataclass(frozen=True, slots=True)
class OfLanguage:
    of: Selection
    language: Language


@final
@dataclass(frozen=True, slots=True)
class OfRole:
    of: Selection
    role: Role


@final
@dataclass(frozen=True, slots=True)
class Imports:
    of: Selection
    within: Selection


@final
@dataclass(frozen=True, slots=True)
class ImportedBy:
    of: Selection
    within: Selection


@final
@dataclass(frozen=True, slots=True)
class Union:
    parts: FrozenList[Selection]


@final
@dataclass(frozen=True, slots=True)
class Minus:
    base: Selection
    without: Selection


type Selection = (
    Under | Exactly | OfLanguage | OfRole | Imports | ImportedBy | Union | Minus
)


@final
@dataclass(frozen=True, slots=True)
class ImportGraph:
    imports: FrozenOrderedDict[RepoPath, FrozenOrderedSet[RepoPath]]
    importers: FrozenOrderedDict[RepoPath, FrozenOrderedSet[RepoPath]]


def _edge(use: FileImport) -> tuple[RepoPath, RepoPath] | None:
    match (parse_path(use.path), parse_path(path_of(use.target))):
        case (RepoPath() as path, RepoPath() as target):
            return path, target
        case _:
            return None


def import_graph(imports: Sequence[FileImport]) -> ImportGraph:
    edges = FrozenList(
        edge for use in imports if (edge := _edge(use)) is not None
    )
    return ImportGraph(
        group(edges),
        group(FrozenList((target, path) for path, target in edges)),
    )


def _files(node: Directory | File) -> FrozenList[File]:
    match node:
        case Directory(children=children):
            return FrozenList(
                found for child in children for found in _files(child)
            )
        case _:
            return FrozenList((node,))


def _walk(
    seen: OrderedSet[File],
    frontier: Sequence[File],
    allowed: Mapping[RepoPath, File],
    links: Mapping[RepoPath, FrozenOrderedSet[RepoPath]],
) -> FrozenOrderedSet[File]:
    new = FrozenOrderedSet(
        found
        for file in frontier
        for linked in links.get(file.path, NO_LINKS)
        if (found := allowed.get(linked)) is not None and found not in seen
    )
    if not new:
        return FrozenOrderedSet(seen)
    return _walk(seen | new, FrozenList(new), allowed, links)


def _reach(
    seeds: Sequence[File],
    within: Sequence[File],
    links: Mapping[RepoPath, FrozenOrderedSet[RepoPath]],
) -> FrozenOrderedSet[File]:
    allowed = FrozenOrderedDict((file.path, file) for file in within)
    return _walk(FrozenOrderedSet[File](), seeds, allowed, links)


def _leaf(selection: Under | Exactly) -> FrozenOrderedSet[File]:
    match selection:
        case Under(directory=directory):
            return FrozenOrderedSet(_files(directory))
        case _:
            return FrozenOrderedSet((selection.file,))


def _kept(selection: OfLanguage | OfRole, file: File) -> bool:
    match selection:
        case OfLanguage(language=language):
            return file.language is language
        case _:
            return file.role is selection.role


def _links(
    selection: Imports | ImportedBy, graph: ImportGraph
) -> FrozenOrderedDict[RepoPath, FrozenOrderedSet[RepoPath]]:
    match selection:
        case Imports():
            return graph.imports
        case _:
            return graph.importers


def _select(selection: Selection, graph: ImportGraph) -> FrozenOrderedSet[File]:
    match selection:
        case Under() | Exactly():
            return _leaf(selection)
        case OfLanguage() | OfRole():
            return FrozenOrderedSet(
                file
                for file in _select(selection.of, graph)
                if _kept(selection, file)
            )
        case Imports() | ImportedBy():
            return _reach(
                FrozenList(_select(selection.of, graph)),
                FrozenList(_select(selection.within, graph)),
                _links(selection, graph),
            )
        case Union(parts=parts):
            return FrozenOrderedSet(
                file for part in parts for file in _select(part, graph)
            )
        case _:
            return _select(selection.base, graph) - _select(
                selection.without, graph
            )


def select(
    selection: Selection, tree: FileTree, graph: ImportGraph
) -> FrozenOrderedSet[File]:
    found = _select(selection, graph)
    return FrozenOrderedSet(
        node
        for node in tree.nodes.values()
        if isinstance(node, File) and node in found
    )
