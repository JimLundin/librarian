from itertools import accumulate, chain, islice, takewhile
from typing import Final, final
lazy from collections.abc import (
    Callable,
    Container,
    Iterable,
    Mapping,
    Sequence,
)

from std.collections import FrozenList, FrozenOrderedDict, FrozenOrderedSet
from std.record import record
lazy from std.collections import OrderedSet

from librarian.core.edges import ALL_KINDS
from librarian.core.globs import globbed
from librarian.core.grouping import group
from librarian.core.lockfiles import NO_THIRD_PARTY, locked_keys
from librarian.core.packages import (
    NO_NAMES,
    NO_PACKAGES,
    PackageGraph,
    PackageName,
    owners,
)
from librarian.core.settings import NO_SETTINGS, Named, Setting
from librarian.core.tree import (
    ROOT,
    SEPARATOR,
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
lazy from librarian.core.digests import Digest
lazy from librarian.core.edges import Edge, EdgeKind
lazy from librarian.core.imports import ThirdParty
lazy from librarian.core.lockfiles import ThirdPartyGraph
lazy from librarian.core.settings import KeyPath, SettingDigests
lazy from librarian.core.symbols import Symbol, SymbolId

NO_LINKS: Final = FrozenOrderedSet[RepoPath]()
PACKAGE_INIT: Final = Segment("__init__.py")
CONFTEST: Final = Segment("conftest.py")


@final
@record
class Under:
    directory: Directory


@final
@record
class Exactly:
    file: File


@final
@record
class OfLanguage:
    of: Selection
    language: Language


@final
@record
class OfRole:
    of: Selection
    role: Role


@final
@record
class Imports:
    of: Selection
    within: Selection


@final
@record
class ImportedBy:
    of: Selection
    within: Selection


@final
@record
class One:
    symbol: Symbol


@final
@record
class Defines:
    of: Selection


def all_symbols(tree: FileTree) -> Defines:
    return Defines(of=Under(directory=tree.root))


@final
@record
class DefinedIn:
    of: Selection


@final
@record
class Uses:
    of: Selection
    within: Selection
    kinds: FrozenOrderedSet[EdgeKind] = ALL_KINDS


@final
@record
class UsedBy:
    of: Selection
    within: Selection
    kinds: FrozenOrderedSet[EdgeKind] = ALL_KINDS


@final
@record
class Dependencies:
    of: Selection


@final
@record
class Dependents:
    of: Selection


type Step = Uses | UsedBy | Imports | ImportedBy | Dependencies | Dependents


@final
@record
class Closure:
    step: Step


type Walk = Step | Closure


@final
@record
class Settings:
    of: Selection
    under: KeyPath


@final
@record
class ByPath:
    of: Settings
    files: Selection


@final
@record
class Locked:
    of: Selection


@final
@record
class Union:
    parts: FrozenList[Selection]


@final
@record
class Minus:
    base: Selection
    without: Selection


type Selection = (
    Under
    | Exactly
    | OfLanguage
    | OfRole
    | Imports
    | ImportedBy
    | Defines
    | DefinedIn
    | Uses
    | UsedBy
    | Dependencies
    | Dependents
    | Closure
    | One
    | Settings
    | ByPath
    | Locked
    | Union
    | Minus
)

type Node = File | Symbol | Setting


@final
@record
class FileImport:
    path: str
    target: str


@final
@record
class ImportRows:
    files: FrozenList[FileImport]
    third_party: FrozenOrderedDict[str, FrozenOrderedSet[ThirdParty]]


@final
@record
class ImportGraph:
    imports: FrozenOrderedDict[RepoPath, FrozenOrderedSet[RepoPath]]
    importers: FrozenOrderedDict[RepoPath, FrozenOrderedSet[RepoPath]]


@final
@record
class Graph:
    files: ImportGraph
    symbols: FrozenOrderedSet[Symbol]
    defines: FrozenOrderedDict[RepoPath, FrozenOrderedSet[Symbol]]
    uses: FrozenOrderedDict[SymbolId, FrozenOrderedSet[Edge]]
    users: FrozenOrderedDict[SymbolId, FrozenOrderedSet[Edge]]
    packages: PackageGraph
    settings: FrozenOrderedDict[RepoPath, SettingDigests]
    third_party: ThirdPartyGraph

    @classmethod
    def of(
        cls,
        files: ImportGraph,
        *,
        symbols: Sequence[Symbol],
        edges: Sequence[Edge],
        packages: PackageGraph = NO_PACKAGES,
        settings: Mapping[RepoPath, SettingDigests] = NO_SETTINGS,
    ) -> Graph:
        return cls(
            files=files,
            packages=packages,
            settings=FrozenOrderedDict(settings),
            third_party=NO_THIRD_PARTY,
            symbols=FrozenOrderedSet(symbols),
            defines=group(
                FrozenList((symbol.id.path, symbol) for symbol in symbols)
            ),
            uses=group(FrozenList((edge.src, edge) for edge in edges)),
            users=group(FrozenList((edge.dst, edge) for edge in edges)),
        )

    def digest_of(self, setting: Setting) -> Digest | None:
        found = self.settings.get(setting.file.path)
        return found.get(setting.path) if found is not None else None


def _edge(use: FileImport) -> tuple[RepoPath, RepoPath] | None:
    match (parse_path(use.path), parse_path(use.target)):
        case (RepoPath() as path, RepoPath() as target):
            return path, target
        case _:
            return None


def _tracked(tree: FileTree, *, path: RepoPath) -> bool:
    return isinstance(tree.file(path), File)


def package_inits(target: RepoPath, *, tree: FileTree) -> FrozenList[RepoPath]:
    match target.parts:
        case [*directories, _] if language_of(target) is Language.PYTHON:
            enclosing = islice(
                accumulate(directories, RepoPath.child, initial=ROOT), 1, None
            )
            inits = (directory.child(PACKAGE_INIT) for directory in enclosing)
            return FrozenList(
                takewhile(
                    lambda path: _tracked(tree, path=path),
                    reversed(FrozenList(inits)),
                )
            )
        case _:
            return FrozenList()


def _with_packages(
    edge: tuple[RepoPath, RepoPath], *, tree: FileTree
) -> FrozenList[tuple[RepoPath, RepoPath]]:
    path, target = edge
    inits = (init for init in package_inits(target, tree=tree) if init != path)
    return FrozenList((path, imported) for imported in (target, *inits))


def conftests(file: File, *, tree: FileTree) -> FrozenList[RepoPath]:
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
                if path != file.path and _tracked(tree, path=path)
            )
        case _:
            return FrozenList()


def _own_edges(
    file: File, *, tree: FileTree
) -> Iterable[tuple[RepoPath, RepoPath]]:
    return chain(
        ((file.path, conftest) for conftest in conftests(file, tree=tree)),
        (
            (file.path, init)
            for init in package_inits(file.path, tree=tree)
            if init != file.path
        ),
    )


def import_edges(
    imports: Sequence[FileImport], *, tree: FileTree, files: Sequence[File]
) -> FrozenList[tuple[RepoPath, RepoPath]]:
    return FrozenList(
        FrozenOrderedSet(
            chain(
                chain.from_iterable(
                    _with_packages(edge, tree=tree)
                    for use in imports
                    if (edge := _edge(use)) is not None
                ),
                chain.from_iterable(
                    _own_edges(file, tree=tree) for file in files
                ),
            )
        )
    )


def tree_files(tree: FileTree) -> FrozenList[File]:
    return FrozenList(
        node for node in tree.nodes.values() if isinstance(node, File)
    )


def import_graph(
    imports: Sequence[FileImport], *, tree: FileTree
) -> ImportGraph:
    edges = import_edges(imports, tree=tree, files=tree_files(tree))
    return ImportGraph(
        imports=group(edges),
        importers=group(FrozenList((target, path) for path, target in edges)),
    )


def files_of(nodes: OrderedSet[Node]) -> FrozenOrderedSet[File]:
    return FrozenOrderedSet(node for node in nodes if isinstance(node, File))


def symbols_of(nodes: OrderedSet[Node]) -> FrozenOrderedSet[Symbol]:
    return FrozenOrderedSet(
        node for node in nodes if not isinstance(node, File | Setting)
    )


def settings_of(nodes: OrderedSet[Node]) -> FrozenOrderedSet[Setting]:
    return FrozenOrderedSet(node for node in nodes if isinstance(node, Setting))


def _settings(
    selection: Settings, *, tree: FileTree, graph: Graph
) -> FrozenOrderedSet[Node]:
    return FrozenOrderedSet(
        Setting(file=file, path=path)
        for file in files_of(_select(selection.of, tree=tree, graph=graph))
        for path in graph.settings.get(file.path, ())
        if path.overlaps(selection.under)
    )


def _globs(glob: str) -> FrozenList[str]:
    if SEPARATOR in glob:
        return FrozenList((glob,))
    return FrozenList((glob, f"**{SEPARATOR}{glob}"))


def _applies(
    setting: Setting, *, under: KeyPath, files: Sequence[File]
) -> bool:
    match setting.path.parts[len(under.parts) :]:
        case [Named(name=glob), *_]:
            base = str(RepoPath(parts=FrozenList(setting.file.path.parts[:-1])))
            globs = _globs(glob)
            return any(
                globbed(file.path.parts, base=base, globs=globs)
                for file in files
            )
        case _:
            return True


def _by_path(
    selection: ByPath, *, tree: FileTree, graph: Graph
) -> FrozenOrderedSet[Node]:
    files = FrozenList(
        files_of(_select(selection.files, tree=tree, graph=graph))
    )
    return FrozenOrderedSet(
        setting
        for setting in settings_of(
            _settings(selection.of, tree=tree, graph=graph)
        )
        if _applies(setting, under=selection.of.under, files=files)
    )


def _paths(nodes: OrderedSet[Node]) -> FrozenOrderedSet[RepoPath]:
    return FrozenOrderedSet(
        chain(
            (file.path for file in files_of(nodes)),
            (symbol.id.path for symbol in symbols_of(nodes)),
        )
    )


def _locked(
    selection: Locked, *, tree: FileTree, graph: Graph
) -> FrozenOrderedSet[Node]:
    return FrozenOrderedSet(
        Setting(file=lockfile, path=key)
        for path in _paths(_select(selection.of, tree=tree, graph=graph))
        for found, key in locked_keys(
            path, third_party=graph.third_party, settings=graph.settings
        )
        if isinstance(lockfile := tree.file(found), File)
    )


def _files(node: Directory | File) -> FrozenList[File]:
    match node:
        case Directory(children=children):
            return FrozenList(
                found for child in children for found in _files(child)
            )
        case _:
            return FrozenList((node,))


def _step[K](
    frontier: Iterable[K],
    *,
    allowed: Container[K],
    links: Callable[[K], Iterable[K]],
) -> FrozenOrderedSet[K]:
    return FrozenOrderedSet(
        linked for key in frontier for linked in links(key) if linked in allowed
    )


def _closure[K](
    seen: OrderedSet[K],
    *,
    frontier: Iterable[K],
    allowed: Container[K],
    links: Callable[[K], Iterable[K]],
) -> FrozenOrderedSet[K]:
    new = FrozenOrderedSet(
        linked
        for linked in _step(frontier, allowed=allowed, links=links)
        if linked not in seen
    )
    if not new:
        return FrozenOrderedSet(seen)
    return _closure(seen | new, frontier=new, allowed=allowed, links=links)


def _walk[K](
    walk: Walk,
    *,
    frontier: Sequence[K],
    allowed: Container[K],
    links: Callable[[K], Iterable[K]],
) -> FrozenOrderedSet[K]:
    match walk:
        case Closure():
            return _closure(
                FrozenOrderedSet[K](),
                frontier=frontier,
                allowed=allowed,
                links=links,
            )
        case _:
            return _step(frontier, allowed=allowed, links=links)


def _reach[K, N](
    walk: Walk,
    *,
    seeds: Sequence[K],
    within: Sequence[N],
    key: Callable[[N], K],
    links: Callable[[K], Iterable[K]],
) -> FrozenOrderedSet[N]:
    reached = _walk(
        walk,
        frontier=seeds,
        allowed=FrozenOrderedSet(key(node) for node in within),
        links=links,
    )
    return FrozenOrderedSet(node for node in within if key(node) in reached)


def _path(file: File) -> RepoPath:
    return file.path


def _id(symbol: Symbol) -> SymbolId:
    return symbol.id


def _leaf(selection: Under | Exactly | One) -> FrozenOrderedSet[Node]:
    match selection:
        case Under(directory=directory):
            return FrozenOrderedSet(_files(directory))
        case Exactly(file=file):
            return FrozenOrderedSet((file,))
        case _:
            return FrozenOrderedSet((selection.symbol,))


def _kept(selection: OfLanguage | OfRole, *, file: File) -> bool:
    match selection:
        case OfLanguage(language=language):
            return file.language is language
        case _:
            return file.role is selection.role


def _file_links(
    selection: Imports | ImportedBy, *, graph: ImportGraph
) -> Callable[[RepoPath], FrozenOrderedSet[RepoPath]]:
    match selection:
        case Imports():
            links = graph.imports
        case _:
            links = graph.importers
    return lambda path: links.get(path, NO_LINKS)


def _symbol_links(
    selection: Uses | UsedBy, *, graph: Graph
) -> Callable[[SymbolId], Iterable[SymbolId]]:
    kinds = selection.kinds
    match selection:
        case Uses():
            return lambda symbol: (
                edge.dst
                for edge in graph.uses.get(symbol, ())
                if edge.kind in kinds
            )
        case _:
            return lambda symbol: (
                edge.src
                for edge in graph.users.get(symbol, ())
                if edge.kind in kinds
            )


def _defined_in(
    symbols: OrderedSet[Symbol], *, tree: FileTree
) -> FrozenOrderedSet[Node]:
    return FrozenOrderedSet(
        found
        for symbol in symbols
        if isinstance(found := tree.file(symbol.id.path), File)
    )


def _attached(
    selection: Defines | DefinedIn | Settings | ByPath | Locked,
    *,
    tree: FileTree,
    graph: Graph,
) -> FrozenOrderedSet[Node]:
    match selection:
        case Defines(of=of):
            return FrozenOrderedSet(
                symbol
                for file in files_of(_select(of, tree=tree, graph=graph))
                for symbol in graph.defines.get(file.path, ())
            )
        case Settings():
            return _settings(selection, tree=tree, graph=graph)
        case ByPath():
            return _by_path(selection, tree=tree, graph=graph)
        case Locked():
            return _locked(selection, tree=tree, graph=graph)
        case _:
            return _defined_in(
                symbols_of(_select(selection.of, tree=tree, graph=graph)),
                tree=tree,
            )


def _stepped(walk: Walk) -> Step:
    match walk:
        case Closure(step=step):
            return step
        case _:
            return walk


def _package_links(
    step: Dependencies | Dependents, *, packages: PackageGraph
) -> Callable[[PackageName], FrozenOrderedSet[PackageName]]:
    match step:
        case Dependencies():
            links = packages.depends
        case _:
            links = group(
                FrozenList(
                    (target, name)
                    for name, targets in packages.depends.items()
                    for target in targets
                )
            )
    return lambda name: links.get(name, NO_NAMES)


def _packaged(
    walk: Walk, *, step: Dependencies | Dependents, tree: FileTree, graph: Graph
) -> FrozenOrderedSet[Node]:
    owned = owners(graph.packages, tree=tree)
    seeds = FrozenOrderedSet(
        name
        for file in files_of(_select(step.of, tree=tree, graph=graph))
        for name in owned.get(file, NO_NAMES)
    )
    reached = _walk(
        walk,
        frontier=FrozenList(seeds),
        allowed=graph.packages.packages,
        links=_package_links(step, packages=graph.packages),
    )
    return FrozenOrderedSet(
        file for file, names in owned.items() if not reached.isdisjoint(names)
    )


def _walked(
    walk: Walk, *, tree: FileTree, graph: Graph
) -> FrozenOrderedSet[Node]:
    match _stepped(walk):
        case Dependencies() | Dependents() as step:
            return _packaged(walk, step=step, tree=tree, graph=graph)
        case step:
            return _traced(walk, step=step, tree=tree, graph=graph)


def _traced(
    walk: Walk,
    *,
    step: Uses | UsedBy | Imports | ImportedBy,
    tree: FileTree,
    graph: Graph,
) -> FrozenOrderedSet[Node]:
    seeds = _select(step.of, tree=tree, graph=graph)
    within = _select(step.within, tree=tree, graph=graph)
    match step:
        case Imports() | ImportedBy():
            return FrozenOrderedSet(
                _reach(
                    walk,
                    seeds=FrozenList(file.path for file in files_of(seeds)),
                    within=FrozenList(files_of(within)),
                    key=_path,
                    links=_file_links(step, graph=graph.files),
                )
            )
        case _:
            return FrozenOrderedSet(
                _reach(
                    walk,
                    seeds=FrozenList(symbol.id for symbol in symbols_of(seeds)),
                    within=FrozenList(symbols_of(within)),
                    key=_id,
                    links=_symbol_links(step, graph=graph),
                )
            )


def _select(
    selection: Selection, *, tree: FileTree, graph: Graph
) -> FrozenOrderedSet[Node]:
    match selection:
        case Under() | Exactly() | One():
            return _leaf(selection)
        case OfLanguage() | OfRole():
            return FrozenOrderedSet(
                file
                for file in files_of(
                    _select(selection.of, tree=tree, graph=graph)
                )
                if _kept(selection, file=file)
            )
        case (
            Imports()
            | ImportedBy()
            | Uses()
            | UsedBy()
            | Dependencies()
            | Dependents()
            | Closure()
        ):
            return _walked(selection, tree=tree, graph=graph)
        case Defines() | DefinedIn() | Settings() | ByPath() | Locked():
            return _attached(selection, tree=tree, graph=graph)
        case Union(parts=parts):
            return FrozenOrderedSet(
                node
                for part in parts
                for node in _select(part, tree=tree, graph=graph)
            )
        case _:
            return _select(selection.base, tree=tree, graph=graph) - _select(
                selection.without, tree=tree, graph=graph
            )


def _stored(
    node: Node, *, tree: FileTree, graph: Graph
) -> FrozenOrderedSet[Node]:
    match node:
        case File():
            return FrozenOrderedSet(
                found for found in (node,) if tree.file(node.path) == found
            )
        case Setting(file=file):
            return FrozenOrderedSet(
                found
                for found in (node,)
                if tree.file(file.path) == file
                and graph.digest_of(node) is not None
            )
        case _:
            return FrozenOrderedSet(
                symbol
                for symbol in graph.defines.get(node.id.path, ())
                if symbol.id == node.id
            )


def select(
    selection: Selection, *, tree: FileTree, graph: Graph
) -> FrozenOrderedSet[Node]:
    found = _select(selection, tree=tree, graph=graph)
    if len(found) == 1:
        return _stored(next(iter(found)), tree=tree, graph=graph)
    files = (
        node
        for node in tree.nodes.values()
        if isinstance(node, File) and node in found
    )
    ids = FrozenOrderedSet(symbol.id for symbol in symbols_of(found))
    symbols = (symbol for symbol in graph.symbols if symbol.id in ids)
    return FrozenOrderedSet(chain(files, symbols, settings_of(found)))
