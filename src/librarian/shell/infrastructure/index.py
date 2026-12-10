import fcntl
import os
import shutil
import sys
from contextlib import contextmanager
from dataclasses import dataclass
from functools import partial
from pathlib import Path, PurePosixPath
from shlex import quote, split
from subprocess import PIPE, run
from typing import Final, Protocol, final
lazy from collections.abc import Callable, Generator, Mapping, Sequence

from ordered.types import FrozenList, FrozenOrderedDict, FrozenOrderedSet
from pydantic import TypeAdapter, ValidationError

from librarian.core.graph import NO_INDEX
from librarian.core.indexers import (
    CHECKOUT_LINK,
    PYRIGHT_CONFIG,
    PyrightConfig,
    Tool,
    pyright_config,
)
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
CONFIG: Final = TypeAdapter(PyrightConfig)
REBUILD: Final = "librarian.shell.interfaces.rebuild"
NPM_CACHE: Final = "npm_config_cache"
LOG_FLAGS: Final = os.O_WRONLY | os.O_CREAT | os.O_APPEND
LOG_MODE: Final = 0o644
LAUNCH: Final = (
    "import os, sys; os.posix_spawn(sys.argv[1], sys.argv[1:], os.environ)"
)


def _stream(*arguments: str, cwd: Path, environment: Mapping[str, str]) -> None:
    _ = run(arguments, cwd=cwd, check=True, env={**os.environ, **environment})


def _captured(
    *arguments: str, cwd: Path, environment: Mapping[str, str]
) -> str:
    return run(
        arguments,
        cwd=cwd,
        check=True,
        stdout=PIPE,
        text=True,
        env={**os.environ, **environment},
    ).stdout


def _launch(
    executable: str, *arguments: str, log: Path, environment: Mapping[str, str]
) -> None:
    launcher = os.posix_spawn(
        sys.executable,
        (sys.executable, "-I", "-S", "-c", LAUNCH, executable, *arguments),
        {**os.environ, **environment},
        file_actions=(
            (os.POSIX_SPAWN_OPEN, 0, os.devnull, os.O_RDONLY, 0),
            (os.POSIX_SPAWN_OPEN, 1, str(log), LOG_FLAGS, LOG_MODE),
            (os.POSIX_SPAWN_DUP2, 1, 2),
        ),
        setpgroup=0,
    )
    _ = os.waitpid(launcher, 0)


def _decoded(data: bytes | None) -> IndexMeta | None:
    if data is None:
        return None
    try:
        return META.validate_json(data)
    except ValidationError:
        return None


@contextmanager
def _exclusive(lock: Path) -> Generator[bool]:
    lock.parent.mkdir(parents=True, exist_ok=True)
    with lock.open("ab") as held:
        try:
            fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            yield False
            return
        yield True


def available() -> FrozenOrderedSet[Tool]:
    return FrozenOrderedSet(tool for tool in Tool if shutil.which(tool))


class Indexer(Protocol):
    def index(self, root: Path, plan: IndexPlan, output: Path, /) -> None: ...


@final
@dataclass(frozen=True, slots=True)
class ProcessIndexer:
    cache: Path
    workdir: Path

    @classmethod
    def beside(cls, database: Path) -> ProcessIndexer:
        return cls(
            database.with_name("indexers"), database.with_name("scip-python")
        )

    @property
    def environment(self) -> FrozenOrderedDict[str, str]:
        return FrozenOrderedDict(((NPM_CACHE, str(self.cache)),))

    def _run(self, root: Path, output: Path, command: str, number: int) -> Path:
        part = output.with_name(f"{output.name}.part{number}")
        _stream(
            *split(
                command.format(
                    project=quote(root.name),
                    output=quote(str(part)),
                    workdir=quote(str(self.workdir.resolve())),
                )
            ),
            cwd=root,
            environment=self.environment,
        )
        return part

    def _prepare(self, root: Path, command: str) -> None:
        _stream(*split(command), cwd=root, environment=self.environment)

    def _search_paths(self, root: Path, command: str | None) -> FrozenList[str]:
        match command:
            case None:
                return FrozenList()
            case _:
                return FrozenList(
                    _captured(
                        *split(command), cwd=root, environment=self.environment
                    ).splitlines()
                )

    def _configure(self, root: Path, command: str | None) -> None:
        checkout = root.resolve()
        link = self.workdir / CHECKOUT_LINK
        self.workdir.mkdir(parents=True, exist_ok=True)
        link.unlink(missing_ok=True)
        link.symlink_to(checkout, target_is_directory=True)
        config = pyright_config(
            PurePosixPath(checkout), self._search_paths(root, command)
        )
        _ = (self.workdir / PYRIGHT_CONFIG).write_bytes(
            CONFIG.dump_json(config)
        )

    def index(self, root: Path, plan: IndexPlan, output: Path, /) -> None:
        _ = FrozenList(self._prepare(root, command) for command in plan.setup)
        self._configure(root, plan.search_paths)
        parts = FrozenList(
            self._run(root, output, command, number)
            for number, command in enumerate(plan.commands)
        )
        _ = output.write_bytes(b"".join(part.read_bytes() for part in parts))
        _ = FrozenList(part.unlink() for part in parts)


@final
@dataclass(frozen=True, slots=True)
class IndexFiles:
    path: Path

    @classmethod
    def beside(cls, database: Path, override: str | None) -> IndexFiles:
        return cls(
            Path(override) if override else database.with_name("index.scip")
        )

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

    def _recorded(self) -> IndexMeta | None:
        return _decoded(read_optional(self.meta_path))

    def meta(self) -> IndexMeta:
        match self._recorded():
            case None:
                return NO_CONTENTS.meta
            case recorded:
                return recorded

    def built(self) -> IndexMeta | None:
        return None if self.stamp() == NO_INDEX else self._recorded()

    def busy(self) -> bool:
        with _exclusive(self.lock_path) as free:
            return not free

    def start(self, spawn: Callable[[], None]) -> bool:
        if self.busy():
            return False
        spawn()
        return True

    def rebuild(self, root: Path, environment: Mapping[str, str]) -> bool:
        return self.start(
            partial(
                _launch,
                sys.executable,
                "-m",
                REBUILD,
                str(root),
                log=self.log_path,
                environment=environment,
            )
        )

    def contents(self) -> IndexContents:
        data = read_optional(self.path)
        if data is None:
            return NO_CONTENTS
        meta = self.meta()
        return IndexContents(scip_edges(decode_index(data), meta), meta)

    def indexed_paths(self) -> FrozenList[str]:
        return indexable(decode_index(self.path.read_bytes()))

    def write_meta(
        self,
        commit: str | None,
        commands: Sequence[str],
        sources: Mapping[str, bytes],
    ) -> IndexMeta:
        meta = index_meta(commit, commands, sources)
        _ = self.meta_path.write_bytes(META.dump_json(meta))
        return meta

    def build(
        self,
        root: Path,
        plan: IndexPlan,
        indexer: Indexer,
        record: Callable[[], IndexMeta],
    ) -> IndexMeta | None:
        with _exclusive(self.lock_path) as free:
            return (
                self._built(root, plan, indexer, record)
                if free and plan.commands
                else None
            )

    def _built(
        self,
        root: Path,
        plan: IndexPlan,
        indexer: Indexer,
        record: Callable[[], IndexMeta],
    ) -> IndexMeta:
        staging = self.path.with_suffix(".tmp")
        indexer.index(root, plan, staging)
        _ = staging.replace(self.path)
        return record()
