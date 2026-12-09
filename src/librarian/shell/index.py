import os
import shlex
import shutil
import sys
from pathlib import Path
lazy from collections.abc import Sequence

from ordered.types import FrozenList, FrozenOrderedDict
from pydantic import TypeAdapter

from librarian.core.indexers import (
    command_for,
    configured,
    missing_message,
    wanted,
)
from librarian.core.scip import IndexMeta, decode_index, index_meta, indexable
from librarian.shell import process
from librarian.shell.files import read_optional
from librarian.shell.git import db_path, head_commit, tracked_files

INDEX_ENV = "LIBRARIAN_SCIP"
INDEXER_ENV = "LIBRARIAN_INDEXER"
META = TypeAdapter(IndexMeta)
NO_INDEXER = "no SCIP indexer found; install scip-python, scip-typescript or rust-analyzer"


class NoIndexerError(RuntimeError):
    def __init__(self) -> None:
        super().__init__(NO_INDEXER)


def index_path(root: Path) -> Path:
    override = os.environ.get(INDEX_ENV)
    return Path(override) if override else db_path(root).parent / "index.scip"


def meta_path(index: Path) -> Path:
    return index.with_name(index.name + ".json")


def write_meta(index: Path, root: Path, commit: str | None) -> IndexMeta:
    sources = FrozenOrderedDict(
        (path, data)
        for path in indexable(decode_index(index.read_bytes()))
        if (data := read_optional(root / path)) is not None
    )
    meta = index_meta(commit, sources)
    _ = meta_path(index).write_bytes(META.dump_json(meta))
    return meta


def read_meta(index: Path) -> IndexMeta:
    data = read_optional(meta_path(index))
    if data is None:
        return IndexMeta(None, FrozenList())
    return META.validate_json(data)


def detect_indexers(root: Path) -> FrozenList[str]:
    present = wanted(tracked_files(root))
    installed = FrozenList(
        indexer for indexer in present if shutil.which(indexer.executable)
    )
    _ = sys.stderr.write(
        "".join(
            missing_message(indexer)
            for indexer in present
            if indexer not in installed
        )
    )
    has_tsconfig = (root / "tsconfig.json").exists()
    return FrozenList(
        command_for(indexer, has_tsconfig=has_tsconfig) for indexer in installed
    )


def _default_commands(root: Path) -> FrozenList[str]:
    value = os.environ.get(INDEXER_ENV)
    return configured(value) if value else detect_indexers(root)


def _run_indexer(root: Path, command: str, part: Path) -> Path:
    process.stream(
        *shlex.split(
            command.format(
                project=shlex.quote(root.name), output=shlex.quote(str(part))
            )
        ),
        cwd=root,
    )
    return part


def build_index(root: Path, commands: Sequence[str] = ()) -> Path:
    chosen = FrozenList(commands) or _default_commands(root)
    if not chosen:
        raise NoIndexerError
    output = index_path(root)
    output.parent.mkdir(parents=True, exist_ok=True)
    parts = FrozenList(
        _run_indexer(root, command, output.with_name(f"{output.name}.part{i}"))
        for i, command in enumerate(chosen)
    )
    staging = output.with_suffix(".tmp")
    _ = staging.write_bytes(b"".join(part.read_bytes() for part in parts))
    _ = FrozenList(part.unlink() for part in parts)
    _ = staging.replace(output)
    _ = write_meta(output, root, head_commit(root))
    return output
