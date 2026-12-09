import os
import sys
from pathlib import Path
from typing import Final
lazy from collections.abc import Sequence

from librarian.core.indexers import missing_message
from librarian.shell.application import Librarian

OK: Final = 0
USAGE: Final = (
    "usage: python -m librarian.shell.interfaces.rebuild <repository>"
)
NOT_A_REPOSITORY: Final = "librarian: not inside a git repository"


def _rebuild(root: Path) -> int:
    match Librarian.at(root, os.environ):
        case None:
            raise SystemExit(NOT_A_REPOSITORY)
        case librarian:
            missing = librarian.build_index().missing
            _ = sys.stderr.write("".join(map(missing_message, missing)))
            return OK


def main(arguments: Sequence[str]) -> int:
    match arguments:
        case [_, root]:
            return _rebuild(Path(root))
        case _:
            raise SystemExit(USAGE)


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
