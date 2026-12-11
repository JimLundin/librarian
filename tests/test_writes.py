from pathlib import PurePath
from typing import Final

from standards_runtime.collections import FrozenList

from librarian.core.check import Decision
from librarian.core.writes import (
    ALLOWED,
    BLOCKED,
    UNKNOWN_AGENT,
    EditInput,
    Payload,
    ToolInput,
    exit_code,
    new_content,
    report,
    write_request,
)

TEXT: Final = b"a = 1\nb = 1\n"


def edit(old: str, new: str, *, replace_all: bool = False) -> EditInput:
    return EditInput(old_string=old, new_string=new, replace_all=replace_all)


def test_a_write_tool_with_a_path_becomes_a_request() -> None:
    payload = Payload(
        tool_name="Edit",
        tool_input=ToolInput(file_path="a.py"),
        cwd="/repo",
        session_id="s1",
    )
    request = write_request(payload, agent=None, cwd="/elsewhere")
    assert request is not None
    assert request.tool == "Edit"
    assert request.target == PurePath("/repo/a.py")
    assert request.cwd == "/repo"
    assert request.agent == "s1"


def test_the_agent_falls_back_to_the_session_then_unknown() -> None:
    payload = Payload(tool_name="Write", tool_input=ToolInput(file_path="a"))
    named = write_request(payload, agent="agent", cwd="/cwd")
    anonymous = write_request(payload, agent=None, cwd="/cwd")
    assert named is not None
    assert named.agent == "agent"
    assert anonymous is not None
    assert anonymous.agent == UNKNOWN_AGENT
    assert anonymous.cwd == "/cwd"


def test_other_tools_and_missing_paths_are_not_requests() -> None:
    assert write_request(Payload(tool_name="Edit"), agent=None, cwd="/") is None
    read = Payload(tool_name="Read", tool_input=ToolInput(file_path="a"))
    assert write_request(read, agent=None, cwd="/") is None
    blank = Payload(tool_name="Edit", tool_input=ToolInput(file_path=""))
    assert write_request(blank, agent=None, cwd="/") is None


def test_write_takes_the_content_and_nothing_without_it() -> None:
    assert (
        new_content("Write", tool_input=ToolInput(content="x"), current=None)
        == b"x"
    )
    assert new_content("Write", tool_input=ToolInput(), current=TEXT) is None


def test_edit_replaces_the_first_match_unless_asked_for_all() -> None:
    once = ToolInput(old_string="1", new_string="2")
    every = ToolInput(old_string="1", new_string="2", replace_all=True)
    assert (
        new_content("Edit", tool_input=once, current=TEXT) == b"a = 2\nb = 1\n"
    )
    assert (
        new_content("Edit", tool_input=every, current=TEXT) == b"a = 2\nb = 2\n"
    )


def test_an_edit_that_does_not_apply_gives_nothing() -> None:
    assert (
        new_content(
            "Edit",
            tool_input=ToolInput(old_string="9", new_string="2"),
            current=TEXT,
        )
        is None
    )
    assert (
        new_content("Edit", tool_input=ToolInput(new_string="2"), current=TEXT)
        is None
    )
    assert (
        new_content(
            "Edit",
            tool_input=ToolInput(old_string="1", new_string="2"),
            current=None,
        )
        is None
    )


def test_multi_edit_applies_each_edit_in_order() -> None:
    edits = FrozenList((edit("a", "c"), edit("c = 1", "c = 3")))
    assert (
        new_content(
            "MultiEdit", tool_input=ToolInput(edits=edits), current=TEXT
        )
        == b"c = 3\nb = 1\n"
    )
    assert (
        new_content("MultiEdit", tool_input=ToolInput(), current=TEXT) == TEXT
    )


def test_the_decision_sets_the_exit_code_and_report() -> None:
    allowed = Decision(
        allowed=True, changes=FrozenList(), conflicts=FrozenList(), message=""
    )
    blocked = Decision(
        allowed=False,
        changes=FrozenList(),
        conflicts=FrozenList(),
        message="no",
    )
    assert (exit_code(allowed), report(allowed)) == (ALLOWED, "")
    assert (exit_code(blocked), report(blocked)) == (BLOCKED, "no\n")
