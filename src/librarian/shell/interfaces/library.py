import os
from dataclasses import dataclass, field
from typing import final
lazy from pathlib import Path

from ordered.types import FrozenList, FrozenOrderedDict

from librarian.core.keys import KeyReads
from librarian.shell.application import Librarian


@final
@dataclass(frozen=True, slots=True)
class Reads:
    files: FrozenList[str]
    modules: FrozenList[str]
    tests_that_reach: bool
    pins: FrozenOrderedDict[str, str]
    digests: FrozenOrderedDict[str, str] = field(
        default_factory=FrozenOrderedDict[str, str]
    )


@final
@dataclass(frozen=True, slots=True)
class Keys:
    librarian: Librarian

    @classmethod
    def at(cls, repo: Path) -> Keys | None:
        match Librarian.at(repo, os.environ):
            case None:
                return None
            case librarian:
                _ = librarian.refresh()
                return cls(librarian)

    def key(self, check: str, scope: str, reads: Reads) -> str:
        return self.librarian.key(
            check,
            scope,
            KeyReads(
                reads.files,
                reads.modules,
                reads.pins,
                tests_that_reach=reads.tests_that_reach,
                digests=reads.digests,
            ),
        )
