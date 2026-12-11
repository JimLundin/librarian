from importlib import metadata
from pathlib import Path
from typing import Final
lazy from collections.abc import Sequence

from std.collections import FrozenList

from librarian.core.lockfiles import (
    Distribution,
    Environment,
    module_distributions,
)

VENV: Final = ".venv"
DIST_INFO: Final = "lib/python*/site-packages/*.dist-info"


def _installed(found: metadata.Distribution) -> Distribution:
    names = found.read_text("top_level.txt")
    return Distribution(
        name=found.name,
        top_level=FrozenList(names.splitlines()) if names is not None else None,
        files=FrozenList(str(path) for path in found.files or ()),
    )


def dist_infos(root: Path) -> FrozenList[str]:
    return FrozenList(
        sorted(
            str(found.relative_to(root))
            for found in (root / VENV).glob(DIST_INFO)
        )
    )


def environment(root: Path, *, listing: Sequence[str]) -> Environment:
    return Environment(
        listing=FrozenList(listing),
        modules=module_distributions(
            FrozenList(
                _installed(metadata.PathDistribution(root / found))
                for found in listing
            )
        ),
    )
