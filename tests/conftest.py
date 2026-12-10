lazy from pathlib import Path

import pytest
from hypothesis import settings

from tests.support import BILLING, FakeClock, commit, init, stage

settings.register_profile("fast", max_examples=10)
settings.register_profile("full", max_examples=1000)
settings.register_profile(
    "mutation", max_examples=10, deadline=None, derandomize=True
)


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
