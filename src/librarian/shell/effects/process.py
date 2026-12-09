import os
import subprocess
from typing import Final
lazy from collections.abc import Mapping
lazy from pathlib import Path

from ordered.types import FrozenOrderedDict

INHERITED: Final = FrozenOrderedDict[str, str]()
LOG_FLAGS: Final = os.O_WRONLY | os.O_CREAT | os.O_APPEND
LOG_MODE: Final = 0o644


def stream(
    *arguments: str, cwd: Path, environment: Mapping[str, str] = INHERITED
) -> None:
    _ = subprocess.run(
        arguments, cwd=cwd, check=True, env={**os.environ, **environment}
    )


def detach(executable: str, *arguments: str, log: Path) -> int:
    return os.posix_spawn(
        executable,
        (executable, *arguments),
        os.environ,
        file_actions=(
            (os.POSIX_SPAWN_OPEN, 0, os.devnull, os.O_RDONLY, 0),
            (os.POSIX_SPAWN_OPEN, 1, str(log), LOG_FLAGS, LOG_MODE),
            (os.POSIX_SPAWN_DUP2, 1, 2),
        ),
        setpgroup=0,
    )


def alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True
