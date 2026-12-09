import os
import subprocess
from typing import Final
lazy from collections.abc import Mapping
lazy from pathlib import Path

from ordered.types import FrozenOrderedDict

INHERITED: Final = FrozenOrderedDict[str, str]()


def stream(
    *arguments: str, cwd: Path, environment: Mapping[str, str] = INHERITED
) -> None:
    _ = subprocess.run(
        arguments, cwd=cwd, check=True, env={**os.environ, **environment}
    )
