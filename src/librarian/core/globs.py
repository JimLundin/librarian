from enum import Enum, auto
from fnmatch import fnmatchcase
from typing import Final, assert_never
lazy from collections.abc import Sequence

from std.collections import FrozenList

from librarian.core.tree import SEPARATOR, normalized

ANY_DEPTH: Final = "**"
NEGATION: Final = "!"


class Reading(Enum):
    SEGMENTS = auto()
    WIDE = auto()


def _widths(reading: Reading, *, count: int) -> range:
    match reading:
        case Reading.SEGMENTS:
            return range(1, min(count, 1) + 1)
        case Reading.WIDE:
            return range(1, count + 1)
        case _:
            assert_never(reading)


def _matches(
    pattern: Sequence[str], *, parts: Sequence[str], reading: Reading
) -> bool:
    match (pattern, parts):
        case ([], []):
            return True
        case ([first, *rest], _) if first == ANY_DEPTH:
            return any(
                _matches(rest, parts=parts[start:], reading=reading)
                for start in range(len(parts) + 1)
            )
        case ([first, *rest], _):
            return any(
                fnmatchcase(SEPARATOR.join(parts[:width]), first)
                and _matches(rest, parts=parts[width:], reading=reading)
                for width in _widths(reading, count=len(parts))
            )
        case _:
            return False


def _anchored(glob: str, *, base: str) -> FrozenList[str]:
    return FrozenList(normalized(f"{base}{SEPARATOR}{glob}").split(SEPARATOR))


def _patterns(
    glob: str, *, base: str, reading: Reading
) -> FrozenList[FrozenList[str]]:
    match reading:
        case Reading.WIDE if glob.startswith(NEGATION):
            return FrozenList((FrozenList((ANY_DEPTH,)),))
        case Reading.WIDE if SEPARATOR not in glob:
            return FrozenList((
                _anchored(glob, base=base),
                _anchored(f"{ANY_DEPTH}{SEPARATOR}{glob}", base=base),
            ))
        case Reading.WIDE | Reading.SEGMENTS:
            return FrozenList((_anchored(glob, base=base),))
        case _:
            assert_never(reading)


def globbed(
    parts: Sequence[str], *, base: str, globs: Sequence[str], reading: Reading
) -> bool:
    return any(
        _matches(pattern, parts=parts, reading=reading)
        for glob in globs
        for pattern in _patterns(glob, base=base, reading=reading)
    )
