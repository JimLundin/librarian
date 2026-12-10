from shutil import copytree
lazy from pathlib import Path

import pytest

from tools.record_indexes import (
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
        _ = recorded("narrowed", repos, INDEXES)


def test_a_renamed_file_changes_the_digest(tmp_path: Path) -> None:
    _ = (tmp_path / "a.py").write_text("x = 1\n")
    before = repo_digest(tmp_path)
    _ = (tmp_path / "a.py").rename(tmp_path / "b.py")
    assert repo_digest(tmp_path) != before
