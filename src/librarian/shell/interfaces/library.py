import os
from dataclasses import dataclass
from typing import final
lazy from pathlib import Path

from librarian.core.tree import InvalidPath
from librarian.shell.application import Librarian
lazy from librarian.core.keys import Reads
lazy from librarian.core.tree import FileTree


@final
@dataclass(frozen=True, slots=True)
class Keys:
    librarian: Librarian
    tree: FileTree

    @classmethod
    def at(cls, repo: Path) -> Keys | InvalidPath | None:
        match Librarian.at(repo, os.environ):
            case None:
                return None
            case librarian:
                _ = librarian.refresh()
                return cls._opened(librarian)

    @classmethod
    def _opened(cls, librarian: Librarian) -> Keys | InvalidPath:
        match librarian.checkout.tree():
            case InvalidPath() as invalid:
                return invalid
            case tree:
                return cls(librarian, tree)

    def key(self, check: str, scope: str, reads: Reads) -> str:
        return self.librarian.key(check, scope, reads, self.tree)
