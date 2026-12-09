"""Claude Code PreToolUse hook: check every Write/Edit/MultiEdit before it lands.

Reads the hook payload on stdin, works out the file's new content, diffs it at
symbol level and checks the agent's leases. Exit 0 lets the edit through
(auto-claiming free symbols); exit 2 blocks it and the message on stderr is
shown to the agent, which can then re-plan.

Agent identity: $LIBRARIAN_AGENT if set (recommended: the Conductor sets it
per agent), otherwise the Claude Code session id.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import IO, Mapping

from .check import check_write
from .leases import LeaseStore
from .repo import db_path, find_root, relpath

WRITE_TOOLS = {"Write", "Edit", "MultiEdit"}


def _apply_edit(
    text: str, old: str, new: str, replace_all: bool = False
) -> str | None:
    if old not in text:
        return None  # the tool itself will fail; nothing for us to judge
    return text.replace(old, new) if replace_all else text.replace(old, new, 1)


def new_content(
    tool: str, tool_input: Mapping, current: bytes | None
) -> bytes | None:
    if tool == "Write":
        return str(tool_input.get("content", "")).encode()
    if current is None:
        return None
    text: str | None = current.decode(errors="surrogateescape")
    edits = tool_input.get("edits") if tool == "MultiEdit" else [tool_input]
    for e in edits or []:
        if text is None:
            return None
        text = _apply_edit(
            text,
            e.get("old_string", ""),
            e.get("new_string", ""),
            bool(e.get("replace_all")),
        )
    return None if text is None else text.encode(errors="surrogateescape")


def run(
    stdin: IO[str] = sys.stdin,
    stderr: IO[str] = sys.stderr,
    env: Mapping[str, str] = os.environ,
) -> int:
    try:
        payload = json.load(stdin)
    except json.JSONDecodeError:
        return 0  # never break the agent over a malformed payload
    tool = payload.get("tool_name")
    if tool not in WRITE_TOOLS:
        return 0
    tool_input = payload.get("tool_input") or {}
    file_path = tool_input.get("file_path")
    if not file_path:
        return 0

    cwd = payload.get("cwd") or os.getcwd()
    root = find_root(cwd)
    target = (
        Path(file_path)
        if Path(file_path).is_absolute()
        else Path(cwd) / file_path
    )
    rel = relpath(root, target)
    if rel is None:
        return 0  # outside the repository

    current = target.read_bytes() if target.exists() else None
    proposed = new_content(tool, tool_input, current)
    if proposed is None:
        return 0

    agent = (
        env.get("LIBRARIAN_AGENT")
        or payload.get("session_id")
        or "unknown-agent"
    )
    store = LeaseStore(db_path(root))
    try:
        decision = check_write(store, agent, rel, current, proposed)
    finally:
        store.close()
    if decision.allowed:
        return 0
    print(decision.message, file=stderr)
    return 2
