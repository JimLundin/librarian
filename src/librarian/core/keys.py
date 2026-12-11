from dataclasses import dataclass
from typing import NewType, final

from standards_runtime.collections import FrozenOrderedDict

lazy from librarian.core.digests import Digest
lazy from librarian.core.selection import Graph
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
class KeySession:
    tree: FileTree
    graph: Graph
    digests: FrozenOrderedDict[RepoPath, Digest]
