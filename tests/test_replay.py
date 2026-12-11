from typing import Final
lazy from collections.abc import Sequence

from standards_runtime.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
)

from librarian.core.keys import Key
from librarian.core.tree import classify, file_tree
from tests.support import repo_path
from tools.replay_report import (
    Options,
    Replay,
    Replayed,
    Skipped,
    Stopped,
    Timings,
    chosen,
    failed_files,
    file_seconds,
    options,
    passing,
    suite_files,
    summary,
)

A: Final = repo_path("tests/test_a.py")
B: Final = repo_path("tests/test_b.py")
C: Final = repo_path("tests/test_c.py")
OUTPUT: Final = """....F
=========================== short test summary info ============================
FAILED tests/test_a.py::test_one - AssertionError: assert 1 == 2
FAILED tests/test_a.py::test_two[x::y] - assert False
ERROR tests/test_b.py - ImportError: no module
2 failed, 3 passed, 1 error in 0.10s
"""


def _replayed(
    commit: str, ran: int, failed: Sequence[str], missed: Sequence[str]
) -> Replayed:
    return Replayed(
        commit=commit,
        tests=4,
        ran=FrozenOrderedSet(f"tests/test_{each}.py" for each in range(ran)),
        keyed_seconds=2.0,
        full_seconds=10.0,
        timings=Timings(rebuild=3.0, refresh=1.0, keying=0.5),
        failed=FrozenOrderedSet(failed),
        missed=FrozenOrderedSet(missed),
        keyed_files=FrozenOrderedDict((("tests/test_0.py", 1.5),)),
        full_files=FrozenOrderedDict((
            ("tests/test_0.py", 2.0),
            ("tests/test_9.py", 4.0),
        )),
    )


def test_options_read_each_flag_and_reject_the_rest() -> None:
    assert options(()) == Options()
    assert options(("--budget", "2300", "--commits", "3")) == Options(
        commits=3, budget=2300.0
    )
    assert options(("--commit-limit", "60")) == Options(commit_limit=60.0)
    assert options(("--budget",)) is None
    assert options(("--budget", "soon")) is None
    assert options(("--other", "1")) is None


def test_test_files_are_python_files_named_test() -> None:
    tree = file_tree(
        FrozenList(
            repo_path(each)
            for each in (
                "src/a.py",
                "tests/test_a.py",
                "tests/conftest.py",
                "tests/support.py",
                "tests/test_data.json",
            )
        )
    )
    assert suite_files(tree) == FrozenList((classify(A),))


def test_files_run_when_their_key_differs_from_their_last_pass() -> None:
    keys = FrozenOrderedDict(((A, Key("1")), (B, Key("2")), (C, Key("3"))))
    passed = FrozenOrderedDict(((A, Key("1")), (B, Key("old"))))
    assert chosen(keys, passed=passed) == FrozenOrderedSet((B, C))


def test_a_pass_keeps_the_new_key_and_a_failure_drops_it() -> None:
    passed = FrozenOrderedDict(((A, Key("1")), (B, Key("2"))))
    rekeyed = FrozenOrderedDict(((B, Key("new")), (C, Key("3"))))
    assert passing(
        passed, rekeyed=rekeyed, failed=FrozenOrderedSet(("tests/test_c.py",))
    ) == (FrozenOrderedDict(((A, Key("1")), (B, Key("new")))))


def test_failed_files_come_from_the_short_summary() -> None:
    assert failed_files(OUTPUT) == FrozenOrderedSet((
        "tests/test_a.py",
        "tests/test_b.py",
    ))


def test_summary_tallies_runs_times_and_misses() -> None:
    replay = Replay(
        steps=FrozenList((
            _replayed("aaaaaaaaa", 4, ("tests/test_x.py",), ()),
            Skipped(commit="bbbbbbbbb", reason="suite exited 2"),
            _replayed(
                "ccccccccc", 1, ("tests/test_y.py",), ("tests/test_y.py",)
            ),
            _replayed("ddddddddd", 2, (), ()),
        )),
        stopped=Stopped(reason="out of budget before eeeeeee"),
    )
    assert summary(replay) == (
        "replayed 3 commits, skipped 1, out of budget before eeeeeee\n"
        "files run by keys: 7 of 12, median 2 of 4 per commit\n"
        "pytest time: keyed 6s, full 30s, saved 24s\n"
        "index: rebuild 9s, refresh 3s, keying 2s\n"
        "saved after refresh and keying 20s, after rebuild too 10s\n"
        "misses: ccccccc tests/test_y.py\n"
        "slowest keyed files:\n"
        "  tests/test_0.py: keyed 4s over 3 runs, full 6s\n"
    )


def test_file_seconds_sum_each_files_phases() -> None:
    output = """============================== slowest durations ===============================
0.96s call     tests/test_a.py::test_one[x::y]
0.50s setup    tests/test_b.py::test_two
0.04s teardown tests/test_a.py::test_two
1 passed in 0.10s
"""
    assert file_seconds(output) == FrozenOrderedDict((
        ("tests/test_a.py", 1.0),
        ("tests/test_b.py", 0.5),
    ))
