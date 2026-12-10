import sys
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from shutil import copytree
from tempfile import TemporaryDirectory
from typing import Final, TypedDict, final
lazy from collections.abc import Sequence

from ordered.types import FrozenList
from pydantic import TypeAdapter
from pygit2 import Signature, init_repository

from librarian.core.indexers import plan
from librarian.core.scip import fields
from librarian.shell.infrastructure.index import ProcessIndexer, available
lazy from librarian.core.wire import Listed

DATA: Final = Path(__file__).resolve().parent.parent / "tests" / "data"
REPOS: Final = DATA / "repos"
INDEXES: Final = DATA / "indexes"
RERECORD: Final = "uv run python -m tools.record_indexes"
METADATA: Final = 1
TOOL_INFO: Final = 2
TOOL_NAME: Final = 1
TOOL_VERSION: Final = 2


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


def _texts(data: bytes, *numbers: int) -> FrozenList[bytes]:
    return FrozenList(
        field.value
        for field in fields(data)
        if field.number in numbers and isinstance(field.value, bytes)
    )


def _tool(info: bytes) -> Tool:
    name = _texts(info, TOOL_NAME)
    version = _texts(info, TOOL_VERSION)
    return {
        "name": b"".join(name).decode(),
        "version": b"".join(version).decode(),
    }


def _tools(index: bytes) -> FrozenList[Tool]:
    return FrozenList(
        _tool(info)
        for metadata in _texts(index, METADATA)
        for info in _texts(metadata, TOOL_INFO)
    )


def recorded(
    name: str, repos: Path = REPOS, indexes: Path = INDEXES
) -> Recorded:
    recording = RECORDING.validate_json((indexes / f"{name}.json").read_bytes())
    if recording["repo"] != repo_digest(repos / name):
        raise StaleRecordingError(name)
    return Recorded(
        (indexes / f"{name}.scip").read_bytes(), recording["commands"]
    )


def _committed(root: Path) -> None:
    repository = init_repository(root)
    repository.index.add_all()
    repository.index.write()
    author = Signature("recorder", "recorder@example.com")
    _ = repository.create_commit(
        "HEAD", author, author, "record", repository.index.write_tree(), []
    )


def _record(repo: Path, scratch: Path) -> None:
    root = scratch / repo.name
    _ = copytree(repo, root)
    _committed(root)
    files = FrozenList(
        path.relative_to(repo).as_posix()
        for path in repo.rglob("*")
        if path.is_file()
    )
    chosen = plan(
        files,
        available(),
        has_tsconfig=(root / "tsconfig.json").exists(),
        has_uv_lock=(root / "uv.lock").exists(),
    )
    output = scratch / "index.scip"
    ProcessIndexer.beside(root / ".git" / "librarian" / "graph.db").index(
        root, chosen, output
    )
    index = output.read_bytes()
    recording: Recording = {
        "repo": repo_digest(repo),
        "commands": chosen.commands,
        "indexers": _tools(index),
    }
    INDEXES.mkdir(parents=True, exist_ok=True)
    _ = (INDEXES / f"{repo.name}.scip").write_bytes(index)
    _ = (INDEXES / f"{repo.name}.json").write_bytes(
        RECORDING.dump_json(recording, indent=2) + b"\n"
    )


def main(names: Sequence[str]) -> int:
    repos = (
        FrozenList(REPOS / name for name in names)
        if names
        else FrozenList(
            sorted(path for path in REPOS.iterdir() if path.is_dir())
        )
    )
    for repo in repos:
        with TemporaryDirectory() as scratch:
            _record(repo, Path(scratch))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
