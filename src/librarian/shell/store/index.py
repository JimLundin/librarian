import shlex
from dataclasses import dataclass
from pathlib import Path
from typing import Final, final

from ordered.types import FrozenList, FrozenOrderedDict
from pydantic import TypeAdapter

from librarian.core.graph import NO_INDEX
from librarian.core.scip import (
    NO_CONTENTS,
    IndexContents,
    IndexMeta,
    decode_index,
    index_meta,
    indexable,
    scip_edges,
)
from librarian.shell.effects import process
from librarian.shell.effects.files import read_optional, stat_optional
lazy from librarian.core.indexers import IndexPlan

META: Final = TypeAdapter(IndexMeta)
NPM_CACHE: Final = "npm_config_cache"


@final
@dataclass(frozen=True, slots=True)
class IndexFiles:
    path: Path
    cache: Path

    @classmethod
    def beside(cls, database: Path, override: str | None) -> IndexFiles:
        return cls(
            Path(override) if override else database.with_name("index.scip"),
            database.with_name("indexers"),
        )

    @property
    def environment(self) -> FrozenOrderedDict[str, str]:
        return FrozenOrderedDict(((NPM_CACHE, str(self.cache)),))

    @property
    def meta_path(self) -> Path:
        return self.path.with_name(f"{self.path.name}.json")

    def stamp(self) -> str:
        found = stat_optional(self.meta_path)
        if found is None or not self.path.exists():
            return NO_INDEX
        return f"{found.mtime_ns}:{found.size}"

    def meta(self) -> IndexMeta:
        data = read_optional(self.meta_path)
        return (
            META.validate_json(data) if data is not None else NO_CONTENTS.meta
        )

    def contents(self) -> IndexContents:
        data = read_optional(self.path)
        if data is None:
            return NO_CONTENTS
        meta = self.meta()
        return IndexContents(scip_edges(decode_index(data), meta), meta)

    def write_meta(self, root: Path, commit: str | None) -> IndexMeta:
        sources = FrozenOrderedDict(
            (path, data)
            for path in indexable(decode_index(self.path.read_bytes()))
            if (data := read_optional(root / path)) is not None
        )
        meta = index_meta(commit, sources)
        _ = self.meta_path.write_bytes(META.dump_json(meta))
        return meta

    def _run(self, root: Path, command: str, number: int) -> Path:
        part = self.path.with_name(f"{self.path.name}.part{number}")
        process.stream(
            *shlex.split(
                command.format(
                    project=shlex.quote(root.name),
                    output=shlex.quote(str(part)),
                )
            ),
            cwd=root,
            environment=self.environment,
        )
        return part

    def _prepare(self, root: Path, command: str) -> None:
        process.stream(
            *shlex.split(command), cwd=root, environment=self.environment
        )

    def build(
        self, root: Path, plan: IndexPlan, commit: str | None
    ) -> IndexMeta:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        _ = FrozenList(self._prepare(root, command) for command in plan.setup)
        parts = FrozenList(
            self._run(root, command, number)
            for number, command in enumerate(plan.commands)
        )
        staging = self.path.with_suffix(".tmp")
        _ = staging.write_bytes(b"".join(part.read_bytes() for part in parts))
        _ = FrozenList(part.unlink() for part in parts)
        _ = staging.replace(self.path)
        return self.write_meta(root, commit)
