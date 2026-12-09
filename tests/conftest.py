import subprocess
from pathlib import Path

import pytest

from librarian.leases import LeaseStore


class FakeClock:
    def __init__(self, t: float = 1_000_000.0) -> None:
        self.t = t

    def __call__(self) -> float:
        return self.t


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


@pytest.fixture
def store(tmp_path: Path, clock: FakeClock) -> LeaseStore:
    s = LeaseStore(tmp_path / "leases.db", ttl=600, clock=clock)
    yield s
    s.close()


@pytest.fixture
def repo(tmp_path: Path, monkeypatch) -> Path:
    root = tmp_path / "repo"
    root.mkdir()
    run = lambda *a: subprocess.run(["git", "-C", str(root), *a], check=True, capture_output=True)
    run("init", "-q")
    run("config", "user.email", "t@example.com")
    run("config", "user.name", "t")
    (root / "billing.py").write_text(BILLING)
    run("add", ".")
    run("commit", "-qm", "init")
    monkeypatch.delenv("LIBRARIAN_DB", raising=False)
    return root


BILLING = '''\
import math

RATE = 0.25


def total(items):
    return sum(i.price for i in items)


class Invoice:
    """An invoice."""

    currency = "SEK"

    def amount(self):
        return total(self.items)

    @property
    def vat(self):
        return self.amount() * RATE
'''
