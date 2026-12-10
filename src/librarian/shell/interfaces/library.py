import os
from dataclasses import dataclass
from typing import final
lazy from pathlib import Path

from librarian.core.holds import fingerprint
from librarian.core.keys import KeySession
from librarian.core.tree import FileTree, InvalidPath
from librarian.shell.application import Librarian
lazy from librarian.core.holds import Claim
lazy from librarian.core.keys import Key


@final
@dataclass(frozen=True, slots=True)
class Keys:
    session: KeySession

    @classmethod
    def at(cls, repo: Path) -> Keys | InvalidPath | None:
        match Librarian.at(repo, os.environ):
            case None:
                return None
            case librarian:
                _ = librarian.refresh()
                return cls._opened(librarian.keys())

    @classmethod
    def _opened(cls, session: KeySession | InvalidPath) -> Keys | InvalidPath:
        match session:
            case InvalidPath():
                return session
            case _:
                return cls(session)

    @property
    def tree(self) -> FileTree:
        return self.session.tree

    def key(self, claim: Claim) -> Key:
        return fingerprint(claim, self.session)
