from sys import addaudithook
from typing import Final
lazy from collections.abc import Sequence
lazy from pathlib import Path

import pytest
from hypothesis import settings
from standards_runtime.collections import FrozenOrderedSet

from tests.support import BILLING, FakeClock, commit, init, stage

SPAWNS: Final = FrozenOrderedSet((
    "subprocess.Popen",
    "os.posix_spawn",
    "os.exec",
))


def _refuse(event: str, _arguments: Sequence[object]) -> None:
    if event in SPAWNS:
        pytest.fail(f"a test started a process: {event}")


settings.register_profile("fast", max_examples=10)
settings.register_profile("full", max_examples=1000)
settings.register_profile(
    "mutation", max_examples=10, deadline=None, derandomize=True
)


def pytest_collection() -> None:
    addaudithook(_refuse)


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    root.mkdir()
    init(root)
    _ = (root / "billing.py").write_text(BILLING)
    stage(root)
    commit(root, "init")
    return root
