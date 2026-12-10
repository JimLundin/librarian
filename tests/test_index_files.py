import fcntl
import os
import shutil
from contextlib import contextmanager
from typing import Final
lazy from collections.abc import Generator, Sequence
lazy from pathlib import Path

import pytest
from ordered.types import FrozenList, FrozenOrderedDict, FrozenOrderedSet

from librarian.core.graph import NO_INDEX
from librarian.core.indexers import IndexPlan, PyrightConfig, Tool
from librarian.core.scip import NO_CONTENTS, IndexMeta
from librarian.shell.application import INDEXER_ENV
from librarian.shell.infrastructure.index import (
    CONFIG,
    IndexFiles,
    ProcessIndexer,
    available,
)
from tests.scip_fixtures import CALLER, billing_index
from tests.support import BILLING, librarian_at, settled

ECHO: Final = 'sh -c \'printf %s "$0" > "$1"\' {project} {output}'
WHERE: Final = 'sh -c \'printf %s "$PWD" > "$0"\' {output}'
IN_WORKDIR: Final = 'sh -c \'printf %s "$0" > "$1"\' {workdir} {output}'
SEARCH: Final = 'sh -c \'printf "%s\\n" "$PWD/src" /elsewhere\''
SETUP: Final = "sh -c 'printf %s \"$npm_config_cache:$HOME\" > setup.txt'"


def _files(tmp_path: Path) -> IndexFiles:
    return IndexFiles(tmp_path / "out" / "index.scip")


def _indexer(tmp_path: Path) -> ProcessIndexer:
    return ProcessIndexer(tmp_path / "cache", tmp_path / "work")


def _project(tmp_path: Path) -> Path:
    root = tmp_path / "proj"
    root.mkdir()
    return root


def _plan(*commands: str, setup: Sequence[str] = ()) -> IndexPlan:
    return IndexPlan(
        FrozenList(setup), FrozenList(commands), FrozenList(), None
    )


def _recorded(files: IndexFiles) -> IndexMeta:
    assert files.path.read_bytes()
    return files.write_meta("abc", (), {})


def test_files_sit_beside_the_database(tmp_path: Path) -> None:
    database = tmp_path / "db" / "graph.db"
    default = IndexFiles.beside(database, None)
    assert default == IndexFiles(tmp_path / "db" / "index.scip")
    assert IndexFiles.beside(database, "") == default
    chosen = IndexFiles.beside(database, str(tmp_path / "x.scip"))
    assert chosen == IndexFiles(tmp_path / "x.scip")
    assert ProcessIndexer.beside(database) == ProcessIndexer(
        tmp_path / "db" / "indexers", tmp_path / "db" / "scip-python"
    )


def test_side_files_are_named_after_the_index(tmp_path: Path) -> None:
    files = _files(tmp_path)
    out = tmp_path / "out"
    assert files.meta_path == out / "index.scip.json"
    assert files.lock_path == out / "index.scip.lock"
    assert files.log_path == out / "index.scip.log"
    assert _indexer(tmp_path).environment == FrozenOrderedDict((
        ("npm_config_cache", str(tmp_path / "cache")),
    ))


def test_available_tools_are_the_ones_on_the_path() -> None:
    assert available() == FrozenOrderedSet(
        tool for tool in Tool if shutil.which(tool) is not None
    )


def test_an_index_needs_both_its_data_and_its_meta(tmp_path: Path) -> None:
    files = _files(tmp_path)
    files.path.parent.mkdir()
    assert (files.stamp(), files.built()) == (NO_INDEX, None)
    assert files.meta() == NO_CONTENTS.meta
    meta = files.write_meta("abc", (), {"billing.py": b"x = 1\n"})
    assert meta.commit == "abc"
    assert (files.stamp(), files.built()) == (NO_INDEX, None)
    _ = files.path.write_bytes(billing_index())
    found = files.meta_path.stat()
    assert files.stamp() == f"{found.st_mtime_ns}:{found.st_size}"
    assert files.meta() == meta
    assert files.built() == meta


def test_meta_that_does_not_decode_counts_as_no_index(tmp_path: Path) -> None:
    files = _files(tmp_path)
    files.path.parent.mkdir()
    _ = files.path.write_bytes(billing_index())
    _ = files.meta_path.write_bytes(b'{"commit": "abc", "files": []}')
    assert files.built() is None
    assert files.meta() == NO_CONTENTS.meta


def test_contents_decode_the_index_with_its_meta(tmp_path: Path) -> None:
    files = _files(tmp_path)
    assert files.contents() == NO_CONTENTS
    files.path.parent.mkdir()
    _ = files.path.write_bytes(billing_index())
    meta = files.write_meta(
        "abc",
        (),
        {"billing.py": BILLING.encode(), "caller.py": CALLER.encode()},
    )
    assert files.indexed_paths() == ("billing.py", "caller.py")
    contents = files.contents()
    assert contents.meta == meta
    assert contents.edges


def test_a_held_lock_is_busy(tmp_path: Path) -> None:
    files = _files(tmp_path)
    assert not files.busy()
    with files.lock_path.open("ab") as other:
        fcntl.flock(other, fcntl.LOCK_EX)
        assert files.busy()
    assert not files.busy()


def test_a_build_joins_each_command_part_into_the_index(tmp_path: Path) -> None:
    files = _files(tmp_path)
    root = _project(tmp_path)
    meta = files.build(
        root,
        _plan(ECHO, WHERE, setup=(SETUP,)),
        _indexer(tmp_path),
        lambda: _recorded(files),
    )
    assert meta is not None
    assert files.built() == meta
    assert files.path.read_bytes() == b"proj" + str(root).encode()
    home = os.environ.get("HOME", "")
    assert (root / "setup.txt").read_text(encoding="utf-8") == (
        f"{tmp_path / 'cache'}:{home}"
    )
    assert sorted(path.name for path in files.path.parent.iterdir()) == [
        "index.scip",
        "index.scip.json",
        "index.scip.lock",
    ]
    assert not files.busy()


def test_a_build_links_the_checkout_beside_a_pyright_config(
    tmp_path: Path,
) -> None:
    files = _files(tmp_path)
    root = _project(tmp_path)
    chosen = IndexPlan(
        FrozenList(), FrozenList((IN_WORKDIR,)), FrozenList(), SEARCH
    )
    _ = files.build(root, chosen, _indexer(tmp_path), lambda: _recorded(files))
    work = (tmp_path / "work").resolve()
    assert files.path.read_bytes() == str(work).encode()
    assert (work / "checkout").resolve() == root.resolve()
    assert CONFIG.validate_json(
        (work / "pyrightconfig.json").read_bytes()
    ) == PyrightConfig(
        pythonVersion="3.12",
        include=FrozenList(("checkout",)),
        extraPaths=FrozenList(("checkout", "checkout/src")),
    )


def test_a_build_without_commands_runs_and_records_nothing(
    tmp_path: Path,
) -> None:
    files = _files(tmp_path)
    root = _project(tmp_path)
    assert (
        files.build(
            root,
            _plan(setup=(SETUP,)),
            _indexer(tmp_path),
            lambda: _recorded(files),
        )
        is None
    )
    assert not (root / "setup.txt").exists()
    assert not files.path.exists()


def test_a_failing_command_fails_the_build(tmp_path: Path) -> None:
    files = _files(tmp_path)
    with pytest.raises(Exception, match="non-zero exit status 1"):
        _ = files.build(
            _project(tmp_path),
            _plan("false"),
            _indexer(tmp_path),
            lambda: _recorded(files),
        )
    assert not files.path.exists()


def _probe(tmp_path: Path) -> str:
    built = tmp_path / "built.scip"
    _ = built.write_bytes(billing_index())
    probe = tmp_path / "probe.sh"
    _ = probe.write_text(
        f"""\
echo out
echo err >&2
readlink /proc/$$/fd/0 > {tmp_path / "stdin"}
read -r _ _ _ _ group _ < /proc/$$/stat
echo "$group" > {tmp_path / "group"}
cp {built} "$1"
""",
        encoding="utf-8",
    )
    return f"sh {probe} {{output}}"


def _mode(path: Path) -> int:
    return path.stat().st_mode & 0o777


@contextmanager
def _piped_stdin() -> Generator[None]:
    saved = os.dup(0)
    read, write = os.pipe()
    _ = os.dup2(read, 0)
    try:
        yield
    finally:
        _ = os.dup2(saved, 0)
        os.close(saved)
        os.close(read)
        os.close(write)


def test_a_rebuild_runs_detached_with_its_output_in_the_log(
    repo: Path, tmp_path: Path
) -> None:
    files = librarian_at(repo).index
    reference = tmp_path / "reference"
    os.close(os.open(reference, os.O_WRONLY | os.O_CREAT, 0o644))
    with _piped_stdin():
        assert files.rebuild(repo, {INDEXER_ENV: _probe(tmp_path)})
    assert settled(files)
    assert files.log_path.read_text(encoding="utf-8") == "out\nerr\n"
    assert _mode(files.log_path) == _mode(reference)
    assert (tmp_path / "stdin").read_text(encoding="utf-8") == "/dev/null\n"
    group = (tmp_path / "group").read_text(encoding="utf-8")
    assert group != f"{os.getpgrp()}\n"


def test_a_rebuild_appends_to_the_log(repo: Path, tmp_path: Path) -> None:
    files = librarian_at(repo).index
    files.log_path.parent.mkdir(parents=True, exist_ok=True)
    _ = files.log_path.write_text("before\n", encoding="utf-8")
    assert files.rebuild(repo, {INDEXER_ENV: _probe(tmp_path)})
    assert settled(files)
    assert files.log_path.read_text(encoding="utf-8") == "before\nout\nerr\n"
