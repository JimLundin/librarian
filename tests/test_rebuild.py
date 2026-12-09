from typing import Final
lazy from collections.abc import Sequence
lazy from pathlib import Path

import pytest
from ordered.types import FrozenOrderedDict

from librarian.shell.application import INDEXER_ENV
from librarian.shell.interfaces.rebuild import NOT_A_REPOSITORY, OK, USAGE, main

QUIET: Final = FrozenOrderedDict({INDEXER_ENV: ""})


def test_rebuild_builds_the_named_repository(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["rebuild", str(repo)], QUIET) == OK
    assert not capsys.readouterr().err


@pytest.mark.parametrize("arguments", [["rebuild"], ["rebuild", "a", "b"]])
def test_rebuild_needs_one_repository(arguments: Sequence[str]) -> None:
    with pytest.raises(SystemExit) as stopped:
        _ = main(arguments, QUIET)
    assert stopped.value.code == USAGE


def test_rebuild_outside_a_repository_is_refused(tmp_path: Path) -> None:
    with pytest.raises(SystemExit) as stopped:
        _ = main(["rebuild", str(tmp_path)], QUIET)
    assert stopped.value.code == NOT_A_REPOSITORY
