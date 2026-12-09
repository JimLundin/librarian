import os
import sys
from pathlib import Path

from librarian.core.leases import AGENT_ENV, agent_name
from librarian.shell.git import relpath

NO_AGENT = "error: pass --agent or set LIBRARIAN_AGENT"
OK = 0
REFUSED = 1


def write(text: str) -> None:
    _ = sys.stdout.write(text)


def agent(value: str | None) -> str:
    found = agent_name(value, os.environ.get(AGENT_ENV))
    if found is None:
        raise SystemExit(NO_AGENT)
    return found


def rel(root: Path, path: str) -> str:
    return relpath(root, Path.cwd() / path) or path
