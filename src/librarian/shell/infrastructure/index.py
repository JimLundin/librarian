import os
import shlex
import shutil
import subprocess
import sys
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from typing import Final, final
lazy from collections.abc import Callable, Mapping

from ordered.types import FrozenList, FrozenOrderedDict, FrozenOrderedSet
from pydantic import TypeAdapter

from librarian.core.graph import NO_INDEX
from librarian.core.indexers import Tool, holder
from librarian.core.scip import (
    NO_CONTENTS,
    IndexContents,
    IndexMeta,
    decode_index,
    index_meta,
    indexable,
    scip_edges,
)
from librarian.shell.infrastructure.shared.files import (
    read_optional,
    stat_optional,
)
lazy from librarian.core.indexers import IndexPlan

META: Final = TypeAdapter(IndexMeta)
REBUILD: Final = "librarian.shell.interfaces.rebuild"
NPM_CACHE: Final = "npm_config_cache"
LOG_FLAGS: Final = os.O_WRONLY | os.O_CREAT | os.O_APPEND
LOG_MODE: Final = 0o644


def _stream(*arguments: str, cwd: Path, environment: Mapping[str, str]) -> None:
    _ = subprocess.run(
        arguments, cwd=cwd, check=True, env={**os.environ, **environment}
    )


def _detach(
    executable: str, *arguments: str, log: Path, environment: Mapping[str, str]
) -> int:
    return os.posix_spawn(
        executable,
        (executable, *arguments),
        {**os.environ, **environment},
        file_actions=(
            (os.POSIX_SPAWN_OPEN, 0, os.devnull, os.O_RDONLY, 0),
            (os.POSIX_SPAWN_OPEN, 1, str(log), LOG_FLAGS, LOG_MODE),
            (os.POSIX_SPAWN_DUP2, 1, 2),
        ),
        setpgroup=0,
    )


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


def available() -> FrozenOrderedSet[Tool]:
    return FrozenOrderedSet(tool for tool in Tool if shutil.which(tool))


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
        return f"{found.st_mtime_ns}:{found.st_size}"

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
                return _alive(pid)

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

    def rebuild(self, root: Path, environment: Mapping[str, str]) -> bool:
        return self.start(
            partial(
                _detach,
                sys.executable,
                "-m",
                REBUILD,
                str(root),
                log=self.log_path,
                environment=environment,
            )
        )

    def _unlock(self) -> None:
        if holder(read_optional(self.lock_path)) == os.getpid():
            self.lock_path.unlink(missing_ok=True)

    def contents(self) -> IndexContents:
        data = read_optional(self.path)
        if data is None:
            return NO_CONTENTS
        meta = self.meta()
        return IndexContents(scip_edges(decode_index(data), meta), meta)

    def indexed_paths(self) -> FrozenList[str]:
        return indexable(decode_index(self.path.read_bytes()))

    def write_meta(
        self, commit: str | None, sources: Mapping[str, bytes]
    ) -> IndexMeta:
        meta = index_meta(commit, sources)
        _ = self.meta_path.write_bytes(META.dump_json(meta))
        return meta

    def _run(self, root: Path, command: str, number: int) -> Path:
        part = self.path.with_name(f"{self.path.name}.part{number}")
        _stream(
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
        _stream(*shlex.split(command), cwd=root, environment=self.environment)

    def build(
        self, root: Path, plan: IndexPlan, record: Callable[[], IndexMeta]
    ) -> IndexMeta | None:
        try:
            return self._built(root, plan, record) if plan.commands else None
        finally:
            self._unlock()

    def _built(
        self, root: Path, plan: IndexPlan, record: Callable[[], IndexMeta]
    ) -> IndexMeta:
        self._build(root, plan)
        return record()

    def _build(self, root: Path, plan: IndexPlan) -> None:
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
