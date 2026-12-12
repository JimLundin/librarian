from itertools import chain
from typing import assert_never, final

from std.collections import FrozenList, FrozenOrderedSet
from std.record import record


@final
@record
class Replace:
    pass


@final
@record
class Accumulate:
    pass


type Merge = Replace | Accumulate


@final
@record
class Kind:
    name: str
    merge: Merge


@final
@record
class Synced:
    kinds: FrozenList[Kind]


@final
@record
class Refused:
    kind: Kind
    reason: str


def _every_line(ours: str, *, theirs: str) -> str:
    lines = FrozenOrderedSet(chain(ours.splitlines(), theirs.splitlines()))
    return "".join(f"{line}\n" for line in sorted(lines))


def merged(
    merge: Merge, *, base: str | None, ours: str | None, theirs: str | None
) -> str | None:
    if theirs is None or theirs == ours:
        return ours
    if theirs == base:
        return ours
    if ours == base or ours is None:
        return theirs
    match merge:
        case Replace():
            return theirs
        case Accumulate():
            return _every_line(ours, theirs=theirs)
        case _:
            assert_never(merge)
