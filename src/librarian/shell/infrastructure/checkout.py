from dataclasses import dataclass
from os import fspath
from pathlib import Path
from typing import Final, final
lazy from collections.abc import Iterable, Sequence
lazy from pathlib import PurePath

from ordered.types import FrozenList, FrozenOrderedDict, FrozenOrderedSet
from pygit2 import (
    GIT_STATUS_WT_NEW,
    Blob,
    Commit,
    Index,
    IndexEntry,
    Oid,
    Repository,
    Tree,
    discover_repository,
)

from librarian.core.sync import FileStat
from librarian.core.tree import FileTree, InvalidPath, file_tree, parse_paths
from librarian.shell.infrastructure.shared.files import (
    read_optional,
    stat_optional,
)

STATE_DIR: Final = "librarian"
DATABASE: Final = "leases.db"


def _blob_ids(entries: Iterable[object]) -> FrozenOrderedDict[str, Oid]:
    return FrozenOrderedDict(
        (fspath(entry.path), entry.id)
        for entry in entries
        if isinstance(entry, IndexEntry)
    )


@final
@dataclass(frozen=True, slots=True)
class Checkout:
    repository: Repository
    root: Path

    @classmethod
    def at(cls, start: Path) -> Checkout | None:
        match discover_repository(str(start)):
            case str() as found:
                repository = Repository(found)
                return cls(repository, Path(repository.workdir).resolve())
            case _:
                return None

    def _shared_dir(self) -> Path:
        git_dir = Path(self.repository.path)
        common = read_optional(git_dir / "commondir")
        return (
            (git_dir / common.decode().strip()).resolve() if common else git_dir
        )

    def database(self, override: str | None) -> Path:
        path = (
            Path(override)
            if override
            else self._shared_dir() / STATE_DIR / DATABASE
        )
        path.parent.mkdir(parents=True, exist_ok=True)
        return path

    def relative(self, path: PurePath) -> str | None:
        try:
            return (
                (self.root / path).resolve().relative_to(self.root).as_posix()
            )
        except ValueError:
            return None

    def read(self, path: str) -> bytes | None:
        return read_optional(self.root / path)

    def contents(self, paths: Sequence[str]) -> FrozenOrderedDict[str, bytes]:
        return FrozenOrderedDict(
            (path, data)
            for path in paths
            if (data := self.read(path)) is not None
        )

    def stats(self, paths: Sequence[str]) -> FrozenOrderedDict[str, FileStat]:
        return FrozenOrderedDict(
            (path, FileStat(found.st_mtime_ns, found.st_size))
            for path in paths
            if (found := stat_optional(self.root / path)) is not None
        )

    def has(self, path: str) -> bool:
        return (self.root / path).exists()

    def read_revision(self, path: str, revision: str = "HEAD") -> bytes | None:
        try:
            found = self.repository.revparse_single(f"{revision}:{path}")
        except KeyError:
            return None
        return found.data if isinstance(found, Blob) else None

    def _index(self) -> Index:
        index = self.repository.index
        index.read(force=False)
        return index

    def _entries(self) -> FrozenOrderedDict[str, Oid]:
        return _blob_ids(self._index())

    def read_staged(self, path: str) -> bytes | None:
        match self._entries().get(path):
            case None:
                return None
            case blob_id:
                found = self.repository.get(blob_id)
                return found.data if isinstance(found, Blob) else None

    def _head_tree(self) -> Tree | None:
        repository = self.repository
        return None if repository.head_is_unborn else repository.head.peel(Tree)

    def _indexed(self) -> FrozenList[str]:
        return FrozenList(self._entries())

    def tree(self) -> FileTree | InvalidPath:
        match parse_paths(self._indexed()):
            case InvalidPath() as invalid:
                return invalid
            case paths:
                return file_tree(paths)

    def staged_paths(self) -> FrozenList[str]:
        index = self._index()
        match self._head_tree():
            case None:
                paths = FrozenOrderedSet(self._indexed())
            case tree:
                paths = FrozenOrderedSet(
                    delta.new_file.path
                    for delta in index.diff_to_tree(tree).deltas
                )
        return FrozenList(sorted(paths))

    def tracked_files(self, *, untracked: bool = False) -> FrozenList[str]:
        tracked = self._indexed()
        new = (
            path
            for path, flags in self.repository.status().items()
            if untracked and flags & GIT_STATUS_WT_NEW
        )
        return FrozenList(sorted(FrozenOrderedSet((*tracked, *new))))

    def merge_base(self, revision: str) -> str:
        repository = self.repository
        base = repository.revparse_single(revision).peel(Commit).id
        return str(repository.merge_base(base, repository.head.target))

    def changed_paths(self, base: str) -> FrozenList[str]:
        repository = self.repository
        deltas = (
            repository
            .revparse_single(base)
            .peel(Tree)
            .diff_to_tree(repository.head.peel(Tree))
            .deltas
        )
        return FrozenList(
            sorted(
                FrozenOrderedSet(
                    path
                    for delta in deltas
                    for path in (delta.old_file.path, delta.new_file.path)
                )
            )
        )

    def head_commit(self) -> str | None:
        repository = self.repository
        return (
            None if repository.head_is_unborn else str(repository.head.target)
        )
