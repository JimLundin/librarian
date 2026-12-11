from fnmatch import fnmatchcase
from typing import Final
lazy from collections.abc import Sequence

from librarian.core.tree import SEPARATOR, normalized

ANY_DEPTH: Final = "**"


def _matches(pattern: Sequence[str], *, parts: Sequence[str]) -> bool:
    match (pattern, parts):
        case ([], []):
            return True
        case ([first, *rest], _) if first == ANY_DEPTH:
            return any(
                _matches(rest, parts=parts[start:])
                for start in range(len(parts) + 1)
            )
        case ([first, *rest], [name, *others]):
            return fnmatchcase(name, first) and _matches(rest, parts=others)
        case _:
            return False


def globbed(parts: Sequence[str], *, base: str, globs: Sequence[str]) -> bool:
    return any(
        _matches(
            normalized(f"{base}{SEPARATOR}{glob}").split(SEPARATOR), parts=parts
        )
        for glob in globs
    )
