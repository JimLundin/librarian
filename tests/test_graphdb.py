lazy from pathlib import Path

from librarian.shell.application import INDEXER_ENV
from tests.program import InProcessLaunch, RecordedIndex, make_repo
from tests.scip_fixtures import billing_index
from tests.support import symbol


def test_reading_the_graph_builds_a_missing_index_in_the_background(
    repo: Path,
) -> None:
    launch = InProcessLaunch(RecordedIndex(billing_index()))
    graph = launch.opened(
        make_repo(repo, with_index=False), {INDEXER_ENV: "index"}
    )
    assert graph is not None
    _ = graph.impact(())
    assert len(launch.log.calls) == 1
    _ = graph.refresh()
    assert graph.graph.is_exact(symbol("caller.py::report"))
