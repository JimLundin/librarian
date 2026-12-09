from ordered.types import FrozenList, FrozenOrderedDict

from librarian.core.keys import Tool, Version
from librarian.core.tree import RepoPath, file_tree
from tools.standards_agreement import Pair, Standing, recorded, template


def test_every_check_in_the_golden_data_has_a_template() -> None:
    standing = Standing(
        file_tree(FrozenList[RepoPath]()),
        FrozenOrderedDict[Tool, Version](),
        FrozenOrderedDict[RepoPath, str](),
    )
    assert (
        FrozenList(
            pair
            for pair in recorded().pairs
            if template(standing, pair.check, pair.scope) is None
        )
        == FrozenList[Pair]()
    )
