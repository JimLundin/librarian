from typing import Final

from librarian.core.observations import Accumulate, Replace, merged

REPLACE: Final = Replace()
ACCUMULATE: Final = Accumulate()


def test_a_side_left_as_the_base_takes_the_other_side() -> None:
    assert merged(REPLACE, base="a", ours="a", theirs="b") == "b"
    assert merged(REPLACE, base="a", ours="b", theirs="a") == "b"
    assert merged(ACCUMULATE, base=None, ours=None, theirs="b\n") == "b\n"
    assert merged(ACCUMULATE, base=None, ours="a\n", theirs=None) == "a\n"


def test_a_replace_conflict_takes_theirs() -> None:
    assert merged(REPLACE, base="a", ours="b", theirs="c") == "c"
    assert merged(REPLACE, base=None, ours="b", theirs="c") == "c"


def test_an_accumulate_conflict_keeps_every_line_once_in_order() -> None:
    assert (
        merged(ACCUMULATE, base="a\n", ours="a\nc\n", theirs="a\nb\n")
        == "a\nb\nc\n"
    )


def test_a_side_deleted_against_a_change_keeps_the_change() -> None:
    assert merged(REPLACE, base="a", ours=None, theirs="b") == "b"
    assert merged(REPLACE, base="a", ours="b", theirs=None) == "b"
