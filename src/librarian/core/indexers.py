from dataclasses import dataclass
from enum import StrEnum, auto
from pathlib import PurePosixPath
from typing import Final, final
lazy from collections.abc import Sequence

from ordered.types import FrozenList, FrozenOrderedSet

lazy from librarian.core.scip import IndexMeta

SEPARATOR: Final = ";;"
INFER_TSCONFIG: Final = " --infer-tsconfig"
SCIP_PYTHON: Final = "@sourcegraph/scip-python@0.6.8"
SCIP_TYPESCRIPT: Final = "@sourcegraph/scip-typescript@0.6.2"
RUST_TOOLCHAIN: Final = "stable"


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

    def matches(self, path: str) -> bool:
        pure = PurePosixPath(path)
        return pure.suffix in self.suffixes or pure.name in self.names


@final
@dataclass(frozen=True, slots=True)
class IndexPlan:
    setup: FrozenList[str]
    commands: FrozenList[str]
    missing: FrozenList[Indexer]


INDEXERS: Final = FrozenList((
    Indexer(
        "python",
        Tool.NPX,
        FrozenList(),
        f"npx --yes {SCIP_PYTHON} index . --project-name {{project}} --output {{output}} --quiet",
        FrozenOrderedSet((".py", ".pyi")),
        FrozenOrderedSet(),
        needs_tsconfig=False,
    ),
    Indexer(
        "typescript",
        Tool.NPX,
        FrozenList(),
        f"npx --yes {SCIP_TYPESCRIPT} index --output {{output}}",
        FrozenOrderedSet((".ts", ".tsx", ".mts", ".cts", ".js", ".jsx")),
        FrozenOrderedSet(),
        needs_tsconfig=True,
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
    ),
))


def wanted(files: Sequence[str]) -> FrozenList[Indexer]:
    return FrozenList(
        indexer
        for indexer in INDEXERS
        if any(indexer.matches(path) for path in files)
    )


def command_for(indexer: Indexer, *, has_tsconfig: bool) -> str:
    if indexer.needs_tsconfig and not has_tsconfig:
        return indexer.command + INFER_TSCONFIG
    return indexer.command


def plan(
    files: Sequence[str],
    installed: FrozenOrderedSet[Tool],
    *,
    has_tsconfig: bool,
) -> IndexPlan:
    present = wanted(files)
    ready = FrozenList(
        indexer for indexer in present if indexer.tool in installed
    )
    return IndexPlan(
        FrozenList(step for indexer in ready for step in indexer.setup),
        FrozenList(
            command_for(indexer, has_tsconfig=has_tsconfig) for indexer in ready
        ),
        FrozenList(indexer for indexer in present if indexer not in ready),
    )


def given(commands: Sequence[str]) -> IndexPlan:
    return IndexPlan(FrozenList(), FrozenList(commands), FrozenList())


def missing_message(indexer: Indexer) -> str:
    return f"librarian: {indexer.language} files found but {indexer.tool} is not installed; {indexer.language} will use the name heuristic\n"


def configured(value: str) -> FrozenList[str]:
    return FrozenList(
        command.strip() for command in value.split(SEPARATOR) if command.strip()
    )


def indexed(path: str) -> bool:
    return any(indexer.matches(path) for indexer in INDEXERS)


def stale(
    built: IndexMeta | None, head: str | None, staged: Sequence[str]
) -> bool:
    match built:
        case None:
            return False
        case meta:
            return meta.commit != head or any(map(indexed, staged))


def holder(lock: bytes | None) -> int | None:
    text = (lock or b"").strip()
    return int(text) if text.isdigit() and int(text) > 0 else None
