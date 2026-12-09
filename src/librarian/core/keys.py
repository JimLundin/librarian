import hashlib
import json
from dataclasses import dataclass, field
from typing import final
lazy from collections.abc import Mapping

from ordered.types import FrozenOrderedDict

lazy from librarian.core.selection import Selection


@final
@dataclass(frozen=True, slots=True)
class Reads:
    selection: Selection
    pins: FrozenOrderedDict[str, str]
    digests: FrozenOrderedDict[str, str] = field(
        default_factory=FrozenOrderedDict[str, str]
    )


def content_key(
    check: str,
    scope: str,
    files: Mapping[str, bytes],
    pins: Mapping[str, str],
    digests: Mapping[str, str],
) -> str:
    document = {
        "check": check,
        "scope": scope,
        "pins": sorted(pins.items()),
        "digests": sorted(digests.items()),
        "files": sorted(
            (path, hashlib.sha256(data).hexdigest())
            for path, data in files.items()
        ),
    }
    encoded = json.dumps(document, separators=(",", ":")).encode()
    return hashlib.sha256(encoded).hexdigest()
