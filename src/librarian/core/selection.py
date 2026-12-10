from dataclasses import dataclass
from itertools import accumulate, chain, islice, takewhile
from typing import Final, NewType, final
lazy from collections.abc import Mapping, Sequence

from ordered.types import FrozenList, FrozenOrderedDict, FrozenOrderedSet
lazy from ordered.types import OrderedSet

from librarian.core.grouping import group
from librarian.core.tree import (
    ROOT,
    Directory,
    File,
    FileTree,
    Language,
    RepoPath,
    Role,
    Segment,
    language_of,
    parse_path,
)

Suffix = NewType("Suffix", str)
Prefix = NewType("Prefix", str)

NO_LINKS: Final = FrozenOrderedSet[RepoPath]()
PACKAGE_INIT: Final = Segment("__init__.py")
CONFTEST: Final = Segment("conftest.py")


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
class Named:
    of: Selection
    name: Segment


@final
@dataclass(frozen=True, slots=True)
class Suffixed:
    of: Selection
    suffix: Suffix


@final
@dataclass(frozen=True, slots=True)
class Prefixed:
    of: Selection
    prefix: Prefix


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
    Under
    | Exactly
    | OfLanguage
    | OfRole
    | Named
    | Suffixed
    | Prefixed
    | Imports
    | ImportedBy
    | Union
    | Minus
)


@final
@dataclass(frozen=True, slots=True, order=True)
class FileImport:
    path: str
    target: str


@final
@dataclass(frozen=True, slots=True)
class ImportGraph:
    imports: FrozenOrderedDict[RepoPath, FrozenOrderedSet[RepoPath]]
    importers: FrozenOrderedDict[RepoPath, FrozenOrderedSet[RepoPath]]


def _edge(use: FileImport) -> tuple[RepoPath, RepoPath] | None:
    match (parse_path(use.path), parse_path(use.target)):
        case (RepoPath() as path, RepoPath() as target):
            return path, target
        case _:
            return None


def _tracked(tree: FileTree, path: RepoPath) -> bool:
    return isinstance(tree.file(path), File)


def package_inits(target: RepoPath, tree: FileTree) -> FrozenList[RepoPath]:
    match target.parts:
        case [*directories, _] if language_of(target) is Language.PYTHON:
            enclosing = islice(
                accumulate(directories, RepoPath.child, initial=ROOT), 1, None
            )
            inits = (directory.child(PACKAGE_INIT) for directory in enclosing)
            return FrozenList(
                takewhile(
                    lambda path: _tracked(tree, path),
                    reversed(FrozenList(inits)),
                )
            )
        case _:
            return FrozenList()


def _with_packages(
    edge: tuple[RepoPath, RepoPath], tree: FileTree
) -> FrozenList[tuple[RepoPath, RepoPath]]:
    path, target = edge
    inits = (init for init in package_inits(target, tree) if init != path)
    return FrozenList((path, imported) for imported in (target, *inits))


def conftests(file: File, tree: FileTree) -> FrozenList[RepoPath]:
    match file:
        case File(
            path=RepoPath(parts=[*directories, _]),
            language=Language.PYTHON,
            role=Role.TEST,
        ):
            enclosing = accumulate(directories, RepoPath.child, initial=ROOT)
            found = (directory.child(CONFTEST) for directory in enclosing)
            return FrozenList(
                path
                for path in found
                if path != file.path and _tracked(tree, path)
            )
        case _:
            return FrozenList()


def _with_conftests(tree: FileTree) -> FrozenList[tuple[RepoPath, RepoPath]]:
    return FrozenList(
        (node.path, conftest)
        for node in tree.nodes.values()
        if isinstance(node, File)
        for conftest in conftests(node, tree)
    )


def _with_own_packages(tree: FileTree) -> FrozenList[tuple[RepoPath, RepoPath]]:
    return FrozenList(
        (node.path, init)
        for node in tree.nodes.values()
        if isinstance(node, File)
        for init in package_inits(node.path, tree)
        if init != node.path
    )


def import_graph(imports: Sequence[FileImport], tree: FileTree) -> ImportGraph:
    edges = FrozenList(
        FrozenOrderedSet(
            chain(
                chain.from_iterable(
                    _with_packages(edge, tree)
                    for use in imports
                    if (edge := _edge(use)) is not None
                ),
                _with_conftests(tree),
                _with_own_packages(tree),
            )
        )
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


def _named(selection: Named | Suffixed | Prefixed, name: Segment) -> bool:
    match selection:
        case Named(name=wanted):
            return name == wanted
        case Suffixed(suffix=suffix):
            return name.endswith(suffix)
        case _:
            return name.startswith(selection.prefix)


def _kept(
    selection: OfLanguage | OfRole | Named | Suffixed | Prefixed, file: File
) -> bool:
    match (selection, file.path.parts):
        case (OfLanguage(language=language), _):
            return file.language is language
        case (OfRole(role=role), _):
            return file.role is role
        case (Named() | Suffixed() | Prefixed() as named, [*_, name]):
            return _named(named, name)
        case _:
            return False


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
        case OfLanguage() | OfRole() | Named() | Suffixed() | Prefixed():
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
