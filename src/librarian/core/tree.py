from enum import StrEnum, auto
from fnmatch import fnmatchcase
from itertools import islice
from pathlib import PurePosixPath
from typing import Annotated, Final, NewType, final, override
lazy from collections.abc import Sequence

from pydantic import PlainSerializer, PlainValidator
from standards_runtime.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
)
from standards_runtime.records import record

from librarian.core.grouping import group

Segment = NewType("Segment", str)

SEPARATOR: Final = "/"


class Fault(StrEnum):
    EMPTY = auto()
    CURRENT = auto()
    PARENT = auto()
    SEPARATOR = auto()


class Language(StrEnum):
    PYTHON = auto()
    RUST = auto()
    TYPESCRIPT = auto()
    MARKDOWN = auto()
    TOML = auto()
    OTHER = auto()


class Role(StrEnum):
    SOURCE = auto()
    TEST = auto()
    DOC = auto()
    CONFIG = auto()


FAULTS: Final = FrozenOrderedDict[str, Fault]((
    ("", Fault.EMPTY),
    (".", Fault.CURRENT),
    ("..", Fault.PARENT),
))
LANGUAGES: Final = FrozenOrderedDict[str, Language]((
    (".py", Language.PYTHON),
    (".pyi", Language.PYTHON),
    (".rs", Language.RUST),
    (".ts", Language.TYPESCRIPT),
    (".tsx", Language.TYPESCRIPT),
    (".mts", Language.TYPESCRIPT),
    (".cts", Language.TYPESCRIPT),
    (".md", Language.MARKDOWN),
    (".toml", Language.TOML),
))
CODE: Final = FrozenOrderedSet((
    Language.PYTHON,
    Language.RUST,
    Language.TYPESCRIPT,
))
TEST_NAMES: Final = FrozenList((
    "test_*.py",
    "*_test.py",
    "conftest.py",
    "*_test.rs",
    "*.test.ts",
    "*.test.tsx",
    "*.spec.ts",
    "*.spec.tsx",
))
TEST_DIRECTORIES: Final = FrozenOrderedSet((
    Segment("tests"),
    Segment("test"),
    Segment("__tests__"),
))
DOC_DIRECTORIES: Final = FrozenOrderedSet((Segment("docs"), Segment("doc")))
SOURCE_DIRECTORIES: Final = FrozenOrderedSet((Segment("src"),))


@final
@record
class InvalidSegment:
    text: str
    fault: Fault


@final
@record
class InvalidPath:
    text: str
    segment: InvalidSegment

    @override
    def __str__(self) -> str:
        found = self.segment
        return f"{self.text!r} has a bad segment {found.text!r} ({found.fault})"


@final
@record
class RepoPath:
    parts: FrozenList[Segment]

    @override
    def __str__(self) -> str:
        return SEPARATOR.join(self.parts)

    def __lt__(self, other: RepoPath) -> bool:
        return self.parts < other.parts

    def child(self, name: Segment) -> RepoPath:
        return RepoPath(parts=FrozenList((*self.parts, name)))


ROOT: Final = RepoPath(parts=FrozenList())


@final
@record
class File:
    path: RepoPath
    language: Language
    role: Role


@final
@record
class Directory:
    path: RepoPath
    children: FrozenList[Directory | File]


@final
@record
class Untracked:
    path: RepoPath


@final
@record
class NotAFile:
    path: RepoPath


@final
@record
class NotADirectory:
    path: RepoPath


@final
@record
class FileTree:
    root: Directory
    nodes: FrozenOrderedDict[RepoPath, Directory | File]

    def directory(
        self, path: RepoPath
    ) -> Directory | Untracked | NotADirectory:
        match self.nodes.get(path):
            case Directory() as found:
                return found
            case File():
                return NotADirectory(path=path)
            case _:
                return Untracked(path=path)

    def file(self, path: RepoPath) -> File | Untracked | NotAFile:
        match self.nodes.get(path):
            case File() as found:
                return found
            case Directory():
                return NotAFile(path=path)
            case _:
                return Untracked(path=path)


def parse_segment(text: str) -> Segment | InvalidSegment:
    match FAULTS.get(text):
        case Fault() as fault:
            return InvalidSegment(text=text, fault=fault)
        case _ if SEPARATOR in text:
            return InvalidSegment(text=text, fault=Fault.SEPARATOR)
        case _:
            return Segment(text)


def parse_path(text: str) -> RepoPath | InvalidPath:
    parsed = FrozenList(parse_segment(part) for part in text.split(SEPARATOR))
    match FrozenList(
        found for found in parsed if isinstance(found, InvalidSegment)
    ):
        case [first, *_]:
            return InvalidPath(text=text, segment=first)
        case _:
            return RepoPath(
                parts=FrozenList(
                    found for found in parsed if isinstance(found, str)
                )
            )


@final
class InvalidPathError(ValueError):
    def __init__(self, invalid: InvalidPath) -> None:
        super().__init__(str(invalid))


def read_path(text: str) -> RepoPath:
    match parse_path(text):
        case RepoPath() as found:
            return found
        case invalid:
            raise InvalidPathError(invalid)


type WirePath = Annotated[
    RepoPath, PlainValidator(read_path), PlainSerializer(str)
]


def parse_paths(texts: Sequence[str]) -> FrozenList[RepoPath] | InvalidPath:
    parsed = FrozenList(parse_path(text) for text in texts)
    match FrozenList(
        found for found in parsed if isinstance(found, InvalidPath)
    ):
        case [first, *_]:
            return first
        case _:
            return FrozenList(
                found for found in parsed if isinstance(found, RepoPath)
            )


def language_of(path: RepoPath) -> Language:
    return LANGUAGES.get(PurePosixPath(*path.parts).suffix, Language.OTHER)


def _test_name(name: Segment) -> bool:
    return any(fnmatchcase(name, pattern) for pattern in TEST_NAMES)


def role_of(path: RepoPath, *, language: Language) -> Role:
    match path.parts:
        case [*directories, name] if _test_name(
            name
        ) or not TEST_DIRECTORIES.isdisjoint(directories):
            return Role.TEST
        case [*directories, _] if (
            language is Language.MARKDOWN
            or not DOC_DIRECTORIES.isdisjoint(directories)
        ):
            return Role.DOC
        case [*directories, _] if (
            language in CODE or not SOURCE_DIRECTORIES.isdisjoint(directories)
        ):
            return Role.SOURCE
        case _:
            return Role.CONFIG


def classify(path: RepoPath) -> File:
    language = language_of(path)
    return File(
        path=path, language=language, role=role_of(path, language=language)
    )


def _node(path: RepoPath, *, files: Sequence[File]) -> Directory | File:
    match files:
        case [File(path=found) as only] if found == path:
            return only
        case _:
            return _directory(path, files=files)


def _directory(path: RepoPath, *, files: Sequence[File]) -> Directory:
    depth = len(path.parts)
    groups = group(
        FrozenList(
            (next(islice(file.path.parts, depth, None)), file) for file in files
        )
    )
    return Directory(
        path=path,
        children=FrozenList(
            _node(path.child(name), files=FrozenList(members))
            for name, members in groups.items()
        ),
    )


def _nodes(node: Directory | File) -> FrozenList[Directory | File]:
    match node:
        case Directory(children=children):
            return FrozenList((
                node,
                *(found for child in children for found in _nodes(child)),
            ))
        case _:
            return FrozenList((node,))


def file_tree(paths: Sequence[RepoPath]) -> FileTree:
    root = _directory(
        ROOT,
        files=FrozenList(
            classify(path) for path in sorted(FrozenOrderedSet(paths))
        ),
    )
    return FileTree(
        root=root,
        nodes=FrozenOrderedDict((node.path, node) for node in _nodes(root)),
    )
