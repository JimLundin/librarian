lazy from pathlib import Path

import pytest
from hypothesis import settings

from librarian.shell.application import Librarian
from librarian.shell.infrastructure.checkout import Checkout
from librarian.shell.infrastructure.graph import GraphStore
from librarian.shell.infrastructure.holds import HoldStore
from librarian.shell.infrastructure.index import IndexFiles, ProcessIndexer
from tests.recorded import recorded_librarian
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
def store(tmp_path: Path, clock: FakeClock) -> HoldStore:
    return HoldStore(tmp_path / "holds.db", ttl=600, clock=clock)


@pytest.fixture
def librarian(tmp_path: Path, store: HoldStore) -> Librarian:
    init(tmp_path)
    found = Checkout.at(tmp_path)
    assert found is not None
    return Librarian(
        found,
        store,
        GraphStore.open(tmp_path / "graph.db"),
        IndexFiles(tmp_path / "index.scip"),
        ProcessIndexer(tmp_path / "indexers", tmp_path / "scip-python"),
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


@pytest.fixture(scope="session")
def indexed_package(tmp_path_factory: pytest.TempPathFactory) -> Librarian:
    return recorded_librarian(
        "package", tmp_path_factory.mktemp("indexed") / "package"
    )
