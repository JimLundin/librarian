import os
import shlex
from dataclasses import dataclass
from pathlib import Path
from typing import Final, final
lazy from collections.abc import Callable

from ordered.types import FrozenList, FrozenOrderedDict
from pydantic import TypeAdapter

from librarian.core.graph import NO_INDEX
from librarian.core.indexers import holder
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

    @property
    def lock_path(self) -> Path:
        return self.path.with_name(f"{self.path.name}.lock")

    @property
    def log_path(self) -> Path:
        return self.path.with_name(f"{self.path.name}.log")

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

    def built(self) -> IndexMeta | None:
        return None if self.stamp() == NO_INDEX else self.meta()

    def _take(self) -> bool:
        try:
            with self.lock_path.open("x") as lock:
                _ = lock.write(str(os.getpid()))
        except FileExistsError:
            return False
        return True

    def _held(self) -> bool:
        match holder(read_optional(self.lock_path)):
            case None:
                return False
            case pid:
                return process.alive(pid)

    def _retake(self) -> bool:
        self.lock_path.unlink(missing_ok=True)
        return self._take()

    def _lock(self) -> bool:
        return self._take() or (not self._held() and self._retake())

    def start(self, spawn: Callable[[], int]) -> bool:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        locked = self._lock()
        if locked:
            _ = self.lock_path.write_text(str(spawn()))
        return locked

    def _unlock(self) -> None:
        if holder(read_optional(self.lock_path)) == os.getpid():
            self.lock_path.unlink(missing_ok=True)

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
        self, root: Path, plan: IndexPlan, head: Callable[[], str | None]
    ) -> IndexMeta:
        try:
            return self._build(root, plan, head)
        finally:
            self._unlock()

    def _build(
        self, root: Path, plan: IndexPlan, head: Callable[[], str | None]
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
        return self.write_meta(root, head())
