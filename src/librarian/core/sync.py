from dataclasses import dataclass
lazy from collections.abc import Mapping, Sequence

from ordered.types import FrozenList, FrozenOrderedDict

from librarian.core.names import references
from librarian.core.symbols import Symbol, extract


@dataclass(frozen=True, slots=True)
class FileStat:
    mtime_ns: int
    size: int


@dataclass(frozen=True, slots=True)
class StoredFile:
    path: str
    hash: str
    mtime_ns: int
    size: int

    @property
    def stat(self) -> FileStat:
        return FileStat(self.mtime_ns, self.size)


@dataclass(frozen=True, slots=True)
class ReadFile:
    path: str
    hash: str
    stat: FileStat
    data: bytes


@dataclass(frozen=True, slots=True)
class NameRow:
    src: str
    name: str
    path: str


@dataclass(frozen=True, slots=True)
class ParsedFile:
    symbols: FrozenList[Symbol]
    names: FrozenList[NameRow]


@dataclass(frozen=True, slots=True)
class SyncReport:
    files: int
    parsed: int
    removed: int
    reindexed: bool


def removed(
    stored: Mapping[str, StoredFile], present: Mapping[str, FileStat]
) -> FrozenList[str]:
    return FrozenList(path for path in stored if path not in present)


def to_read(
    stored: Mapping[str, StoredFile], present: Mapping[str, FileStat]
) -> FrozenOrderedDict[str, FileStat]:
    return FrozenOrderedDict(
        (path, stat)
        for path, stat in present.items()
        if (known := stored.get(path)) is None or known.stat != stat
    )


def changed(
    stored: Mapping[str, StoredFile], read: Sequence[ReadFile]
) -> FrozenList[ReadFile]:
    return FrozenList(
        file
        for file in read
        if (known := stored.get(file.path)) is None or known.hash != file.hash
    )


def touched(
    stored: Mapping[str, StoredFile], read: Sequence[ReadFile]
) -> FrozenList[ReadFile]:
    return FrozenList(
        file
        for file in read
        if (known := stored.get(file.path)) is not None
        and known.hash == file.hash
    )


def parsed(path: str, data: bytes) -> ParsedFile:
    return ParsedFile(
        FrozenList(extract(path, data).values()),
        FrozenList(
            NameRow(src, name, path)
            for src, names in references(path, data).items()
            for name in names
        ),
    )
