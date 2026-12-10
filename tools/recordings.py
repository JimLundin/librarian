from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from typing import Final, TypedDict, final

from ordered.types import FrozenList
from pydantic import TypeAdapter

from librarian.core.wire import Listed

DATA: Final = Path(__file__).resolve().parent.parent / "tests" / "data"
REPOS: Final = DATA / "repos"
INDEXES: Final = DATA / "indexes"
RERECORD: Final = "uv run python -m tools.record_indexes"


class Tool(TypedDict, closed=True):
    name: str
    version: str


class Recording(TypedDict, closed=True):
    repo: str
    commands: Listed[str]
    indexers: Listed[Tool]


RECORDING: Final = TypeAdapter(Recording)


@final
class StaleRecordingError(AssertionError):
    def __init__(self, name: str) -> None:
        super().__init__(
            f"the recorded index of tests/data/repos/{name} is stale; rerecord it with: {RERECORD} {name}"
        )


@final
@dataclass(frozen=True, slots=True)
class Recorded:
    index: bytes
    commands: FrozenList[str]


def repo_digest(repo: Path) -> str:
    digest = sha256()
    for path in sorted(
        (path for path in repo.rglob("*") if path.is_file()),
        key=lambda path: path.relative_to(repo).as_posix(),
    ):
        name = path.relative_to(repo).as_posix().encode()
        content = path.read_bytes()
        digest.update(len(name).to_bytes(8) + name)
        digest.update(len(content).to_bytes(8) + content)
    return digest.hexdigest()


def recorded(
    name: str, repos: Path = REPOS, indexes: Path = INDEXES
) -> Recorded:
    recording = RECORDING.validate_json((indexes / f"{name}.json").read_bytes())
    if recording["repo"] != repo_digest(repos / name):
        raise StaleRecordingError(name)
    return Recorded(
        (indexes / f"{name}.scip").read_bytes(), recording["commands"]
    )
