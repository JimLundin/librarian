from dataclasses import dataclass
from pathlib import PurePath
from typing import NotRequired, TypedDict
lazy from collections.abc import Sequence

from ordered.types import FrozenOrderedSet

lazy from librarian.core.check import Decision

UNKNOWN_AGENT = "unknown-agent"
ALLOWED = 0
BLOCKED = 2


class EditInput(TypedDict):
    old_string: NotRequired[str]
    new_string: NotRequired[str]
    replace_all: NotRequired[bool]


class ToolInput(EditInput):
    file_path: NotRequired[str]
    content: NotRequired[str]
    edits: NotRequired[Sequence[EditInput]]


class Payload(TypedDict):
    tool_name: NotRequired[str]
    tool_input: NotRequired[ToolInput]
    cwd: NotRequired[str]
    session_id: NotRequired[str]


WRITE = "Write"
EDIT = "Edit"
MULTI_EDIT = "MultiEdit"
WRITE_TOOLS = FrozenOrderedSet((WRITE, EDIT, MULTI_EDIT))


@dataclass(frozen=True, slots=True)
class WriteRequest:
    tool: str
    target: PurePath
    cwd: str
    agent: str
    tool_input: ToolInput


def write_request(
    payload: Payload, agent: str | None, cwd: str
) -> WriteRequest | None:
    match payload:
        case {
            "tool_name": tool,
            "tool_input": {"file_path": file_path} as tool_input,
        } if tool in WRITE_TOOLS and file_path:
            where = payload.get("cwd") or cwd
            return WriteRequest(
                tool,
                PurePath(where) / file_path,
                where,
                agent or payload.get("session_id") or UNKNOWN_AGENT,
                tool_input,
            )
        case _:
            return None


def _apply(text: str | None, edit: EditInput) -> str | None:
    match text, edit:
        case str(), {"old_string": old, "new_string": new} if old in text:
            return text.replace(old, new, -1 if edit.get("replace_all") else 1)
        case _:
            return None


def _edits(tool: str, tool_input: ToolInput) -> Sequence[EditInput]:
    match tool_input:
        case {"edits": edits} if tool == MULTI_EDIT:
            return edits
        case _ if tool == MULTI_EDIT:
            return ()
        case _:
            return (tool_input,)


def _written(tool_input: ToolInput) -> bytes | None:
    match tool_input:
        case {"content": content}:
            return content.encode()
        case _:
            return None


def new_content(
    tool: str, tool_input: ToolInput, current: bytes | None
) -> bytes | None:
    if tool == WRITE:
        return _written(tool_input)
    if current is None:
        return None
    text: str | None = current.decode(errors="surrogateescape")
    for edit in _edits(tool, tool_input):
        text = _apply(text, edit)
    return text.encode(errors="surrogateescape") if text is not None else None


def exit_code(decision: Decision) -> int:
    return ALLOWED if decision.allowed else BLOCKED


def report(decision: Decision) -> str:
    return "" if decision.allowed else f"{decision.message}\n"
