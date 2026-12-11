from typing import final
lazy from collections.abc import Mapping, Sequence

from standards_runtime.collections import FrozenList, FrozenOrderedDict
from standards_runtime.records import record

from librarian.core.fixtures import Fixture, FixtureRequest, fixture_sites
from librarian.core.imports import ImportedPath, imported_paths
from librarian.core.languages import spec_for
from librarian.core.names import references
from librarian.core.scip import content_hash
from librarian.core.symbols import Symbol, SymbolId, extract
lazy from librarian.core.tree import RepoPath


@final
@record
class FileStat:
    mtime_ns: int
    size: int


@final
@record
class StoredFile:
    path: str
    hash: str
    mtime_ns: int
    size: int

    @property
    def stat(self) -> FileStat:
        return FileStat(mtime_ns=self.mtime_ns, size=self.size)


@final
@record
class ReadFile:
    path: str
    hash: str
    stat: FileStat
    data: bytes


@final
@record
class NameRow:
    src: SymbolId
    name: str
    path: RepoPath


@final
@record
class ParsedFile:
    symbols: FrozenList[Symbol]
    names: FrozenList[NameRow]
    imports: FrozenList[ImportedPath]
    fixtures: FrozenList[Fixture]
    requests: FrozenList[FixtureRequest]


@final
@record
class SyncReport:
    files: int
    parsed: int
    removed: int


@final
@record
class Refresh:
    files: SyncReport
    reindexed: bool


def graphed(paths: Sequence[str]) -> FrozenList[str]:
    return FrozenList(path for path in paths if spec_for(path) is not None)


def read_files(
    stale: Mapping[str, FileStat], *, contents: Mapping[str, bytes]
) -> FrozenList[ReadFile]:
    return FrozenList(
        ReadFile(path=path, hash=content_hash(data), stat=stat, data=data)
        for path, stat in stale.items()
        if (data := contents.get(path)) is not None
    )


def removed(
    stored: Mapping[str, StoredFile], *, present: Mapping[str, FileStat]
) -> FrozenList[str]:
    return FrozenList(path for path in stored if path not in present)


def to_read(
    stored: Mapping[str, StoredFile], *, present: Mapping[str, FileStat]
) -> FrozenOrderedDict[str, FileStat]:
    return FrozenOrderedDict(
        (path, stat)
        for path, stat in present.items()
        if (known := stored.get(path)) is None or known.stat != stat
    )


def changed(
    stored: Mapping[str, StoredFile], *, read: Sequence[ReadFile]
) -> FrozenList[ReadFile]:
    return FrozenList(
        file
        for file in read
        if (known := stored.get(file.path)) is None or known.hash != file.hash
    )


def touched(
    stored: Mapping[str, StoredFile], *, read: Sequence[ReadFile]
) -> FrozenList[ReadFile]:
    return FrozenList(
        file
        for file in read
        if (known := stored.get(file.path)) is not None
        and known.hash == file.hash
    )


def parsed(path: RepoPath, *, data: bytes) -> ParsedFile:
    sites = fixture_sites(path, source=data)
    return ParsedFile(
        symbols=FrozenList(extract(path, source=data).values()),
        names=FrozenList(
            NameRow(src=src, name=name, path=path)
            for src, names in references(path, source=data).items()
            for name in names
        ),
        imports=imported_paths(str(path), source=data),
        fixtures=sites.fixtures,
        requests=sites.requests,
    )
