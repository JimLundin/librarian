import re
from collections.abc import Container, Mapping, Sequence
from dataclasses import field
from fnmatch import fnmatchcase
from heapq import nlargest
from itertools import batched
from statistics import median
from typing import Final, assert_never, final

from std.collections import FrozenList, FrozenOrderedDict, FrozenOrderedSet
from std.record import record

from librarian.core.keys import Key
from librarian.core.tree import File, FileTree, Language, RepoPath, Role
lazy from librarian.shell.interfaces.library import Keys

COMMITS: Final = "--commits"


BUDGET: Final = "--budget"


COMMIT_LIMIT: Final = "--commit-limit"


FLAGS: Final = FrozenOrderedSet((COMMITS, BUDGET, COMMIT_LIMIT))


TEST_FILE: Final = "test_*.py"


FAILED: Final = FrozenList(("FAILED ", "ERROR "))


NODE_SEPARATOR: Final = "::"


REASON_SEPARATOR: Final = " - "


DURATION: Final = re.compile(
    r"(\d+(?:\.\d+)?)s (?:setup|call|teardown) +([^\s:]+)::"
)


SLOWEST: Final = 5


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
@record
class Options:
    commits: int = 50
    budget: float = 2300.0
    commit_limit: float = 120.0


@final
@record
class Timings:
    rebuild: float
    refresh: float
    keying: float


@final
@record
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
@record
class Slow:
    path: str
    keyed_seconds: float
    reruns: int
    full_seconds: float


@final
@record
class Skipped:
    commit: str
    reason: str


type Step = Replayed | Skipped


@final
@record
class Stopped:
    reason: str


@final
@record
class Replay:
    steps: FrozenList[Step] = field(default_factory=FrozenList[Step])
    passed: FrozenOrderedDict[RepoPath, Key] = field(
        default_factory=FrozenOrderedDict[RepoPath, Key]
    )
    stopped: Stopped | None = None
    longest: float = 0.0
    keys: Keys | None = None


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
        commits=int(given.get(COMMITS, defaults.commits)),
        budget=float(given.get(BUDGET, defaults.budget)),
        commit_limit=float(given.get(COMMIT_LIMIT, defaults.commit_limit)),
    )


def is_test_file(file: File) -> bool:
    *_, name = file.path.parts
    return (
        file.role is Role.TEST
        and file.language is Language.PYTHON
        and fnmatchcase(name, TEST_FILE)
    )


def suite_files(tree: FileTree) -> FrozenList[File]:
    return FrozenList(
        node
        for node in tree.nodes.values()
        if isinstance(node, File) and is_test_file(node)
    )


def chosen(
    keys: Mapping[RepoPath, Key], *, passed: Mapping[RepoPath, Key]
) -> FrozenOrderedSet[RepoPath]:
    return FrozenOrderedSet(
        path for path, key in keys.items() if passed.get(path) != key
    )


def passing(
    passed: Mapping[RepoPath, Key],
    *,
    rekeyed: Mapping[RepoPath, Key],
    failed: Container[str],
) -> FrozenOrderedDict[RepoPath, Key]:
    return FrozenOrderedDict(
        (path, key)
        for path, key in (FrozenOrderedDict(passed) | rekeyed).items()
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
            seconds, path = found.groups()
            return path, float(seconds)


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
            path=path,
            keyed_seconds=sum(
                step.keyed_files.get(path, 0.0) for step in replayed
            ),
            reruns=sum(path in step.ran for step in replayed),
            full_seconds=sum(
                step.full_files.get(path, 0.0) for step in replayed
            ),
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
