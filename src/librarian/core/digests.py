from enum import StrEnum, auto
from typing import NewType, final

from std.record import record

Digest = NewType("Digest", str)


class Mode(StrEnum):
    REGULAR = auto()
    EXECUTABLE = auto()
    SYMLINK = auto()


@final
@record
class FileDigest:
    content: Digest
    mode: Mode
