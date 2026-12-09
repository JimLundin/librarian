import hashlib
import json
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import final
lazy from collections.abc import Mapping, Sequence

from ordered.types import FrozenList, FrozenOrderedDict, FrozenOrderedSet


@final
@dataclass(frozen=True, slots=True)
class KeyReads:
    globs: FrozenList[str]
    paths: FrozenList[str]
    pins: FrozenOrderedDict[str, str]


def _matches(path: str, globs: Sequence[str]) -> bool:
    pure = PurePosixPath(path)
    return any(pure.full_match(glob) for glob in globs)


def read_paths(tracked: Sequence[str], reads: KeyReads) -> FrozenList[str]:
    listed = FrozenOrderedSet(reads.paths)
    return FrozenList(
        path
        for path in tracked
        if path in listed or _matches(path, reads.globs)
    )


def content_key(
    check: str, scope: str, files: Mapping[str, bytes], pins: Mapping[str, str]
) -> str:
    document = {
        "check": check,
        "scope": scope,
        "pins": sorted(pins.items()),
        "files": sorted(
            (path, hashlib.sha256(data).hexdigest())
            for path, data in files.items()
        ),
    }
    encoded = json.dumps(document, separators=(",", ":")).encode()
    return hashlib.sha256(encoded).hexdigest()
