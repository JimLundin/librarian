import os
from dataclasses import dataclass
from typing import Protocol, final
lazy from collections.abc import Callable, Mapping, Sequence
lazy from pathlib import Path

from standards_runtime.collections import FrozenList

from librarian.core.holds import Aspect, Claim, Intent, Read, fingerprint
from librarian.core.keys import KeySession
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

    def keys(self) -> KeySession | InvalidPath: ...


type Opener = Callable[[Path, Mapping[str, str]], Application | None]


@final
@dataclass(frozen=True, slots=True)
class Keys:
    session: KeySession
    librarian: Application

    @classmethod
    def at(
        cls, repo: Path, open_application: Opener = Librarian.at
    ) -> Keys | InvalidPath | None:
        match open_application(repo, os.environ):
            case None:
                return None
            case librarian:
                return cls.opened(librarian)

    @classmethod
    def opened(cls, librarian: Application) -> Keys | InvalidPath:
        _ = librarian.refresh()
        match librarian.keys():
            case InvalidPath() as invalid:
                return invalid
            case session:
                return cls(session, librarian)

    @property
    def tree(self) -> FileTree:
        return self.session.tree

    def key(self, run: CheckRun, reads: Selection) -> Key:
        return self._key(
            run, FrozenList((Read(selection=reads, aspect=Aspect.BODY),))
        )

    def test_key(self, run: CheckRun, test: File) -> Key:
        recording = self.librarian.graph.recording(test.path)
        return self._key(
            run, reads_for_test(test, recording=recording, session=self.session)
        )

    def _key(self, run: CheckRun, reads: Sequence[Read]) -> Key:
        claim = Claim(
            holder=run,
            writes=FrozenList(),
            reads=FrozenList(reads),
            intent=Intent("check"),
        )
        return fingerprint(claim, session=self.session)
