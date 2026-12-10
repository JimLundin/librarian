from dataclasses import dataclass, field
from hashlib import sha256
from json import dumps
from typing import NewType, final
lazy from collections.abc import Mapping

from ordered.types import FrozenOrderedDict

from librarian.core.digests import Digest
from librarian.core.selection import files_of, select
lazy from librarian.core.selection import Graph, Selection
lazy from librarian.core.tree import FileTree, RepoPath

CheckName = NewType("CheckName", str)
Tool = NewType("Tool", str)
Version = NewType("Version", str)
InputName = NewType("InputName", str)
Key = NewType("Key", str)


@final
@dataclass(frozen=True, slots=True)
class Part:
    path: RepoPath


@final
@dataclass(frozen=True, slots=True)
class Scope:
    path: RepoPath
    part: Part | None


@final
@dataclass(frozen=True, slots=True)
class Reads:
    selection: Selection
    pins: FrozenOrderedDict[Tool, Version]
    inputs: FrozenOrderedDict[InputName, Digest] = field(
        default_factory=FrozenOrderedDict[InputName, Digest]
    )


def _part(part: Part | None) -> str | None:
    match part:
        case Part(path=path):
            return str(path)
        case _:
            return None


def content_key(
    check: CheckName,
    scope: Scope,
    files: Mapping[RepoPath, Digest],
    reads: Reads,
) -> Key:
    document = {
        "check": check,
        "scope": {"path": str(scope.path), "part": _part(scope.part)},
        "pins": sorted(reads.pins.items()),
        "inputs": sorted(reads.inputs.items()),
        "files": sorted((str(path), digest) for path, digest in files.items()),
    }
    encoded = dumps(document, separators=(",", ":")).encode()
    return Key(sha256(encoded).hexdigest())


@final
@dataclass(frozen=True, slots=True)
class KeySession:
    tree: FileTree
    graph: Graph
    digests: FrozenOrderedDict[RepoPath, Digest]

    def key(self, check: CheckName, scope: Scope, reads: Reads) -> Key:
        files = FrozenOrderedDict(
            (file.path, digest)
            for file in files_of(select(reads.selection, self.tree, self.graph))
            if (digest := self.digests.get(file.path)) is not None
        )
        return content_key(check, scope, files, reads)
