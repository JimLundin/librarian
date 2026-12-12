lazy from pathlib import Path

from librarian.core.codemap import NoMergeBase
from librarian.shell.infrastructure.checkout import Checkout
from tests.support import commit, stage, unrelated_branch


def _checkout(repo: Path) -> Checkout:
    found = Checkout.at(repo)
    assert found is not None
    return found


def test_changes_since_a_commit_come_from_the_diff_of_the_trees(
    repo: Path,
) -> None:
    checkout = _checkout(repo)
    before = checkout.head_commit()
    _ = (repo / "notes.md").write_text("notes\n")
    stage(repo, "notes.md")
    commit(repo, "notes")
    assert checkout.changed_since(before) == ("notes.md",)
    assert checkout.changed_since(None) is None
    assert checkout.changed_since("0" * 40) is None


def test_untracked_files_are_listed_only_when_asked_for(repo: Path) -> None:
    _ = (repo / "new.py").write_text("def fresh():\n    return 1\n")
    checkout = _checkout(repo)
    assert "new.py" in checkout.tracked_files(status=checkout.status())
    assert "new.py" not in checkout.tracked_files()


def test_unrelated_histories_have_no_merge_base(repo: Path) -> None:
    unrelated_branch(repo, "other")
    checkout = _checkout(repo)
    assert checkout.merge_base("other") == NoMergeBase(revision="other")
    assert checkout.merge_base("HEAD") == checkout.head_commit()
