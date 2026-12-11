from fnmatch import fnmatchcase
from typing import Final, NewType, final
lazy from collections.abc import Sequence

from std.collections import FrozenList, FrozenOrderedSet
from std.record import record

from librarian.core.tree import (
    SEPARATOR,
    InvalidSegment,
    Segment,
    parse_segment,
)

SegmentPattern = NewType("SegmentPattern", str)

ANY_DEPTH: Final = "**"
WILDCARDS: Final = FrozenOrderedSet("*?[")


@final
@record
class Fixed:
    name: Segment


@final
@record
class AnyDepth:
    pass


@final
@record
class Pattern:
    pattern: SegmentPattern


type GlobPart = Fixed | AnyDepth | Pattern


@final
@record
class Glob:
    parts: FrozenList[GlobPart]


@final
@record
class InvalidGlob:
    text: str
    segment: InvalidSegment


def _part(segment: Segment) -> GlobPart:
    if segment == ANY_DEPTH:
        return AnyDepth()
    if WILDCARDS.isdisjoint(segment):
        return Fixed(name=segment)
    return Pattern(pattern=SegmentPattern(segment))


def parse_glob(text: str) -> Glob | InvalidGlob:
    parsed = FrozenList(parse_segment(part) for part in text.split(SEPARATOR))
    match FrozenList(
        found for found in parsed if isinstance(found, InvalidSegment)
    ):
        case [first, *_]:
            return InvalidGlob(text=text, segment=first)
        case _:
            return Glob(
                parts=FrozenList(
                    _part(found) for found in parsed if isinstance(found, str)
                )
            )


def _fits(part: Fixed | Pattern, *, name: Segment) -> bool:
    match part:
        case Fixed(name=wanted):
            return name == wanted
        case _:
            return fnmatchcase(name, part.pattern)


def _matches(parts: Sequence[GlobPart], *, names: Sequence[Segment]) -> bool:
    match (parts, names):
        case ([], []):
            return True
        case ([AnyDepth()], [_, *_]):
            return True
        case ([AnyDepth(), *rest], _) if rest:
            return any(
                _matches(rest, names=names[start:])
                for start in range(len(names) + 1)
            )
        case ([Fixed() | Pattern() as part, *rest], [name, *others]):
            return _fits(part, name=name) and _matches(rest, names=others)
        case _:
            return False


def matches(glob: Glob, *, parts: Sequence[Segment]) -> bool:
    return _matches(glob.parts, names=parts)
