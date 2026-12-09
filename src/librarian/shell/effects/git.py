from dataclasses import dataclass
from os import fspath
from pathlib import Path
from typing import final
lazy from collections.abc import Iterable

from ordered.types import FrozenList, FrozenOrderedDict, FrozenOrderedSet
from pygit2 import (
    GIT_STATUS_WT_NEW,
    Blob,
    Index,
    IndexEntry,
    Oid,
    Repository,
    Tree,
    discover_repository,
)

from librarian.shell.effects.files import read_optional


def _blob_ids(entries: Iterable[object]) -> FrozenOrderedDict[str, Oid]:
    return FrozenOrderedDict(
        (fspath(entry.path), entry.id)
        for entry in entries
        if isinstance(entry, IndexEntry)
    )


@final
@dataclass(frozen=True, slots=True)
class Git:
    repository: Repository
    root: Path

    @classmethod
    def at(cls, start: Path) -> Git | None:
        match discover_repository(str(start)):
            case str() as found:
                repository = Repository(found)
                return cls(repository, Path(repository.workdir).resolve())
            case _:
                return None

    def shared_dir(self) -> Path:
        git_dir = Path(self.repository.path)
        common = read_optional(git_dir / "commondir")
        return (
            (git_dir / common.decode().strip()).resolve() if common else git_dir
        )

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

    def head_commit(self) -> str | None:
        repository = self.repository
        return (
            None if repository.head_is_unborn else str(repository.head.target)
        )
