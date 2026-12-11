from typing import NewType, final

from std.collections import FrozenOrderedDict
from std.record import record

from librarian.core.packages import NO_MANIFESTS
lazy from librarian.core.digests import Digest, FileDigest
lazy from librarian.core.packages import Manifest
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
    digests: FrozenOrderedDict[RepoPath, FileDigest]
    manifests: FrozenOrderedDict[RepoPath, Manifest] = NO_MANIFESTS

    def content(self, path: RepoPath) -> Digest | None:
        found = self.digests.get(path)
        return found.content if found is not None else None
