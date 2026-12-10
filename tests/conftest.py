from fcntl import LOCK_EX, flock
lazy from pathlib import Path

import pytest
from hypothesis import settings

from librarian.shell.application import Librarian
from librarian.shell.infrastructure.checkout import Checkout
from librarian.shell.infrastructure.graph import GraphStore
from librarian.shell.infrastructure.index import IndexFiles
from librarian.shell.infrastructure.leases import LeaseStore
from tests.support import (
    BILLING,
    INDEXED_PACKAGE,
    FakeClock,
    commit,
    init,
    python_package,
    stage,
)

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
def librarian(tmp_path: Path, store: LeaseStore) -> Librarian:
    init(tmp_path)
    found = Checkout.at(tmp_path)
    assert found is not None
    return Librarian(
        found,
        store,
        GraphStore.open(tmp_path / "graph.db"),
        IndexFiles(
            tmp_path / "index.scip",
            tmp_path / "indexers",
            tmp_path / "scip-python",
        ),
        "",
    )


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    root.mkdir()
    init(root)
    _ = (root / "billing.py").write_text(BILLING)
    stage(root)
    commit(root, "init")
    return root


def _index(root: Path) -> None:
    python_package(root, INDEXED_PACKAGE)
    found = Librarian.at(root, {})
    assert found is not None
    _ = found.build_index()
    _ = found.refresh()


@pytest.fixture(scope="session")
def indexed_package(
    tmp_path_factory: pytest.TempPathFactory, worker_id: str
) -> Librarian:
    base = tmp_path_factory.getbasetemp()
    shared = base if worker_id == "master" else base.parent
    root = shared / "indexed-package"
    with (shared / "indexed-package.lock").open("w") as lock:
        flock(lock, LOCK_EX)
        if not root.exists():
            _index(root)
    found = Librarian.at(root, {})
    assert found is not None
    return found
