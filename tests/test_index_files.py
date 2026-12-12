from dataclasses import replace
from fcntl import LOCK_EX, flock
from pathlib import Path
from shlex import join, split
from sys import executable
from typing import Final, final
lazy from collections.abc import Mapping, Sequence

import pytest
from std.collections import FrozenList, FrozenOrderedDict, FrozenOrderedSet
from std.record import record

from librarian.core.graph import NO_INDEX
from librarian.core.indexers import PYTHON_ENVIRONMENT, IndexPlan, Tool, plan
from librarian.core.keys import Version
from librarian.core.scip import NO_CONTENTS, IndexMeta
from librarian.shell import version
from librarian.shell.infrastructure.index import (
    CONFIG,
    ENVIRONMENT,
    PACKAGES,
    REBUILD,
    TSCONFIG_FILE,
    Detached,
    IndexFiles,
    Package,
    Process,
    ProcessIndexer,
    PyrightFile,
    PythonEnvironment,
    TsconfigFile,
    TsconfigOptions,
)
from tests.scip_fixtures import CALLER, billing_index
from tests.support import BILLING, entry
from tools.recordings import recorded

OUTPUT: Final = "--output"
VERSION: Final = Version("1.2.3")
STORED_META: Final = Path(__file__).with_name("data") / "index-meta.json"
META_SOURCE: Final = b"""\
type Ids = list[int]


class Invoice:
    def total(self, items: Ids) -> int:
        return sum(str(item) for item in items)
"""


@final
@record
class Reply:
    stdout: str = ""
    output: bytes = b""


@final
@record
class FakeStarter:
    replies: FrozenOrderedDict[Process, Reply]
    journal: Path

    def __call__(self, process: Process) -> str:
        reply = entry(self.replies, process)
        arguments = process.arguments
        with self.journal.open("a", encoding="utf-8") as journal:
            _ = journal.write(join(arguments) + "\n")
        if OUTPUT in arguments:
            target, *_ = arguments[arguments.index(OUTPUT) + 1 :]
            _ = Path(target).write_bytes(reply.output)
        return reply.stdout


@final
@record
class FakeLauncher:
    expected: Detached
    marker: Path

    def __call__(self, detached: Detached) -> None:
        assert detached == self.expected
        self.marker.touch()


def _files(tmp_path: Path) -> IndexFiles:
    return IndexFiles(path=tmp_path / "out" / "index.scip")


def _starter(
    tmp_path: Path, replies: Mapping[Process, Reply] | None = None
) -> FakeStarter:
    return FakeStarter(
        replies=FrozenOrderedDict(replies or ()), journal=tmp_path / "started"
    )


def _all_started(starter: FakeStarter) -> bool:
    journal = starter.journal
    started = journal.read_text(encoding="utf-8") if journal.exists() else ""
    return FrozenList(started.splitlines()) == FrozenList(
        join(process.arguments) for process in starter.replies
    )


def _indexer(
    tmp_path: Path, starter: FakeStarter | None = None
) -> ProcessIndexer:
    return ProcessIndexer(
        cache=tmp_path / "cache",
        workdir=tmp_path / "work",
        version=VERSION,
        start=starter or _starter(tmp_path),
    )


def _project(tmp_path: Path) -> Path:
    root = tmp_path / "proj"
    root.mkdir()
    return root


def _plan(*commands: str, setup: Sequence[str] = ()) -> IndexPlan:
    return IndexPlan(
        setup=FrozenList(setup),
        commands=FrozenList(commands),
        missing=FrozenList(),
        environment=None,
        tsconfig=None,
    )


def _recorded(files: IndexFiles) -> IndexMeta:
    assert files.path.read_bytes()
    return files.write_meta("abc", commands=(), sources=FrozenOrderedDict())


def _process(
    tmp_path: Path, root: Path, *arguments: str, captured: bool = False
) -> Process:
    return Process(
        arguments=FrozenList(arguments),
        cwd=root,
        environment=FrozenOrderedDict((
            ("npm_config_cache", str(tmp_path / "cache")),
        )),
        captured=captured,
    )


def _part(tmp_path: Path, number: int) -> str:
    return str(tmp_path / "out" / f"index.tmp.part{number}")


def test_files_sit_beside_the_database(tmp_path: Path) -> None:
    database = tmp_path / "db" / "graph.db"
    default = IndexFiles.beside(database, override=None)
    assert default == IndexFiles(path=tmp_path / "db" / "index.scip")
    assert IndexFiles.beside(database, override="") == default
    chosen = IndexFiles.beside(database, override=str(tmp_path / "x.scip"))
    assert chosen == IndexFiles(path=tmp_path / "x.scip")
    assert ProcessIndexer.beside(database) == ProcessIndexer(
        cache=tmp_path / "db" / "indexers",
        workdir=tmp_path / "db" / "scip-python",
        version=version.VERSION,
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


def test_an_index_needs_both_its_data_and_its_meta(tmp_path: Path) -> None:
    files = _files(tmp_path)
    files.path.parent.mkdir()
    assert (files.stamp(), files.built()) == (NO_INDEX, None)
    assert files.meta() == NO_CONTENTS.meta
    meta = files.write_meta(
        "abc",
        commands=(),
        sources=FrozenOrderedDict({"billing.py": b"x = 1\n"}),
    )
    assert meta.commit == "abc"
    assert (files.stamp(), files.built()) == (NO_INDEX, None)
    _ = files.path.write_bytes(billing_index())
    found = files.meta_path.stat()
    assert files.stamp() == f"{found.st_mtime_ns}:{found.st_size}"
    assert files.meta() == meta
    assert files.built() == meta


def test_meta_is_written_in_its_stored_format(tmp_path: Path) -> None:
    files = _files(tmp_path)
    files.path.parent.mkdir()
    meta = files.write_meta(
        "abc",
        commands=("index",),
        sources=FrozenOrderedDict({"billing.py": META_SOURCE}),
    )
    assert files.meta_path.read_bytes() == STORED_META.read_bytes()
    assert files.meta() == meta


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
        commands=(),
        sources=FrozenOrderedDict({
            "billing.py": BILLING.encode(),
            "caller.py": CALLER.encode(),
        }),
    )
    assert files.indexed_paths() == ("billing.py", "caller.py")
    contents = files.contents()
    assert contents.meta == meta
    assert contents.edges


def test_a_held_lock_is_busy(tmp_path: Path) -> None:
    files = _files(tmp_path)
    assert not files.busy()
    with files.lock_path.open("ab") as other:
        flock(other, LOCK_EX)
        assert files.busy()
    assert not files.busy()


def test_a_build_joins_each_command_part_into_the_index(tmp_path: Path) -> None:
    files = _files(tmp_path)
    root = _project(tmp_path)
    starter = _starter(
        tmp_path,
        FrozenOrderedDict({
            _process(tmp_path, root, "setup", "--fast"): Reply(),
            _process(
                tmp_path, root, "first", "proj", OUTPUT, _part(tmp_path, 0)
            ): Reply(output=b"one"),
            _process(
                tmp_path, root, "second", OUTPUT, _part(tmp_path, 1)
            ): Reply(output=b"two"),
        }),
    )
    meta = files.build(
        root,
        plan=_plan(
            "first {project} --output {output}",
            "second --output {output}",
            setup=("setup --fast",),
        ),
        indexer=_indexer(tmp_path, starter),
        record=lambda: _recorded(files),
    )
    assert meta is not None
    assert files.built() == meta
    assert files.path.read_bytes() == b"onetwo"
    assert _all_started(starter)
    assert sorted(path.name for path in files.path.parent.iterdir()) == [
        "index.scip",
        "index.scip.json",
        "index.scip.lock",
    ]
    assert not files.busy()


def test_a_build_links_the_checkout_beside_its_python_environment(
    tmp_path: Path,
) -> None:
    files = _files(tmp_path)
    root = _project(tmp_path)
    work = (tmp_path / "work").resolve()
    environment = PythonEnvironment(
        paths=FrozenList((f"{root.resolve()}/src", "/elsewhere")),
        packages=FrozenList((
            Package(name="dep", version="1.0", files=FrozenList(("dep.py",))),
        )),
    )
    starter = _starter(
        tmp_path,
        FrozenOrderedDict({
            _process(tmp_path, root, "environment", captured=True): Reply(
                stdout=ENVIRONMENT.dump_json(environment).decode()
            ),
            _process(
                tmp_path, root, "index", str(work), OUTPUT, _part(tmp_path, 0)
            ): Reply(output=b"index"),
        }),
    )
    chosen = IndexPlan(
        setup=FrozenList(),
        commands=FrozenList(("index {workdir} --output {output}",)),
        missing=FrozenList(),
        environment="environment",
        tsconfig=None,
    )
    _ = files.build(
        root,
        plan=chosen,
        indexer=_indexer(tmp_path, starter),
        record=lambda: _recorded(files),
    )
    assert _all_started(starter)
    assert (work / "checkout").resolve() == root.resolve()
    assert CONFIG.validate_json(
        (work / "pyrightconfig.json").read_bytes()
    ) == PyrightFile(
        python_version="3.12",
        include=FrozenList(("checkout",)),
        extra_paths=FrozenList(("checkout", "checkout/src")),
    )
    assert (
        PACKAGES.validate_json((work / "environment.json").read_bytes())
        == environment.packages
    )


def test_a_build_without_commands_runs_and_records_nothing(
    tmp_path: Path,
) -> None:
    files = _files(tmp_path)
    starter = _starter(tmp_path)
    assert (
        files.build(
            _project(tmp_path),
            plan=_plan(setup=("setup",)),
            indexer=_indexer(tmp_path, starter),
            record=lambda: _recorded(files),
        )
        is None
    )
    assert not starter.journal.exists()
    assert not files.path.exists()


def _failing(process: Process) -> str:
    program, *_ = process.arguments
    raise ChildProcessError(program)


def test_a_failing_command_fails_the_build(tmp_path: Path) -> None:
    files = _files(tmp_path)
    indexer = ProcessIndexer(
        cache=tmp_path / "cache",
        workdir=tmp_path / "work",
        version=VERSION,
        start=_failing,
    )
    with pytest.raises(ChildProcessError, match="false"):
        _ = files.build(
            _project(tmp_path),
            plan=_plan("false"),
            indexer=indexer,
            record=lambda: _recorded(files),
        )
    assert not files.path.exists()


def _built(
    tmp_path: Path, root: Path, chosen: IndexPlan, starter: FakeStarter
) -> bytes:
    files = _files(tmp_path)
    _ = files.build(
        root,
        plan=chosen,
        indexer=_indexer(tmp_path, starter),
        record=lambda: _recorded(files),
    )
    assert _all_started(starter)
    return files.path.read_bytes()


def test_scip_python_runs_in_the_uv_environment_on_the_linked_checkout(
    tmp_path: Path,
) -> None:
    root = _project(tmp_path)
    work = str((tmp_path / "work").resolve())
    chosen = plan(
        ("pkg/mod.py",),
        installed=FrozenOrderedSet((Tool.NPX,)),
        has_tsconfig=False,
        has_uv_lock=True,
    )
    package = recorded("package").index
    uv = ("uv", "run", "--frozen", "--all-packages")
    starter = _starter(
        tmp_path,
        FrozenOrderedDict({
            _process(
                tmp_path, root, *uv, *split(PYTHON_ENVIRONMENT), captured=True
            ): Reply(
                stdout=ENVIRONMENT.dump_json(
                    PythonEnvironment(
                        paths=FrozenList((f"{root.resolve()}/src",)),
                        packages=FrozenList(),
                    )
                ).decode()
            ),
            _process(
                tmp_path,
                root,
                *uv,
                "npx",
                "--yes",
                "@sourcegraph/scip-python@0.6.8",
                "index",
                "--cwd",
                work,
                "--target-only",
                f"{work}/checkout",
                "--project-name",
                "proj",
                "--project-version",
                "1.2.3",
                OUTPUT,
                _part(tmp_path, 0),
                "--quiet",
                "--environment",
                f"{work}/environment.json",
            ): Reply(output=package),
        }),
    )
    assert _built(tmp_path, root, chosen, starter) == package


def test_scip_typescript_reads_an_inferred_tsconfig_from_the_workdir(
    tmp_path: Path,
) -> None:
    root = _project(tmp_path)
    work = (tmp_path / "work").resolve()
    chosen = plan(
        ("web/app.ts",),
        installed=FrozenOrderedSet((Tool.NPX,)),
        has_tsconfig=False,
        has_uv_lock=False,
    )
    starter = _starter(
        tmp_path,
        FrozenOrderedDict({
            _process(
                tmp_path,
                root,
                "npx",
                "--yes",
                "@sourcegraph/scip-typescript@0.6.2",
                "index",
                OUTPUT,
                _part(tmp_path, 0),
                f"{work}/tsconfig.json",
            ): Reply(output=b"typescript")
        }),
    )
    assert _built(tmp_path, root, chosen, starter) == b"typescript"
    assert TSCONFIG_FILE.validate_json(
        (work / "tsconfig.json").read_bytes()
    ) == TsconfigFile(
        compiler_options=TsconfigOptions(
            allow_js=False,
            type_roots=FrozenList((f"{root.resolve()}/node_modules/@types",)),
        ),
        include=FrozenList((f"{root.resolve()}/**/*",)),
    )
    assert not (root / "tsconfig.json").exists()


def test_rust_analyzer_is_installed_into_the_stable_toolchain_first(
    tmp_path: Path,
) -> None:
    root = _project(tmp_path)
    chosen = plan(
        ("Cargo.toml",),
        installed=FrozenOrderedSet((Tool.RUSTUP,)),
        has_tsconfig=False,
        has_uv_lock=False,
    )
    starter = _starter(
        tmp_path,
        FrozenOrderedDict({
            _process(
                tmp_path,
                root,
                "rustup",
                "component",
                "add",
                "--toolchain",
                "stable",
                "rust-analyzer",
            ): Reply(),
            _process(
                tmp_path,
                root,
                "rustup",
                "run",
                "stable",
                "rust-analyzer",
                "scip",
                ".",
                OUTPUT,
                _part(tmp_path, 0),
            ): Reply(output=b"rust"),
        }),
    )
    assert _built(tmp_path, root, chosen, starter) == b"rust"


def test_a_rebuild_launches_the_rebuild_module_with_its_log(
    tmp_path: Path,
) -> None:
    files = _files(tmp_path)
    root = _project(tmp_path)
    marker = tmp_path / "launched"
    launcher = FakeLauncher(
        expected=Detached(
            arguments=FrozenList((executable, "-m", REBUILD, str(root))),
            log=files.log_path,
            environment=FrozenOrderedDict((("LIBRARIAN_INDEXER", "index"),)),
        ),
        marker=marker,
    )
    assert replace(files, launch=launcher).rebuild(
        root, environment=FrozenOrderedDict({"LIBRARIAN_INDEXER": "index"})
    )
    assert marker.exists()
