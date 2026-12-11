from functools import reduce
from pathlib import PurePath
from typing import Final, NotRequired, TypedDict, final
lazy from collections.abc import Sequence

from pydantic import JsonValue
from standards_runtime.collections import FrozenOrderedSet
from standards_runtime.records import record

lazy from librarian.core.check import Decision

UNKNOWN_AGENT: Final = "unknown-agent"
ALLOWED: Final = 0
BLOCKED: Final = 2


class EditInput(TypedDict, extra_items=JsonValue):
    old_string: NotRequired[str]
    new_string: NotRequired[str]
    replace_all: NotRequired[bool]


class ToolInput(TypedDict, extra_items=JsonValue):
    old_string: NotRequired[str]
    new_string: NotRequired[str]
    replace_all: NotRequired[bool]
    file_path: NotRequired[str]
    content: NotRequired[str]
    edits: NotRequired[Sequence[EditInput]]


class Payload(TypedDict, extra_items=JsonValue):
    tool_name: NotRequired[str]
    tool_input: NotRequired[ToolInput]
    cwd: NotRequired[str]
    session_id: NotRequired[str]


WRITE: Final = "Write"
EDIT: Final = "Edit"
MULTI_EDIT: Final = "MultiEdit"
WRITE_TOOLS: Final = FrozenOrderedSet((WRITE, EDIT, MULTI_EDIT))


@final
@record
class WriteRequest:
    tool: str
    target: PurePath
    cwd: str
    agent: str
    tool_input: ToolInput


def write_request(
    payload: Payload, *, agent: str | None, cwd: str
) -> WriteRequest | None:
    match payload:
        case {
            "tool_name": tool,
            "tool_input": {"file_path": file_path} as tool_input,
        } if tool in WRITE_TOOLS and file_path:
            where = payload.get("cwd") or cwd
            return WriteRequest(
                tool=tool,
                target=PurePath(where) / file_path,
                cwd=where,
                agent=agent or payload.get("session_id") or UNKNOWN_AGENT,
                tool_input=tool_input,
            )
        case _:
            return None


def _apply(text: str | None, edit: EditInput) -> str | None:
    match text, edit:
        case str(), {"old_string": old, "new_string": new} if old in text:
            return text.replace(old, new, -1 if edit.get("replace_all") else 1)
        case _:
            return None


def _edits(tool: str, *, tool_input: ToolInput) -> Sequence[EditInput]:
    match tool_input:
        case {"edits": edits} if tool == MULTI_EDIT:
            return edits
        case _ if tool == MULTI_EDIT:
            return ()
        case _:
            return (_edit(tool_input),)


def _edit(tool_input: ToolInput) -> EditInput:
    match tool_input:
        case {"old_string": old, "new_string": new, "replace_all": every}:
            return EditInput(old_string=old, new_string=new, replace_all=every)
        case {"old_string": old, "new_string": new}:
            return EditInput(old_string=old, new_string=new)
        case _:
            return EditInput()


def _written(tool_input: ToolInput) -> bytes | None:
    match tool_input:
        case {"content": content}:
            return content.encode()
        case _:
            return None


def new_content(
    tool: str, *, tool_input: ToolInput, current: bytes | None
) -> bytes | None:
    if tool == WRITE:
        return _written(tool_input)
    if current is None:
        return None
    original: str | None = current.decode(errors="surrogateescape")
    text = reduce(_apply, _edits(tool, tool_input=tool_input), original)
    return text.encode(errors="surrogateescape") if text is not None else None


def exit_code(decision: Decision) -> int:
    return ALLOWED if decision.allowed else BLOCKED


def report(decision: Decision) -> str:
    return "" if decision.allowed else f"{decision.message}\n"
