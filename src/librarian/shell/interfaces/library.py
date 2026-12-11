import os
from dataclasses import replace
from typing import Final, Protocol, final
lazy from collections.abc import Mapping, Sequence
lazy from pathlib import Path

from std.collections import FrozenList, FrozenOrderedSet
from std.record import record

from librarian.core import edges, holds, keys, selection, settings, symbols
from librarian.core.holds import Claim, Intent, fingerprint
from librarian.core.keys import KeySession
from librarian.core.packages import DuplicatePackage
from librarian.core.recordings import reads_for_test
from librarian.core.resync import Since, resync_paths
from librarian.core.tree import FileTree, InvalidPath, Untracked
from librarian.shell.application import Librarian
lazy from librarian.core.keys import Key
lazy from librarian.core.recordings import Recording
lazy from librarian.core.resync import Synced
lazy from librarian.core.symbols import Symbol
lazy from librarian.core.sync import Refresh
lazy from librarian.core.tree import File, RepoPath


class Recordings(Protocol):
    def recording(self, test: RepoPath) -> Recording | None: ...

    def synced(self) -> Synced: ...


class Application(Protocol):
    @property
    def graph(self) -> Recordings: ...

    def refresh(self) -> Refresh: ...

    def keys(
        self, *, since: Since | None = None
    ) -> KeySession | InvalidPath | DuplicatePackage: ...


Read: Final = holds.Read
Aspect: Final = holds.Aspect
One: Final = selection.One
Uses: Final = selection.Uses
EdgeKind: Final = edges.EdgeKind
CheckRun: Final = holds.CheckRun
Scope: Final = keys.Scope
Part: Final = keys.Part

TYPED: Final = FrozenOrderedSet(EdgeKind)
Settings: Final = selection.Settings
ByPath: Final = selection.ByPath
Locked: Final = selection.Locked
key_path: Final = settings.key_path


class Opener(Protocol):
    def __call__(
        self, start: Path, *, environment: Mapping[str, str]
    ) -> Application | None: ...


@final
@record
class Keys:
    session: KeySession
    synced: Synced
    librarian: Application

    @classmethod
    def at(
        cls, repo: Path, *, open_application: Opener = Librarian.at
    ) -> Keys | InvalidPath | DuplicatePackage | None:
        match open_application(repo, environment=os.environ):
            case None:
                return None
            case librarian:
                return cls.opened(librarian)

    @classmethod
    def opened(
        cls, librarian: Application
    ) -> Keys | InvalidPath | DuplicatePackage:
        _ = librarian.refresh()
        synced = librarian.graph.synced()
        match librarian.keys():
            case InvalidPath() | DuplicatePackage() as failed:
                return failed
            case session:
                return cls(session=session, synced=synced, librarian=librarian)

    def refreshed(self) -> Keys | InvalidPath | DuplicatePackage:
        librarian = self.librarian
        _ = librarian.refresh()
        synced = librarian.graph.synced()
        match resync_paths(self.synced, after=synced):
            case FrozenOrderedSet() as changed:
                since = Since(session=self.session, changed=changed)
            case _:
                since = None
        match librarian.keys(since=since):
            case InvalidPath() | DuplicatePackage() as failed:
                return failed
            case session:
                return replace(self, session=session, synced=synced)

    @property
    def tree(self) -> FileTree:
        return self.session.tree

    def symbols_in(self, file: File) -> FrozenList[Symbol]:
        found = self.session.graph.defines.get(file.path)
        if found is not None:
            return FrozenList(found)
        content = self.session.content(file.path)
        if content is None:
            return FrozenList()
        return FrozenList((symbols.File(path=file.path, content=content),))

    def owner(self, file: File, *, line: int) -> Symbol | Untracked:
        match symbols.owner_of(self.symbols_in(file), line=line):
            case None:
                return Untracked(path=file.path)
            case found:
                return found

    def test_key(self, run: holds.CheckRun, *, test: File) -> Key:
        recording = self.librarian.graph.recording(test.path)
        return self.key(
            run,
            reads=reads_for_test(
                test, recording=recording, session=self.session
            ),
        )

    def key(self, run: holds.CheckRun, *, reads: Sequence[holds.Read]) -> Key:
        claim = Claim(
            holder=run,
            writes=FrozenList(),
            reads=FrozenList(reads),
            intent=Intent("check"),
        )
        return fingerprint(claim, session=self.session)
