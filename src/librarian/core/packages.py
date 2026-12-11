import re
from itertools import accumulate, chain
from posixpath import join, normpath
from typing import Final, NewType, final
lazy from collections.abc import Mapping, Sequence

from std.collections import FrozenList, FrozenOrderedDict, FrozenOrderedSet
from std.record import record

from librarian.core.grouping import group
from librarian.core.tree import (
    ROOT,
    Directory,
    File,
    FileTree,
    RepoPath,
    Segment,
    parse_path,
)

PackageName = NewType("PackageName", str)

CARGO: Final = Segment("Cargo.toml")
PYPROJECT: Final = Segment("pyproject.toml")
PACKAGE_JSON: Final = Segment("package.json")
MANIFESTS: Final = FrozenOrderedSet((CARGO, PYPROJECT, PACKAGE_JSON))
NO_NAMES: Final = FrozenOrderedSet[PackageName]()
CURRENT: Final = "."
PARENT: Final = ".."
SEPARATORS: Final = re.compile(r"[-_.]+")
REQUIREMENT: Final = re.compile(r"\s*([A-Za-z0-9][A-Za-z0-9._-]*)")


@final
@record
class Package:
    name: PackageName
    manifest: File
    root: Directory


@final
@record
class PackageGraph:
    packages: FrozenOrderedDict[PackageName, Package]
    depends: FrozenOrderedDict[PackageName, FrozenOrderedSet[PackageName]]


NO_PACKAGES: Final = PackageGraph(
    packages=FrozenOrderedDict(), depends=FrozenOrderedDict()
)


@final
@record
class CargoDependency:
    key: str
    path: str | None
    workspace: bool


@final
@record
class CargoManifest:
    path: RepoPath
    name: PackageName | None
    dependencies: FrozenList[CargoDependency]
    workspace: FrozenList[CargoDependency] | None


@final
@record
class UvSource:
    name: str
    path: str | None
    workspace: bool


@final
@record
class UvManifest:
    path: RepoPath
    name: PackageName | None
    requires: FrozenList[str]
    sources: FrozenList[UvSource]
    workspace: bool


@final
@record
class NpmManifest:
    path: RepoPath
    name: PackageName | None
    requires: FrozenList[str]


type Manifest = CargoManifest | UvManifest | NpmManifest


@final
@record
class Workspace:
    manifests: FrozenOrderedDict[RepoPath, Manifest]
    packages: FrozenOrderedDict[RepoPath, Package]

    def at(self, directory: RepoPath, *, file: Segment) -> Package | None:
        return self.packages.get(directory.child(file))

    def named(self, name: str, *, file: Segment) -> Package | None:
        return next(
            (
                package
                for path, package in self.packages.items()
                if _file_name(path) == file
                and _key(package.name, file=file) == name
            ),
            None,
        )


def _file_name(path: RepoPath) -> Segment | None:
    match path.parts:
        case [*_, name]:
            return name
        case _:
            return None


def manifest_paths(tree: FileTree) -> FrozenList[RepoPath]:
    return FrozenList(
        node.path
        for node in tree.nodes.values()
        if isinstance(node, File) and _file_name(node.path) in MANIFESTS
    )


def _distribution(name: str) -> str:
    return SEPARATORS.sub("-", name).lower()


def _key(name: str, *, file: Segment) -> str:
    return _distribution(name) if file == PYPROJECT else name


def _requirement(text: str) -> str | None:
    found = REQUIREMENT.match(text)
    return _distribution(found.group(1)) if found else None


def _directory_of(path: RepoPath) -> RepoPath:
    return RepoPath(parts=FrozenList(path.parts[:-1]))


def _joined(directory: RepoPath, *, relative: str) -> RepoPath | None:
    text = normpath(join(str(directory), relative))
    if text == CURRENT:
        return ROOT
    if text.startswith((PARENT, "/")):
        return None
    match parse_path(text):
        case RepoPath() as found:
            return found
        case _:
            return None


def _enclosing(directory: RepoPath) -> FrozenList[RepoPath]:
    return FrozenList(
        reversed(
            FrozenList(
                accumulate(directory.parts, RepoPath.child, initial=ROOT)
            )
        )
    )


def _is_root(manifest: Manifest) -> bool:
    match manifest:
        case CargoManifest(workspace=tables):
            return tables is not None
        case UvManifest(workspace=root):
            return root
        case _:
            return False


def _root_of(manifest: Manifest, *, workspace: Workspace) -> Manifest | None:
    file = manifest.path.parts[-1]
    return next(
        (
            found
            for directory in _enclosing(_directory_of(manifest.path))
            if (found := workspace.manifests.get(directory.child(file)))
            is not None
            and _is_root(found)
        ),
        None,
    )


def _by_path(
    directory: RepoPath,
    *,
    relative: str | None,
    workspace: Workspace,
    file: Segment,
) -> Package | None:
    match relative:
        case None:
            return None
        case text:
            target = _joined(directory, relative=text)
            return (
                workspace.at(target, file=file) if target is not None else None
            )


def _inherited(
    dependency: CargoDependency, *, root: Manifest | None, workspace: Workspace
) -> Package | None:
    match root:
        case CargoManifest(workspace=[*entries]):
            return next(
                (
                    found
                    for entry in entries
                    if entry.key == dependency.key
                    and (
                        found := _by_path(
                            _directory_of(root.path),
                            relative=entry.path,
                            workspace=workspace,
                            file=CARGO,
                        )
                    )
                    is not None
                ),
                None,
            )
        case _:
            return None


def _cargo(
    manifest: CargoManifest, *, workspace: Workspace
) -> FrozenList[Package]:
    root = _root_of(manifest, workspace=workspace)
    directory = _directory_of(manifest.path)
    found = (
        _inherited(dependency, root=root, workspace=workspace)
        if dependency.workspace
        else _by_path(
            directory, relative=dependency.path, workspace=workspace, file=CARGO
        )
        for dependency in manifest.dependencies
    )
    return FrozenList(package for package in found if package is not None)


def _source(
    name: str, *, manifests: Sequence[UvManifest]
) -> tuple[UvManifest, UvSource] | None:
    return next(
        (
            (manifest, source)
            for manifest in manifests
            for source in manifest.sources
            if _distribution(source.name) == name
        ),
        None,
    )


def _declaring(
    manifest: UvManifest, *, workspace: Workspace
) -> FrozenList[UvManifest]:
    match _root_of(manifest, workspace=workspace):
        case UvManifest() as root:
            return FrozenList((manifest, root))
        case _:
            return FrozenList((manifest,))


def _sourced(
    name: str, *, manifest: UvManifest, workspace: Workspace
) -> Package | None:
    match _source(name, manifests=_declaring(manifest, workspace=workspace)):
        case (owner, UvSource(path=str() as relative)):
            return _by_path(
                _directory_of(owner.path),
                relative=relative,
                workspace=workspace,
                file=PYPROJECT,
            )
        case (_, UvSource(workspace=True)):
            return workspace.named(name, file=PYPROJECT)
        case _:
            return None


def _uv(manifest: UvManifest, *, workspace: Workspace) -> FrozenList[Package]:
    found = (
        _sourced(name, manifest=manifest, workspace=workspace)
        for text in manifest.requires
        if (name := _requirement(text)) is not None
    )
    return FrozenList(package for package in found if package is not None)


def _npm(manifest: NpmManifest, *, workspace: Workspace) -> FrozenList[Package]:
    found = (
        workspace.named(name, file=PACKAGE_JSON) for name in manifest.requires
    )
    return FrozenList(package for package in found if package is not None)


def _depends(
    manifest: Manifest, *, workspace: Workspace
) -> FrozenList[Package]:
    match manifest:
        case CargoManifest():
            return _cargo(manifest, workspace=workspace)
        case UvManifest():
            return _uv(manifest, workspace=workspace)
        case _:
            return _npm(manifest, workspace=workspace)


def _package(manifest: Manifest, *, tree: FileTree) -> Package | None:
    match (
        manifest.name,
        tree.file(manifest.path),
        tree.directory(_directory_of(manifest.path)),
    ):
        case (str() as name, File() as file, Directory() as root):
            return Package(name=name, manifest=file, root=root)
        case _:
            return None


def package_graph(
    manifests: Sequence[Manifest], *, tree: FileTree
) -> PackageGraph:
    workspace = Workspace(
        manifests=FrozenOrderedDict(
            (manifest.path, manifest) for manifest in manifests
        ),
        packages=FrozenOrderedDict(
            (manifest.path, package)
            for manifest in manifests
            if (package := _package(manifest, tree=tree)) is not None
        ),
    )
    named = _named(FrozenList(workspace.packages.values()))
    return PackageGraph(
        packages=named,
        depends=FrozenOrderedDict(
            (
                package.name,
                FrozenOrderedSet(
                    found.name
                    for found in _depends(
                        workspace.manifests[path], workspace=workspace
                    )
                    if named.get(found.name) == found
                ),
            )
            for path, package in workspace.packages.items()
            if named.get(package.name) == package
        ),
    )


def _nearest_first(package: Package) -> tuple[int, RepoPath]:
    path = package.manifest.path
    return len(path.parts), path


def _named(
    packages: Sequence[Package],
) -> FrozenOrderedDict[PackageName, Package]:
    return FrozenOrderedDict(
        (name, next(iter(found)))
        for name, found in group(
            FrozenList(
                (package.name, package)
                for package in sorted(packages, key=_nearest_first)
            )
        ).items()
    )


def _owners(
    path: RepoPath, *, roots: Mapping[RepoPath, FrozenOrderedSet[PackageName]]
) -> FrozenOrderedSet[PackageName]:
    return next(
        (
            roots[directory]
            for directory in _enclosing(_directory_of(path))
            if directory in roots
        ),
        NO_NAMES,
    )


def owners(
    packages: PackageGraph, *, tree: FileTree
) -> FrozenOrderedDict[File, FrozenOrderedSet[PackageName]]:
    roots = group(
        FrozenList(
            (package.root.path, name)
            for name, package in packages.packages.items()
        )
    )
    return FrozenOrderedDict(
        (node, _owners(node.path, roots=roots))
        for node in tree.nodes.values()
        if isinstance(node, File)
    )


def dependents(
    packages: PackageGraph,
) -> FrozenOrderedDict[PackageName, FrozenOrderedSet[PackageName]]:
    return group(
        FrozenList(
            chain.from_iterable(
                ((target, name) for target in targets)
                for name, targets in packages.depends.items()
            )
        )
    )
