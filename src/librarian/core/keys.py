from typing import NewType, final

from standards_runtime.collections import FrozenOrderedDict
from standards_runtime.records import record

lazy from librarian.core.digests import Digest
lazy from librarian.core.selection import Graph
lazy from librarian.core.tree import FileTree, RepoPath

CheckName = NewType("CheckName", str)
Tool = NewType("Tool", str)
Version = NewType("Version", str)
InputName = NewType("InputName", str)
Key = NewType("Key", str)


@final
@record
class Part:
    path: RepoPath


@final
@record
class Scope:
    path: RepoPath
    part: Part | None


@final
@record
class KeySession:
    tree: FileTree
    graph: Graph
    digests: FrozenOrderedDict[RepoPath, Digest]
