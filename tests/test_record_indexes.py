from shutil import copytree
lazy from pathlib import Path

import pytest
from pygit2 import init_repository

from tools.recordings import (
    INDEXES,
    REPOS,
    StaleRecordingError,
    recorded,
    repo_digest,
)


def test_every_recording_matches_its_repo() -> None:
    for repo in REPOS.iterdir():
        assert recorded(repo.name).index


def test_a_changed_repo_fails_with_the_rerecord_command(tmp_path: Path) -> None:
    repos = tmp_path / "repos"
    _ = copytree(REPOS / "narrowed", repos / "narrowed")
    _ = (repos / "narrowed" / "src" / "pkg" / "added.py").write_text("x = 1\n")
    with pytest.raises(
        StaleRecordingError,
        match=r"uv run python -m tools\.record_indexes narrowed",
    ):
        _ = recorded("narrowed", repos=repos, indexes=INDEXES)


def test_a_renamed_file_changes_the_digest(tmp_path: Path) -> None:
    _ = (tmp_path / "a.py").write_text("x = 1\n")
    before = repo_digest(tmp_path)
    _ = (tmp_path / "a.py").rename(tmp_path / "b.py")
    assert repo_digest(tmp_path) != before


def test_files_the_checkout_ignores_leave_the_digest_alone(
    tmp_path: Path,
) -> None:
    _ = init_repository(tmp_path)
    _ = (tmp_path / ".gitignore").write_text("__pycache__/\n.librarian/\n")
    repo = tmp_path / "repo"
    (repo / "tests").mkdir(parents=True)
    _ = (repo / "tests" / "test_a.py").write_text("x = 1\n")
    before = repo_digest(repo)
    (repo / "tests" / "__pycache__").mkdir()
    _ = (repo / "tests" / "__pycache__" / "test_a.pyc").write_bytes(b"pyc")
    (repo / ".librarian").mkdir()
    _ = (repo / ".librarian" / "graph.db").write_bytes(b"db")
    assert repo_digest(repo) == before


def test_an_untracked_source_file_changes_the_digest(tmp_path: Path) -> None:
    _ = init_repository(tmp_path)
    repo = tmp_path / "repo"
    repo.mkdir()
    _ = (repo / "a.py").write_text("x = 1\n")
    before = repo_digest(repo)
    _ = (repo / "b.py").write_text("y = 2\n")
    assert repo_digest(repo) != before
