import os
from dataclasses import dataclass
from typing import Protocol, final
lazy from collections.abc import Callable, Mapping, Sequence
lazy from pathlib import Path

from ordered.types import FrozenList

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
                _ = librarian.refresh()
                return cls._opened(librarian.keys(), librarian)

    @classmethod
    def _opened(
        cls, session: KeySession | InvalidPath, librarian: Application
    ) -> Keys | InvalidPath:
        match session:
            case InvalidPath():
                return session
            case _:
                return cls(session, librarian)

    @property
    def tree(self) -> FileTree:
        return self.session.tree

    def key(self, run: CheckRun, reads: Selection) -> Key:
        return self._key(run, FrozenList((Read(reads, Aspect.BODY),)))

    def test_key(self, run: CheckRun, test: File) -> Key:
        recording = self.librarian.graph.recording(test.path)
        return self._key(run, reads_for_test(test, recording, self.session))

    def _key(self, run: CheckRun, reads: Sequence[Read]) -> Key:
        claim = Claim(run, FrozenList(), FrozenList(reads), Intent("check"))
        return fingerprint(claim, self.session)
