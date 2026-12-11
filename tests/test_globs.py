from pathlib import PurePosixPath
from typing import Final
lazy from collections.abc import Sequence

import pytest
from hypothesis import given, strategies
from std.collections import FrozenList

from librarian.core.globs import (
    AnyDepth,
    Fixed,
    Glob,
    InvalidGlob,
    Pattern,
    SegmentPattern,
    matches,
    parse_glob,
)
from librarian.core.tree import Fault, Segment
from tests.support import glob, repo_path


def test_a_glob_parses_into_fixed_any_depth_and_pattern_parts() -> None:
    assert parse_glob("src/**/*.test.*") == Glob(
        parts=FrozenList((
            Fixed(name=Segment("src")),
            AnyDepth(),
            Pattern(pattern=SegmentPattern("*.test.*")),
        ))
    )


@pytest.mark.parametrize(
    ("text", "fault"),
    FrozenList((
        ("", Fault.EMPTY),
        ("docs/", Fault.EMPTY),
        ("/docs", Fault.EMPTY),
        ("docs//*.md", Fault.EMPTY),
        ("./docs", Fault.CURRENT),
        ("docs/../src", Fault.PARENT),
    )),
)
def test_a_glob_with_a_bad_segment_is_invalid(text: str, fault: Fault) -> None:
    parsed = parse_glob(text)
    assert isinstance(parsed, InvalidGlob)
    assert parsed.segment.fault is fault


def _matched(text: str, path: str) -> bool:
    return matches(glob(text), parts=repo_path(path).parts)


@pytest.mark.parametrize(
    ("text", "path"),
    FrozenList((
        ("pyproject.toml", "pyproject.toml"),
        ("**/pyproject.toml", "pyproject.toml"),
        ("**/pyproject.toml", "a/b/pyproject.toml"),
        ("**/LICENSE*", "LICENSE.md"),
        ("docs/**", "docs/a/b.md"),
        ("**/tests/**", "pkg/tests/data/x.py"),
        ("**/*.test.*", "web/a.test.ts"),
        ("a/**/b", "a/b"),
        ("a/**/b", "a/x/y/b"),
        ("**/.cargo/**", ".cargo/config.toml"),
    )),
)
def test_a_glob_matches_the_whole_repo_path(text: str, path: str) -> None:
    assert _matched(text, path)


@pytest.mark.parametrize(
    ("text", "path"),
    FrozenList((
        ("pyproject.toml", "pkg/pyproject.toml"),
        ("**/LICENSE*", "LICENSES/mit.txt"),
        ("docs/**", "docs"),
        ("docs/**", "src/docs/a.md"),
        ("**/tests/**", "tests"),
        ("**/*.test.*", "web/a.test.ts/b"),
        ("*.py", "src/a.py"),
    )),
)
def test_a_glob_misses_paths_it_does_not_cover(text: str, path: str) -> None:
    assert not _matched(text, path)


NAMES: Final = ("a", "b", "a.py", "b.rs", ".x")
GLOB_SEGMENTS: Final = (*NAMES, "**", "*", "*.py", "?", "[ab]", "a*", ".*")


@given(
    strategies.lists(strategies.sampled_from(GLOB_SEGMENTS), min_size=1),
    strategies.lists(strategies.sampled_from(NAMES), min_size=1, max_size=5),
)
def test_matching_agrees_with_full_path_matching(
    segments: Sequence[str], names: Sequence[str]
) -> None:
    text = "/".join(segments)
    path = "/".join(names)
    assert _matched(text, path) is PurePosixPath(path).full_match(text)
