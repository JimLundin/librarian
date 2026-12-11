import os
from typing import Protocol, final
lazy from collections.abc import Mapping, Sequence
lazy from pathlib import Path

from std.collections import FrozenList
from std.record import record

from librarian.core.holds import Aspect, Claim, Intent, Read, fingerprint
from librarian.core.keys import KeySession
from librarian.core.packages import DuplicatePackage
from librarian.core.recordings import reads_for_test
from librarian.core.tree import FileTree, InvalidPath
from librarian.shell.application import Librarian
lazy from librarian.core.holds import CheckRun
lazy from librarian.core.keys import Key
lazy from librarian.core.recordings import Recording
lazy from librarian.core.selection import Selection
lazy from librarian.core.sync import Refresh
lazy from librarian.core.tree import File, RepoPath


class Recordings(Protocol):
    def recording(self, test: RepoPath) -> Recording | None: ...


class Application(Protocol):
    @property
    def graph(self) -> Recordings: ...

    def refresh(self) -> Refresh: ...

    def keys(self) -> KeySession | InvalidPath | DuplicatePackage: ...


class Opener(Protocol):
    def __call__(
        self, start: Path, *, environment: Mapping[str, str]
    ) -> Application | None: ...


@final
@record
class Keys:
    session: KeySession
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
        match librarian.keys():
            case InvalidPath() | DuplicatePackage() as failed:
                return failed
            case session:
                return cls(session=session, librarian=librarian)

    @property
    def tree(self) -> FileTree:
        return self.session.tree

    def key(self, run: CheckRun, *, reads: Selection) -> Key:
        return self._key(
            run, reads=FrozenList((Read(selection=reads, aspect=Aspect.BODY),))
        )

    def test_key(self, run: CheckRun, *, test: File) -> Key:
        recording = self.librarian.graph.recording(test.path)
        return self._key(
            run,
            reads=reads_for_test(
                test, recording=recording, session=self.session
            ),
        )

    def _key(self, run: CheckRun, *, reads: Sequence[Read]) -> Key:
        claim = Claim(
            holder=run,
            writes=FrozenList(),
            reads=FrozenList(reads),
            intent=Intent("check"),
        )
        return fingerprint(claim, session=self.session)
