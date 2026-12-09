lazy from pathlib import Path

import pytest
from hypothesis import settings

from librarian.shell.leases import LeaseStore
from tests.support import BILLING, FakeClock, git

settings.register_profile("fast", max_examples=10)
settings.register_profile("full", max_examples=1000)
settings.register_profile(
    "mutation", max_examples=10, deadline=None, derandomize=True
)


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


@pytest.fixture
def store(tmp_path: Path, clock: FakeClock) -> LeaseStore:
    return LeaseStore(tmp_path / "leases.db", ttl=600, clock=clock)


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path / "repo"
    root.mkdir()
    git(root, "init", "-q")
    git(root, "config", "user.email", "t@example.com")
    git(root, "config", "user.name", "t")
    _ = (root / "billing.py").write_text(BILLING)
    git(root, "add", ".")
    git(root, "commit", "-qm", "init")
    monkeypatch.delenv("LIBRARIAN_DB", raising=False)
    monkeypatch.delenv("LIBRARIAN_SCIP", raising=False)
    return root
