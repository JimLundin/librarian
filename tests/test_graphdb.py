lazy from pathlib import Path

from tests.program import librarian_at, make_repo, settled
from tests.scip_fixtures import billing_index
from tests.support import symbol


def test_reading_the_graph_builds_a_missing_index_in_the_background(
    repo: Path, tmp_path: Path
) -> None:
    built = tmp_path / "built.scip"
    _ = built.write_bytes(billing_index())
    graph = librarian_at(
        make_repo(repo, with_index=False), f"cp {built} {{output}}"
    )
    _ = graph.impact(())
    assert settled(graph.index)
    _ = graph.refresh()
    assert graph.graph.is_exact(symbol("caller.py::report"))
