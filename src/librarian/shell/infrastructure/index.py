from contextlib import contextmanager
from fcntl import LOCK_EX, LOCK_NB, flock
from functools import partial
from os import (
    O_APPEND,
    O_CREAT,
    O_RDONLY,
    O_WRONLY,
    POSIX_SPAWN_DUP2,
    POSIX_SPAWN_OPEN,
    devnull,
    environ,
    posix_spawn,
    waitpid,
)
from pathlib import Path, PurePosixPath
from shlex import quote, split
from shutil import which
from subprocess import PIPE, run
from sys import executable
from typing import Final, Protocol, assert_never, final
lazy from collections.abc import Callable, Generator, Mapping, Sequence

from pydantic import TypeAdapter, ValidationError
from standards_runtime.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
)
from standards_runtime.records import record
from standards_runtime.results import Err, Ok

from librarian.core.graph import NO_INDEX
from librarian.core.indexers import (
    CHECKOUT_LINK,
    ENVIRONMENT_FILE,
    NO_ENVIRONMENT,
    PYRIGHT_CONFIG,
    Packages,
    PyrightConfig,
    PythonEnvironment,
    Tool,
    pyright_config,
)
from librarian.core.scip import (
    NO_CONTENTS,
    Decoded,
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
ENVIRONMENT: Final = TypeAdapter(PythonEnvironment)
PACKAGES: Final = TypeAdapter(Packages)
REBUILD: Final = "librarian.shell.interfaces.rebuild"
NPM_CACHE: Final = "npm_config_cache"
LOG_FLAGS: Final = O_WRONLY | O_CREAT | O_APPEND
LOG_MODE: Final = 0o644
LAUNCH: Final = (
    "import os, sys; os.posix_spawn(sys.argv[1], sys.argv[1:], os.environ)"
)


@final
@record
class Process:
    arguments: FrozenList[str]
    cwd: Path
    environment: FrozenOrderedDict[str, str]
    captured: bool


@final
@record
class Detached:
    arguments: FrozenList[str]
    log: Path
    environment: FrozenOrderedDict[str, str]


type Start = Callable[[Process], str]
type Launch = Callable[[Detached], None]


def start_process(process: Process) -> str:
    finished = run(
        process.arguments,
        cwd=process.cwd,
        check=True,
        stdout=PIPE if process.captured else None,
        text=True,
        env=FrozenOrderedDict(environ) | process.environment,
    )
    return finished.stdout or ""


def launch_detached(detached: Detached) -> None:
    launcher = posix_spawn(
        executable,
        (executable, "-I", "-S", "-c", LAUNCH, *detached.arguments),
        FrozenOrderedDict(environ) | detached.environment,
        file_actions=(
            (POSIX_SPAWN_OPEN, 0, devnull, O_RDONLY, 0),
            (POSIX_SPAWN_OPEN, 1, str(detached.log), LOG_FLAGS, LOG_MODE),
            (POSIX_SPAWN_DUP2, 1, 2),
        ),
        setpgroup=0,
    )
    _ = waitpid(launcher, 0)


def _decoded(data: bytes | None) -> IndexMeta | None:
    if data is None:
        return None
    try:
        return META.validate_json(data)
    except ValidationError:
        return None


def unwrapped[T](decoded: Decoded[T]) -> T:
    match decoded:
        case Ok(value=value):
            return value
        case Err(error=failure):
            raise failure
        case _:
            assert_never(decoded)


@contextmanager
def _exclusive(lock: Path) -> Generator[bool]:
    lock.parent.mkdir(parents=True, exist_ok=True)
    with lock.open("ab") as held:
        try:
            flock(held, LOCK_EX | LOCK_NB)
        except BlockingIOError:
            yield False
            return
        yield True


def available() -> FrozenOrderedSet[Tool]:
    return FrozenOrderedSet(tool for tool in Tool if which(tool))


class Indexer(Protocol):
    def index(
        self, root: Path, /, *, plan: IndexPlan, output: Path
    ) -> None: ...


@final
@record
class ProcessIndexer:
    cache: Path
    workdir: Path
    start: Start = start_process

    @classmethod
    def beside(cls, database: Path) -> ProcessIndexer:
        return cls(
            cache=database.with_name("indexers"),
            workdir=database.with_name("scip-python"),
        )

    @property
    def environment(self) -> FrozenOrderedDict[str, str]:
        return FrozenOrderedDict(((NPM_CACHE, str(self.cache)),))

    def _started(self, command: str, *, root: Path, captured: bool) -> str:
        return self.start(
            Process(
                arguments=FrozenList(split(command)),
                cwd=root,
                environment=self.environment,
                captured=captured,
            )
        )

    def _run(
        self, command: str, *, root: Path, output: Path, number: int
    ) -> Path:
        part = output.with_name(f"{output.name}.part{number}")
        _ = self._started(
            command.format(
                project=quote(root.name),
                output=quote(str(part)),
                workdir=quote(str(self.workdir.resolve())),
            ),
            root=root,
            captured=False,
        )
        return part

    def _prepare(self, command: str, *, root: Path) -> None:
        _ = self._started(command, root=root, captured=False)

    def _environment(
        self, command: str | None, *, root: Path
    ) -> PythonEnvironment:
        match command:
            case None:
                return NO_ENVIRONMENT
            case _:
                return ENVIRONMENT.validate_json(
                    self._started(command, root=root, captured=True)
                )

    def _configure(self, command: str | None, *, root: Path) -> None:
        checkout = root.resolve()
        link = self.workdir / CHECKOUT_LINK
        self.workdir.mkdir(parents=True, exist_ok=True)
        link.unlink(missing_ok=True)
        link.symlink_to(checkout, target_is_directory=True)
        environment = self._environment(command, root=root)
        config = pyright_config(
            PurePosixPath(checkout), search_paths=environment.paths
        )
        _ = (self.workdir / PYRIGHT_CONFIG).write_bytes(
            CONFIG.dump_json(config)
        )
        _ = (self.workdir / ENVIRONMENT_FILE).write_bytes(
            PACKAGES.dump_json(environment.packages)
        )

    def index(self, root: Path, *, plan: IndexPlan, output: Path) -> None:
        _ = FrozenList(
            self._prepare(command, root=root) for command in plan.setup
        )
        self._configure(plan.environment, root=root)
        parts = FrozenList(
            self._run(command, root=root, output=output, number=number)
            for number, command in enumerate(plan.commands)
        )
        _ = output.write_bytes(b"".join(part.read_bytes() for part in parts))
        _ = FrozenList(part.unlink() for part in parts)


@final
@record
class IndexFiles:
    path: Path
    launch: Launch = launch_detached

    @classmethod
    def beside(cls, database: Path, *, override: str | None) -> IndexFiles:
        return cls(
            path=Path(override)
            if override
            else database.with_name("index.scip")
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

    def rebuild(self, root: Path, *, environment: Mapping[str, str]) -> bool:
        return self.start(
            partial(
                self.launch,
                Detached(
                    arguments=FrozenList((
                        executable,
                        "-m",
                        REBUILD,
                        str(root),
                    )),
                    log=self.log_path,
                    environment=FrozenOrderedDict(environment),
                ),
            )
        )

    def contents(self) -> IndexContents:
        data = read_optional(self.path)
        if data is None:
            return NO_CONTENTS
        meta = self.meta()
        return IndexContents(
            edges=scip_edges(unwrapped(decode_index(data)), meta=meta),
            meta=meta,
        )

    def indexed_paths(self) -> FrozenList[str]:
        return indexable(unwrapped(decode_index(self.path.read_bytes())))

    def write_meta(
        self,
        commit: str | None,
        *,
        commands: Sequence[str],
        sources: Mapping[str, bytes],
    ) -> IndexMeta:
        meta = index_meta(commit, commands=commands, sources=sources)
        _ = self.meta_path.write_bytes(META.dump_json(meta))
        return meta

    def build(
        self,
        root: Path,
        *,
        plan: IndexPlan,
        indexer: Indexer,
        record: Callable[[], IndexMeta],
    ) -> IndexMeta | None:
        with _exclusive(self.lock_path) as free:
            return (
                self._built(root, plan=plan, indexer=indexer, record=record)
                if free and plan.commands
                else None
            )

    def _built(
        self,
        root: Path,
        *,
        plan: IndexPlan,
        indexer: Indexer,
        record: Callable[[], IndexMeta],
    ) -> IndexMeta:
        staging = self.path.with_suffix(".tmp")
        indexer.index(root, plan=plan, output=staging)
        _ = staging.replace(self.path)
        return record()
