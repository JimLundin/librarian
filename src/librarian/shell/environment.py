from importlib import metadata
from pathlib import Path
from typing import Final

from std.collections import FrozenList

from librarian.core.lockfiles import Distribution

VENV: Final = ".venv"
DIST_INFO: Final = "lib/python*/site-packages/*.dist-info"


def _installed(found: metadata.Distribution) -> Distribution:
    names = found.read_text("top_level.txt")
    return Distribution(
        name=found.name,
        top_level=FrozenList(names.splitlines()) if names is not None else None,
        files=FrozenList(str(path) for path in found.files or ()),
    )


def installed(root: Path) -> FrozenList[Distribution]:
    return FrozenList(
        _installed(metadata.PathDistribution(found))
        for found in (root / VENV).glob(DIST_INFO)
    )
