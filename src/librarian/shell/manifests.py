from collections.abc import Mapping, Sequence
from typing import Final, TypedDict

from std.collections import FrozenList, FrozenOrderedDict
from std.decode import decode_json, decode_toml
from std.result import Ok
from std.schema import JsonValue, TomlValue

from librarian.core.packages import (
    CARGO,
    PYPROJECT,
    CargoDependency,
    CargoManifest,
    Manifest,
    NpmManifest,
    PackageName,
    UvManifest,
    UvSource,
)
from librarian.core.tree import RepoPath


class CargoDetail(TypedDict, total=False, extra_items=TomlValue):
    path: str
    workspace: bool


type CargoTable = Mapping[str, str | CargoDetail]

CargoTables: Final = TypedDict(
    "CargoTables",
    {
        "dependencies": CargoTable,
        "dev-dependencies": CargoTable,
        "build-dependencies": CargoTable,
    },
    total=False,
    extra_items=TomlValue,
)


class CargoPackage(TypedDict, total=False, extra_items=TomlValue):
    name: str


class CargoWorkspace(TypedDict, total=False, extra_items=TomlValue):
    dependencies: CargoTable


CargoToml: Final = TypedDict(
    "CargoToml",
    {
        "package": CargoPackage,
        "workspace": CargoWorkspace,
        "dependencies": CargoTable,
        "dev-dependencies": CargoTable,
        "build-dependencies": CargoTable,
        "target": Mapping[str, CargoTables],
    },
    total=False,
    extra_items=TomlValue,
)


class UvSourceEntry(TypedDict, total=False, extra_items=TomlValue):
    path: str
    workspace: bool


class UvTool(TypedDict, total=False, extra_items=TomlValue):
    sources: Mapping[str, UvSourceEntry | Sequence[UvSourceEntry]]
    workspace: Mapping[str, TomlValue]


class PythonTools(TypedDict, total=False, extra_items=TomlValue):
    uv: UvTool


Project: Final = TypedDict(
    "Project",
    {
        "name": str,
        "dependencies": Sequence[str],
        "optional-dependencies": Mapping[str, Sequence[str]],
    },
    total=False,
    extra_items=TomlValue,
)
Pyproject: Final = TypedDict(
    "Pyproject",
    {
        "project": Project,
        "dependency-groups": Mapping[str, Sequence[str | Mapping[str, str]]],
        "tool": PythonTools,
    },
    total=False,
    extra_items=TomlValue,
)
PackageJson: Final = TypedDict(
    "PackageJson",
    {
        "name": str,
        "dependencies": Mapping[str, str],
        "devDependencies": Mapping[str, str],
        "peerDependencies": Mapping[str, str],
        "optionalDependencies": Mapping[str, str],
    },
    total=False,
    extra_items=JsonValue,
)


NO_CARGO_TABLE: Final = FrozenOrderedDict[str, str | CargoDetail]()
NO_TARGETS: Final = FrozenOrderedDict[str, CargoTables]()
NO_GROUPS: Final = FrozenOrderedDict[str, Sequence[str | Mapping[str, str]]]()
NO_EXTRAS: Final = FrozenOrderedDict[str, Sequence[str]]()
NO_SOURCES: Final = FrozenOrderedDict[
    str, UvSourceEntry | Sequence[UvSourceEntry]
]()
NO_NPM_TABLE: Final = FrozenOrderedDict[str, str]()


def _name(text: str | None) -> PackageName | None:
    return PackageName(text) if text is not None else None


def _cargo_dependency(
    key: str, *, declared: str | CargoDetail
) -> CargoDependency:
    match declared:
        case str():
            return CargoDependency(key=key, path=None, workspace=False)
        case detail:
            return CargoDependency(
                key=key,
                path=detail.get("path"),
                workspace=detail.get("workspace", False),
            )


def _cargo_table(table: CargoTable) -> FrozenList[CargoDependency]:
    return FrozenList(
        _cargo_dependency(key, declared=declared)
        for key, declared in table.items()
    )


def _cargo_tables(
    tables: CargoToml | CargoTables,
) -> FrozenList[CargoDependency]:
    return FrozenList(
        dependency
        for table in (
            tables.get("dependencies", NO_CARGO_TABLE),
            tables.get("dev-dependencies", NO_CARGO_TABLE),
            tables.get("build-dependencies", NO_CARGO_TABLE),
        )
        for dependency in _cargo_table(table)
    )


def _cargo_package(toml: CargoToml) -> CargoPackage:
    return toml.get("package", CargoPackage())


def _cargo(path: RepoPath, *, toml: CargoToml) -> CargoManifest:
    targets = toml.get("target", NO_TARGETS).values()
    workspace = toml.get("workspace")
    return CargoManifest(
        path=path,
        name=_name(_cargo_package(toml).get("name")),
        dependencies=FrozenList(
            dependency
            for tables in (toml, *targets)
            for dependency in _cargo_tables(tables)
        ),
        workspace=_cargo_table(workspace.get("dependencies", NO_CARGO_TABLE))
        if workspace is not None
        else None,
    )


def _uv_entries(
    declared: UvSourceEntry | Sequence[UvSourceEntry],
) -> Sequence[UvSourceEntry]:
    match declared:
        case Mapping():
            return (declared,)
        case _:
            return declared


def _uv_tool(tools: PythonTools) -> UvTool:
    return tools.get("uv", UvTool())


def _uv(path: RepoPath, *, toml: Pyproject) -> UvManifest:
    project = toml.get("project", Project())
    uv = _uv_tool(toml.get("tool", PythonTools()))
    groups = toml.get("dependency-groups", NO_GROUPS).values()
    optional = project.get("optional-dependencies", NO_EXTRAS).values()
    return UvManifest(
        path=path,
        name=_name(project.get("name")),
        requires=FrozenList(
            text
            for listed in (project.get("dependencies", ()), *optional, *groups)
            for text in listed
            if isinstance(text, str)
        ),
        sources=FrozenList(
            UvSource(
                name=name,
                path=entry.get("path"),
                workspace=entry.get("workspace", False),
            )
            for name, declared in uv.get("sources", NO_SOURCES).items()
            for entry in _uv_entries(declared)
        ),
        workspace="workspace" in uv,
    )


def _npm(path: RepoPath, *, json: PackageJson) -> NpmManifest:
    return NpmManifest(
        path=path,
        name=_name(json.get("name")),
        requires=FrozenList(
            name
            for table in (
                json.get("dependencies", NO_NPM_TABLE),
                json.get("devDependencies", NO_NPM_TABLE),
                json.get("peerDependencies", NO_NPM_TABLE),
                json.get("optionalDependencies", NO_NPM_TABLE),
            )
            for name in table
        ),
    )


def read_manifest(path: RepoPath, *, text: str) -> Manifest | None:
    match path.parts:
        case [*_, name] if name == CARGO:
            match decode_toml(text, schema=CargoToml):
                case Ok(value=toml):
                    return _cargo(path, toml=toml)
                case _:
                    return None
        case [*_, name] if name == PYPROJECT:
            match decode_toml(text, schema=Pyproject):
                case Ok(value=toml):
                    return _uv(path, toml=toml)
                case _:
                    return None
        case _:
            match decode_json(text, schema=PackageJson):
                case Ok(value=json):
                    return _npm(path, json=json)
                case _:
                    return None
