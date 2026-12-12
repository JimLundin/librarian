from functools import reduce
from pathlib import PurePath
from typing import Final, NotRequired, TypedDict, final, override
lazy from collections.abc import Sequence

from std.collections import FrozenOrderedSet
from std.record import record

from librarian.core.agents import ToolUseId, identity
lazy from librarian.core.agents import Identity
lazy from librarian.core.check import Decision

UNNAMED: Final = "Librarian blocked this edit: it has no agent to hold it. Run it as a Claude Code hook, which names the session, or set LIBRARIAN_AGENT."
ALLOWED: Final = 0
BLOCKED: Final = 2


class EditInput(TypedDict, extra_items=object):
    old_string: NotRequired[str]
    new_string: NotRequired[str]
    replace_all: NotRequired[bool]


class ToolInput(TypedDict, extra_items=object):
    old_string: NotRequired[str]
    new_string: NotRequired[str]
    replace_all: NotRequired[bool]
    file_path: NotRequired[str]
    content: NotRequired[str]
    edits: NotRequired[Sequence[EditInput]]


class Payload(TypedDict, extra_items=object):
    tool_name: NotRequired[str]
    tool_input: NotRequired[ToolInput]
    cwd: NotRequired[str]
    session_id: NotRequired[str]
    agent_id: NotRequired[str]
    tool_use_id: NotRequired[str]


WRITE: Final = "Write"
EDIT: Final = "Edit"
MULTI_EDIT: Final = "MultiEdit"
WRITE_TOOLS: Final = FrozenOrderedSet((WRITE, EDIT, MULTI_EDIT))
LIBRARIAN_TOOLS: Final = "mcp__librarian__"


@final
@record
class WriteRequest:
    tool: str
    target: PurePath
    cwd: str
    agent: Identity
    tool_input: ToolInput


@final
@record
class Caller:
    tool_use: ToolUseId
    cwd: str
    agent: Identity


@final
@record
class Unnamed:
    @override
    def __str__(self) -> str:
        return UNNAMED


def hook_request(
    payload: Payload, *, named: str | None, cwd: str
) -> WriteRequest | Caller | Unnamed | None:
    where = payload.get("cwd") or cwd
    agent = identity(
        named=named,
        session=payload.get("session_id"),
        agent=payload.get("agent_id"),
    )
    match payload, agent:
        case {
            "tool_name": tool,
            "tool_input": {"file_path": file_path} as tool_input,
        }, _ if tool in WRITE_TOOLS and file_path:
            if agent is None:
                return Unnamed()
            return WriteRequest(
                tool=tool,
                target=PurePath(where) / file_path,
                cwd=where,
                agent=agent,
                tool_input=tool_input,
            )
        case {"tool_name": tool, "tool_use_id": tool_use}, found if (
            tool.startswith(LIBRARIAN_TOOLS) and found is not None
        ):
            return Caller(tool_use=ToolUseId(tool_use), cwd=where, agent=found)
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
