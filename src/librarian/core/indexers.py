from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Final, final
lazy from collections.abc import Sequence

from ordered.types import FrozenList, FrozenOrderedSet

SEPARATOR: Final = ";;"
INFER_TSCONFIG: Final = " --infer-tsconfig"


@final
@dataclass(frozen=True, slots=True)
class Indexer:
    language: str
    executable: str
    command: str
    suffixes: FrozenOrderedSet[str]
    names: FrozenOrderedSet[str]
    needs_tsconfig: bool

    def matches(self, path: str) -> bool:
        pure = PurePosixPath(path)
        return pure.suffix in self.suffixes or pure.name in self.names


INDEXERS: Final = FrozenList((
    Indexer(
        "python",
        "scip-python",
        "scip-python index . --project-name {project} --output {output} --quiet",
        FrozenOrderedSet((".py", ".pyi")),
        FrozenOrderedSet(),
        needs_tsconfig=False,
    ),
    Indexer(
        "typescript",
        "scip-typescript",
        "scip-typescript index --output {output}",
        FrozenOrderedSet((".ts", ".tsx", ".mts", ".cts", ".js", ".jsx")),
        FrozenOrderedSet(),
        needs_tsconfig=True,
    ),
    Indexer(
        "rust",
        "rust-analyzer",
        "rust-analyzer scip . --output {output}",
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


def missing_message(indexer: Indexer) -> str:
    return f"librarian: {indexer.language} files found but {indexer.executable} is not installed; {indexer.language} will use the name heuristic\n"


def configured(value: str) -> FrozenList[str]:
    return FrozenList(
        command.strip() for command in value.split(SEPARATOR) if command.strip()
    )
