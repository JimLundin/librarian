from dataclasses import dataclass
from enum import StrEnum, auto
from pathlib import PurePosixPath
from typing import Final, TypedDict, final
lazy from collections.abc import Sequence

from standards_runtime.collections import FrozenList, FrozenOrderedSet

lazy from librarian.core.scip import IndexMeta
lazy from librarian.core.wire import Listed

SEPARATOR: Final = ";;"
INFER_TSCONFIG: Final = " --infer-tsconfig"
UV_RUN: Final = "uv run --frozen --all-packages "
SCIP_PYTHON: Final = "@sourcegraph/scip-python@0.6.8"
SCIP_TYPESCRIPT: Final = "@sourcegraph/scip-typescript@0.6.2"
RUST_TOOLCHAIN: Final = "stable"
CHECKOUT_LINK: Final = "checkout"
PYRIGHT_CONFIG: Final = "pyrightconfig.json"
TYPED_PYTHON: Final = "3.12"
SITE_PACKAGES: Final = "site-packages"
ENVIRONMENT_FILE: Final = "environment.json"
ENVIRONMENT_FLAG: Final = f" --environment {{workdir}}/{ENVIRONMENT_FILE}"
PYTHON_ENVIRONMENT: Final = (
    "python -I -c 'import json, sys, importlib.metadata as m; "
    'print(json.dumps({"paths": sys.path, "packages": [{"name": d.name, '
    '"version": d.version, "files": [str(f) for f in d.files or ()]} '
    "for d in m.distributions()]}))'"
)
MANIFEST_LEVELS: Final = 2


class Tool(StrEnum):
    NPX = auto()
    RUSTUP = auto()


@final
@dataclass(frozen=True, slots=True)
class Indexer:
    language: str
    tool: Tool
    setup: FrozenList[str]
    command: str
    suffixes: FrozenOrderedSet[str]
    names: FrozenOrderedSet[str]
    needs_tsconfig: bool
    runs_in_uv: bool

    def matches(self, path: str) -> bool:
        pure = PurePosixPath(path)
        return pure.suffix in self.suffixes or (
            pure.name in self.names and len(pure.parts) <= MANIFEST_LEVELS
        )


@final
@dataclass(frozen=True, slots=True)
class IndexPlan:
    setup: FrozenList[str]
    commands: FrozenList[str]
    missing: FrozenList[Indexer]
    environment: str | None


@final
@dataclass(frozen=True, slots=True)
class Package:
    name: str
    version: str
    files: Listed[str]


type Packages = Listed[Package]


@final
@dataclass(frozen=True, slots=True)
class PythonEnvironment:
    paths: Listed[str]
    packages: Packages


NO_ENVIRONMENT: Final = PythonEnvironment(FrozenList(), FrozenList())


class PyrightConfig(TypedDict, closed=True):
    pythonVersion: str
    include: Listed[str]
    extraPaths: Listed[str]


INDEXERS: Final = FrozenList((
    Indexer(
        "python",
        Tool.NPX,
        FrozenList(),
        f"npx --yes {SCIP_PYTHON} index --cwd {{workdir}} --target-only {{workdir}}/{CHECKOUT_LINK} --project-name {{project}} --output {{output}} --quiet",
        FrozenOrderedSet((".py", ".pyi")),
        FrozenOrderedSet(),
        needs_tsconfig=False,
        runs_in_uv=True,
    ),
    Indexer(
        "typescript",
        Tool.NPX,
        FrozenList(),
        f"npx --yes {SCIP_TYPESCRIPT} index --output {{output}}",
        FrozenOrderedSet((".ts", ".tsx", ".mts", ".cts", ".js", ".jsx")),
        FrozenOrderedSet(),
        needs_tsconfig=True,
        runs_in_uv=False,
    ),
    Indexer(
        "rust",
        Tool.RUSTUP,
        FrozenList((
            f"rustup component add --toolchain {RUST_TOOLCHAIN} rust-analyzer",
        )),
        f"rustup run {RUST_TOOLCHAIN} rust-analyzer scip . --output {{output}}",
        FrozenOrderedSet(),
        FrozenOrderedSet(("Cargo.toml",)),
        needs_tsconfig=False,
        runs_in_uv=False,
    ),
))


def wanted(files: Sequence[str]) -> FrozenList[Indexer]:
    return FrozenList(
        indexer
        for indexer in INDEXERS
        if any(indexer.matches(path) for path in files)
    )


def command_for(
    indexer: Indexer, *, has_tsconfig: bool, has_uv_lock: bool
) -> str:
    in_uv = indexer.runs_in_uv and has_uv_lock
    prefix = UV_RUN if in_uv else ""
    environment = ENVIRONMENT_FLAG if in_uv else ""
    tsconfig = (
        INFER_TSCONFIG if indexer.needs_tsconfig and not has_tsconfig else ""
    )
    return prefix + indexer.command + environment + tsconfig


def environment_command(
    indexers: Sequence[Indexer], *, has_uv_lock: bool
) -> str | None:
    in_uv = has_uv_lock and any(indexer.runs_in_uv for indexer in indexers)
    return UV_RUN + PYTHON_ENVIRONMENT if in_uv else None


def _linked(root: PurePosixPath, path: PurePosixPath) -> bool:
    return path.is_relative_to(root) and path.name != SITE_PACKAGES


def pyright_config(
    root: PurePosixPath, search_paths: Sequence[str]
) -> PyrightConfig:
    linked = FrozenOrderedSet((
        CHECKOUT_LINK,
        *(
            str(PurePosixPath(CHECKOUT_LINK, path.relative_to(root)))
            for path in map(PurePosixPath, search_paths)
            if _linked(root, path)
        ),
    ))
    return {
        "pythonVersion": TYPED_PYTHON,
        "include": FrozenList((CHECKOUT_LINK,)),
        "extraPaths": FrozenList(linked),
    }


def plan(
    files: Sequence[str],
    installed: FrozenOrderedSet[Tool],
    *,
    has_tsconfig: bool,
    has_uv_lock: bool,
) -> IndexPlan:
    present = wanted(files)
    ready = FrozenList(
        indexer for indexer in present if indexer.tool in installed
    )
    return IndexPlan(
        FrozenList(step for indexer in ready for step in indexer.setup),
        FrozenList(
            command_for(
                indexer, has_tsconfig=has_tsconfig, has_uv_lock=has_uv_lock
            )
            for indexer in ready
        ),
        FrozenList(indexer for indexer in present if indexer not in ready),
        environment_command(ready, has_uv_lock=has_uv_lock),
    )


def given(commands: Sequence[str]) -> IndexPlan:
    return IndexPlan(FrozenList(), FrozenList(commands), FrozenList(), None)


def missing_message(indexer: Indexer) -> str:
    return f"librarian: {indexer.language} files found but {indexer.tool} is not installed; {indexer.language} will use the name heuristic\n"


def configured(value: str) -> FrozenList[str]:
    return FrozenList(
        command.strip() for command in value.split(SEPARATOR) if command.strip()
    )


def indexed(path: str) -> bool:
    return any(indexer.matches(path) for indexer in INDEXERS)


@final
@dataclass(frozen=True, slots=True)
class IndexSource:
    commands: FrozenList[str]
    changed: FrozenList[str] | None
    staged: FrozenList[str]


def _outdated(built: IndexMeta, source: IndexSource) -> bool:
    match source.changed:
        case None:
            return True
        case changed:
            return built.commands != source.commands or any(
                map(indexed, (*changed, *source.staged))
            )


def stale(built: IndexMeta | None, source: IndexSource) -> bool:
    match built:
        case None:
            return bool(source.commands)
        case meta:
            return bool(source.commands) and _outdated(meta, source)
