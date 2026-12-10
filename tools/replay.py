from collections.abc import Container, Mapping, Sequence
from dataclasses import dataclass, field, replace
from fnmatch import fnmatchcase
from heapq import nlargest
from itertools import batched
from os import environ, killpg
from pathlib import Path
from re import compile as pattern
from shutil import rmtree, which
from signal import SIGKILL
from statistics import median
from subprocess import STDOUT, Popen, TimeoutExpired
from sys import argv, stdout
from tempfile import mkdtemp
from time import monotonic
from typing import Final, assert_never, final

from ordered.types import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
    OrderedSet,
)
from pydantic import TypeAdapter

from librarian.core.holds import CheckRun
from librarian.core.indexers import INDEXERS, IndexPlan
from librarian.core.keys import CheckName, Key, Scope, Tool, Version
from librarian.core.tree import (
    File,
    FileTree,
    InvalidPath,
    Language,
    RepoPath,
    Role,
    read_path,
)
from librarian.core.wire import Listed
from librarian.shell.application import DB_ENV, Librarian, index_stale, record
from librarian.shell.infrastructure.index import Indexer
from librarian.shell.interfaces.library import Keys
from tools.replay_recorder import DUMP_ENV, RECORDER_ENV

USAGE: Final = (
    "usage: uv run python -m tools.replay"
    " [--commits N] [--budget SECONDS] [--commit-limit SECONDS]\n"
)
COMMITS: Final = "--commits"
BUDGET: Final = "--budget"
COMMIT_LIMIT: Final = "--commit-limit"
FLAGS: Final = FrozenOrderedSet((COMMITS, BUDGET, COMMIT_LIMIT))
TEST_FILE: Final = "test_*.py"
FAILED: Final = FrozenList(("FAILED ", "ERROR "))
NODE_SEPARATOR: Final = "::"
REASON_SEPARATOR: Final = " - "
RAN_TO_END: Final = FrozenOrderedSet((0, 1))
SYNCED: Final = FrozenOrderedSet((0,))
NO_EXTRA: Final = FrozenOrderedDict[str, str]()
PYTEST: Final = FrozenList((
    "uv",
    "run",
    "--frozen",
    "-q",
    "pytest",
    "-q",
    "-rfE",
    "-p",
    "no:cacheprovider",
    "--durations=0",
    "--durations-min=0",
))
DURATION: Final = pattern(
    r"(\d+(?:\.\d+)?)s (?:setup|call|teardown) +([^\s:]+)::"
)
SLOWEST: Final = 5
RECORDING: Final = FrozenList(("-p", "replay_recorder"))
RECORDER_FILE: Final = FrozenList((
    "src",
    "librarian",
    "shell",
    "interfaces",
    "recorder.py",
))
SYNC: Final = FrozenList(("uv", "sync", "--frozen", "-q"))
DROPPED_ENV: Final = FrozenOrderedSet(("VIRTUAL_ENV", "PYTHONPATH"))
RUN: Final = CheckRun(
    CheckName("tests"),
    Scope(read_path("tests"), None),
    FrozenOrderedDict(((Tool("pytest"), Version("9")),)),
)
HEADER: Final = FrozenList((
    "commit",
    "ran",
    "tests",
    "keyed s",
    "full s",
    "rebuild s",
    "refresh s",
    "keying s",
    "failed",
    "missed",
))


@final
class MissingToolError(RuntimeError):
    def __init__(self, name: str) -> None:
        super().__init__(f"{name} is not on PATH")


@final
class CommandError(RuntimeError):
    def __init__(self, command: Sequence[str], result: object) -> None:
        super().__init__(f"{' '.join(command)} failed: {result}")


@final
@dataclass(frozen=True, slots=True)
class Options:
    commits: int = 50
    budget: float = 2300.0
    commit_limit: float = 120.0


@final
@dataclass(frozen=True, slots=True)
class RanCode:
    co_filename: str
    co_name: str
    co_firstlineno: int


@final
@dataclass(frozen=True, slots=True)
class RanFile:
    test: str
    codes: Listed[RanCode]
    opened: Listed[str]


DUMP: Final = TypeAdapter(Listed[RanFile])
RUST: Final = next(each for each in INDEXERS if each.language == "rust")


@final
@dataclass(frozen=True, slots=True)
class WithoutRust:
    indexer: Indexer

    def index(self, root: Path, plan: IndexPlan, output: Path, /) -> None:
        self.indexer.index(
            root,
            replace(
                plan,
                setup=FrozenList(
                    step for step in plan.setup if step not in RUST.setup
                ),
                commands=FrozenList(
                    command
                    for command in plan.commands
                    if command != RUST.command
                ),
            ),
            output,
        )


@final
@dataclass(frozen=True, slots=True)
class Timings:
    rebuild: float
    refresh: float
    keying: float


@final
@dataclass(frozen=True, slots=True)
class Replayed:
    commit: str
    tests: int
    ran: FrozenOrderedSet[str]
    keyed_seconds: float
    full_seconds: float
    timings: Timings
    failed: FrozenOrderedSet[str]
    missed: FrozenOrderedSet[str]
    keyed_files: FrozenOrderedDict[str, float] = field(
        default_factory=FrozenOrderedDict[str, float]
    )
    full_files: FrozenOrderedDict[str, float] = field(
        default_factory=FrozenOrderedDict[str, float]
    )


@final
@dataclass(frozen=True, slots=True)
class Slow:
    path: str
    keyed_seconds: float
    reruns: int
    full_seconds: float


@final
@dataclass(frozen=True, slots=True)
class Skipped:
    commit: str
    reason: str


type Step = Replayed | Skipped


@final
@dataclass(frozen=True, slots=True)
class Finished:
    status: int
    output: str
    seconds: float


@final
@dataclass(frozen=True, slots=True)
class OutOfTime:
    pass


@final
@dataclass(frozen=True, slots=True)
class Stopped:
    reason: str


@final
@dataclass(frozen=True, slots=True)
class Replay:
    steps: FrozenList[Step] = field(default_factory=FrozenList[Step])
    passed: FrozenOrderedDict[RepoPath, Key] = field(
        default_factory=FrozenOrderedDict[RepoPath, Key]
    )
    stopped: Stopped | None = None
    longest: float = 0.0


@final
@dataclass(frozen=True, slots=True)
class Scratch:
    root: Path
    tree: Path
    database: Path
    dumps: Path
    logs: Path


@final
@dataclass(frozen=True, slots=True)
class Context:
    project: Path
    scratch: Scratch
    librarian: Librarian
    environment: FrozenOrderedDict[str, str]
    deadline: float
    commit_limit: float


@final
@dataclass(frozen=True, slots=True)
class Launch:
    command: FrozenList[str]
    cwd: Path
    environment: FrozenOrderedDict[str, str]
    log: Path


@final
@dataclass(frozen=True, slots=True)
class Runs:
    keyed: Finished
    full: Finished
    timings: Timings


@final
@dataclass(frozen=True, slots=True)
class Picked:
    keys: Keys
    files: FrozenList[File]
    selected: FrozenOrderedSet[RepoPath]
    timings: Timings


def _flag(pair: Sequence[str]) -> tuple[str, str] | None:
    match pair:
        case [flag, value] if flag in FLAGS and value.isdigit():
            return flag, value
        case _:
            return None


def options(arguments: Sequence[str]) -> Options | None:
    pairs = FrozenList(
        _flag(pair) for pair in batched(arguments, 2, strict=False)
    )
    given = FrozenOrderedDict(pair for pair in pairs if pair is not None)
    if len(given) != len(pairs):
        return None
    defaults = Options()
    return Options(
        int(given.get(COMMITS, defaults.commits)),
        float(given.get(BUDGET, defaults.budget)),
        float(given.get(COMMIT_LIMIT, defaults.commit_limit)),
    )


def is_test_file(file: File) -> bool:
    return (
        file.role is Role.TEST
        and file.language is Language.PYTHON
        and fnmatchcase(file.path.parts[-1], TEST_FILE)
    )


def suite_files(tree: FileTree) -> FrozenList[File]:
    return FrozenList(
        node
        for node in tree.nodes.values()
        if isinstance(node, File) and is_test_file(node)
    )


def chosen(
    keys: Mapping[RepoPath, Key], passed: Mapping[RepoPath, Key]
) -> FrozenOrderedSet[RepoPath]:
    return FrozenOrderedSet(
        path for path, key in keys.items() if passed.get(path) != key
    )


def passing(
    passed: Mapping[RepoPath, Key],
    rekeyed: Mapping[RepoPath, Key],
    failed: Container[str],
) -> FrozenOrderedDict[RepoPath, Key]:
    return FrozenOrderedDict(
        (path, key)
        for path, key in {**passed, **rekeyed}.items()
        if str(path) not in failed
    )


def _failed_file(line: str) -> str | None:
    for prefix in FAILED:
        if line.startswith(prefix):
            node, _, _ = line.removeprefix(prefix).partition(REASON_SEPARATOR)
            path, _, _ = node.partition(NODE_SEPARATOR)
            return path.strip()
    return None


def failed_files(output: str) -> FrozenOrderedSet[str]:
    return FrozenOrderedSet(
        path
        for line in output.splitlines()
        if (path := _failed_file(line)) is not None
    )


def _duration(line: str) -> tuple[str, float] | None:
    match DURATION.match(line):
        case None:
            return None
        case found:
            return found[2], float(found[1])


def file_seconds(output: str) -> FrozenOrderedDict[str, float]:
    timed = FrozenList(
        each
        for line in output.splitlines()
        if (each := _duration(line)) is not None
    )
    return FrozenOrderedDict(
        (path, sum(seconds for each, seconds in timed if each == path))
        for path in FrozenOrderedSet(path for path, _ in timed)
    )


def slowest(replayed: Sequence[Replayed]) -> FrozenList[Slow]:
    paths = FrozenOrderedSet(
        path for step in replayed for path in step.keyed_files
    )
    every = (
        Slow(
            path,
            sum(step.keyed_files.get(path, 0.0) for step in replayed),
            sum(path in step.ran for step in replayed),
            sum(step.full_files.get(path, 0.0) for step in replayed),
        )
        for path in paths
    )
    return FrozenList(
        nlargest(SLOWEST, every, key=lambda slow: slow.keyed_seconds)
    )


def _slow_line(slow: Slow) -> str:
    return (
        f"  {slow.path}: keyed {slow.keyed_seconds:.0f}s over"
        f" {slow.reruns} runs, full {slow.full_seconds:.0f}s\n"
    )


def _cell(value: object) -> str:
    match value:
        case float():
            return f"{value:.1f}"
        case FrozenOrderedSet():
            return ", ".join(str(each) for each in value) or "-"
        case _:
            return str(value)


def row(step: Step) -> str:
    match step:
        case Replayed():
            cells = (
                step.commit[:7],
                len(step.ran),
                step.tests,
                step.keyed_seconds,
                step.full_seconds,
                step.timings.rebuild,
                step.timings.refresh,
                step.timings.keying,
                step.failed,
                step.missed,
            )
            return " | ".join(_cell(each) for each in cells)
        case Skipped():
            return f"{step.commit[:7]} | skipped: {step.reason}"
        case _:
            assert_never(step)


def summary(replay: Replay) -> str:
    replayed = FrozenList(
        step for step in replay.steps if isinstance(step, Replayed)
    )
    skipped = len(replay.steps) - len(replayed)
    if not replayed:
        return f"replayed 0 commits, skipped {skipped}\n"
    ran = FrozenList(len(step.ran) for step in replayed)
    tests = FrozenList(step.tests for step in replayed)
    keyed = sum(step.keyed_seconds for step in replayed)
    full = sum(step.full_seconds for step in replayed)
    rebuild = sum(step.timings.rebuild for step in replayed)
    refresh = sum(step.timings.refresh for step in replayed)
    keying = sum(step.timings.keying for step in replayed)
    saved = full - keyed
    misses = FrozenList(
        f"{step.commit[:7]} {missed}"
        for step in replayed
        for missed in step.missed
    )
    stopped = replay.stopped.reason if replay.stopped else "ran to the end"
    return (
        f"replayed {len(replayed)} commits, skipped {skipped}, {stopped}\n"
        f"files run by keys: {sum(ran)} of {sum(tests)},"
        f" median {median(ran):g} of {median(tests):g} per commit\n"
        f"pytest time: keyed {keyed:.0f}s, full {full:.0f}s,"
        f" saved {saved:.0f}s\n"
        f"index: rebuild {rebuild:.0f}s, refresh {refresh:.0f}s,"
        f" keying {keying:.0f}s\n"
        f"saved after refresh and keying {saved - refresh - keying:.0f}s,"
        f" after rebuild too {saved - refresh - keying - rebuild:.0f}s\n"
        f"misses: {', '.join(misses) or 'none'}\n"
        "slowest keyed files:\n"
        f"{''.join(map(_slow_line, slowest(replayed)))}"
    )


def _executable(name: str) -> str:
    match which(name):
        case None:
            raise MissingToolError(name)
        case found:
            return found


def _run(launch: Launch, deadline: float) -> Finished | OutOfTime:
    started = monotonic()
    with launch.log.open("w", encoding="utf-8") as output:
        process = Popen(
            (_executable(launch.command[0]), *launch.command[1:]),
            cwd=launch.cwd,
            env=launch.environment,
            stdout=output,
            stderr=STDOUT,
            start_new_session=True,
        )
        try:
            status = process.wait(max(deadline - started, 0))
        except TimeoutExpired:
            killpg(process.pid, SIGKILL)
            _ = process.wait()
            return OutOfTime()
    return Finished(
        status, launch.log.read_text(encoding="utf-8"), monotonic() - started
    )


def _environment() -> FrozenOrderedDict[str, str]:
    return FrozenOrderedDict(
        (name, value)
        for name, value in environ.items()
        if name not in DROPPED_ENV
    )


def _git(scratch: Scratch, cwd: Path, *arguments: str) -> str:
    launch = Launch(
        FrozenList(("git", "-C", str(cwd), *arguments)),
        cwd,
        _environment(),
        scratch.logs / "git.log",
    )
    match _run(launch, float("inf")):
        case Finished(status=0, output=output):
            return output
        case failed:
            raise CommandError(launch.command, failed)


def _in_tree(
    context: Context, command: Sequence[str], log: str, extra: Mapping[str, str]
) -> Finished | OutOfTime:
    launch = Launch(
        FrozenList(command),
        context.scratch.tree,
        context.environment | FrozenOrderedDict(extra),
        context.scratch.logs / log,
    )
    return _run(launch, context.deadline)


def _rebuilt(librarian: Librarian) -> float:
    started = monotonic()
    if index_stale(librarian, ()):
        _ = librarian.build_index()
    return monotonic() - started


def _refreshed(librarian: Librarian) -> Keys:
    match Keys.opened(librarian):
        case InvalidPath() as invalid:
            raise SystemExit(str(invalid))
        case keys:
            return keys


def _keys(
    keys: Keys, files: Sequence[File]
) -> FrozenOrderedDict[RepoPath, Key]:
    return FrozenOrderedDict(
        (file.path, keys.test_key(RUN, file)) for file in files
    )


def _ran(dumps: Path) -> FrozenList[RanFile]:
    return FrozenList(
        each
        for dump in sorted(dumps.glob("*.json"))
        for each in DUMP.validate_json(dump.read_bytes())
    )


def _keyed(
    context: Context, commit: str, paths: Sequence[RepoPath]
) -> Finished | OutOfTime:
    if not paths:
        return Finished(0, "", 0.0)
    dumps = context.scratch.dumps / commit
    dumps.mkdir(parents=True)
    recorder = context.project.joinpath(*RECORDER_FILE)
    return _in_tree(
        context,
        (*PYTEST, *RECORDING, *(str(path) for path in paths)),
        f"{commit}-keyed.log",
        FrozenOrderedDict((
            ("PYTHONPATH", str(context.project / "tools")),
            (RECORDER_ENV, str(recorder)),
            (DUMP_ENV, str(dumps)),
        )),
    )


def _outcome(
    result: Finished | OutOfTime,
    *,
    commit: str,
    stage: str,
    ran_to_end: Container[int],
) -> Finished | Skipped | Stopped:
    match result:
        case OutOfTime():
            return Stopped(f"out of budget in {stage}")
        case Finished(status=status) if status not in ran_to_end:
            return Skipped(commit, f"{stage} exited {status}")
        case Finished():
            return result
        case _:
            assert_never(result)


def _suite(context: Context, commit: str) -> Finished | Skipped | Stopped:
    match synced := _outcome(
        _in_tree(context, SYNC, f"{commit}-sync.log", NO_EXTRA),
        commit=commit,
        stage="uv sync",
        ran_to_end=SYNCED,
    ):
        case Finished():
            return _outcome(
                _in_tree(context, PYTEST, f"{commit}-full.log", NO_EXTRA),
                commit=commit,
                stage="the suite",
                ran_to_end=RAN_TO_END,
            )
        case _:
            return synced


def _replayed(
    commit: str, files: Sequence[File], ran: OrderedSet[str], runs: Runs
) -> Replayed:
    failed = failed_files(runs.full.output)
    return Replayed(
        commit,
        len(files),
        FrozenOrderedSet(ran),
        runs.keyed.seconds,
        runs.full.seconds,
        runs.timings,
        failed,
        FrozenOrderedSet(path for path in failed if path not in ran),
        file_seconds(runs.keyed.output),
        file_seconds(runs.full.output),
    )


def _picked(librarian: Librarian, passed: Mapping[RepoPath, Key]) -> Picked:
    refreshing = monotonic()
    keys = _refreshed(librarian)
    files = suite_files(keys.tree)
    keying = monotonic()
    selected = chosen(_keys(keys, files), passed)
    keyed = monotonic()
    return Picked(
        keys,
        files,
        selected,
        Timings(_rebuilt(librarian), keying - refreshing, keyed - keying),
    )


def _record_run(librarian: Librarian, dumps: Path, commit: str) -> None:
    dumped = _ran(dumps / commit)
    record(
        librarian,
        commit,
        FrozenOrderedDict((Path(each.test), each.codes) for each in dumped),
        FrozenOrderedDict(
            (
                Path(each.test),
                FrozenOrderedSet(Path(path) for path in each.opened),
            )
            for each in dumped
        ),
    )


def _by_keys(
    context: Context, commit: str, replay: Replay, full: Finished
) -> Replay:
    picked = _picked(context.librarian, replay.passed)
    keys, files, selected = picked.keys, picked.files, picked.selected
    keyed = _outcome(
        _keyed(context, commit, FrozenList(selected)),
        commit=commit,
        stage="the keyed run",
        ran_to_end=RAN_TO_END,
    )
    match keyed:
        case Stopped():
            return replace(replay, stopped=keyed)
        case Skipped():
            return _then(replay, keyed)
        case Finished():
            pass
        case _:
            assert_never(keyed)
    recording = monotonic()
    if selected:
        _record_run(context.librarian, context.scratch.dumps, commit)
    rekeyed = _keys(
        keys, FrozenList(file for file in files if file.path in selected)
    )
    ran = FrozenOrderedSet(str(path) for path in selected)
    timings = replace(
        picked.timings, keying=picked.timings.keying + monotonic() - recording
    )
    step = _replayed(commit, files, ran, Runs(keyed, full, timings))
    return replace(
        _then(replay, step),
        passed=passing(replay.passed, rekeyed, failed_files(keyed.output)),
    )


def _after_suite(
    context: Context,
    commit: str,
    replay: Replay,
    suite: Finished | Skipped | Stopped,
) -> Replay:
    match suite:
        case Stopped():
            return replace(replay, stopped=suite)
        case Skipped():
            return _then(replay, suite)
        case Finished():
            return _by_keys(context, commit, replay, suite)
        case _:
            assert_never(suite)


def _step(context: Context, commit: str, replay: Replay) -> Replay:
    tree = context.scratch.tree
    _ = _git(
        context.scratch, tree, "checkout", "-q", "--detach", "--force", commit
    )
    return _after_suite(context, commit, replay, _suite(context, commit))


def _then(replay: Replay, step: Step) -> Replay:
    return replace(replay, steps=FrozenList((*replay.steps, step)))


def _scratch(project: Path) -> Scratch:
    parent = project / ".claude"
    parent.mkdir(exist_ok=True)
    root = Path(mkdtemp(dir=parent))
    scratch = Scratch(
        root,
        root / "tree",
        root / "state" / "graph.db",
        root / "dumps",
        root / "logs",
    )
    for directory in (scratch.database.parent, scratch.dumps, scratch.logs):
        directory.mkdir(parents=True)
    return scratch


def _timed(context: Context, commit: str, replay: Replay) -> Replay:
    started = monotonic()
    if started + replay.longest > context.deadline:
        return replace(
            replay, stopped=Stopped(f"out of budget before {commit[:7]}")
        )
    stepped = _step(context, commit, replay)
    seconds = monotonic() - started
    if stepped.stopped is not None:
        return stepped
    _ = stdout.write(f"{row(stepped.steps[-1])} | {seconds:.0f}s\n")
    _ = stdout.flush()
    timed = replace(stepped, longest=max(replay.longest, seconds))
    if seconds > context.commit_limit:
        return replace(
            timed, stopped=Stopped(f"{commit[:7]} took {seconds:.0f}s")
        )
    return timed


def _replay(context: Context, commits: Sequence[str], replay: Replay) -> Replay:
    match commits:
        case [commit, *rest] if replay.stopped is None:
            return _replay(context, rest, _timed(context, commit, replay))
        case _:
            return replay


def _librarian(scratch: Scratch) -> Librarian:
    database = {DB_ENV: str(scratch.database)}
    match Librarian.at(scratch.tree, database):
        case None:
            raise SystemExit(USAGE)
        case librarian:
            return replace(librarian, indexer=WithoutRust(librarian.indexer))


def replay_history(project: Path, chosen_options: Options) -> Replay:
    started = monotonic()
    scratch = _scratch(project)
    try:
        commits = _git(
            scratch,
            project,
            "rev-list",
            "--first-parent",
            "--reverse",
            f"--max-count={chosen_options.commits}",
            "HEAD",
        ).split()
        _ = _git(
            scratch,
            project,
            "worktree",
            "add",
            "-q",
            "--detach",
            str(scratch.tree),
            commits[0],
        )
        context = Context(
            project,
            scratch,
            _librarian(scratch),
            _environment(),
            started + chosen_options.budget,
            chosen_options.commit_limit,
        )
        return _replay(context, FrozenList(commits), Replay())
    finally:
        _ = _git(
            scratch, project, "worktree", "remove", "--force", str(scratch.tree)
        )
        rmtree(scratch.root)


def main(arguments: Sequence[str]) -> int:
    match options(arguments):
        case None:
            raise SystemExit(USAGE)
        case found:
            _ = stdout.write(" | ".join(HEADER) + " | wall\n")
            _ = stdout.flush()
            replay = replay_history(Path.cwd(), found)
            _ = stdout.write(summary(replay))
            return 0


if __name__ == "__main__":
    raise SystemExit(main(argv[1:]))
