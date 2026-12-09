import os
import sys
from pathlib import Path
lazy from collections.abc import Mapping
lazy from typing import IO

from pydantic import TypeAdapter, ValidationError

from librarian.core.hook import (
    ALLOWED,
    Payload,
    WriteRequest,
    exit_code,
    new_content,
    report,
    write_request,
)
from librarian.core.leases import AGENT_ENV
from librarian.shell.files import read_optional
from librarian.shell.git import db_path, find_root, relpath
from librarian.shell.leases import LeaseStore, check_write

PAYLOAD = TypeAdapter(Payload)


def _decode(text: str) -> Payload | None:
    try:
        return PAYLOAD.validate_json(text)
    except ValidationError:
        return None


def _request(text: str, env: Mapping[str, str]) -> WriteRequest | None:
    payload = _decode(text)
    return (
        write_request(payload, env.get(AGENT_ENV), str(Path.cwd()))
        if payload is not None
        else None
    )


def _verdict(
    root: Path, rel: str, request: WriteRequest, stderr: IO[str]
) -> int:
    target = root / rel
    current = read_optional(target)
    proposed = new_content(request.tool, request.tool_input, current)
    if proposed is None:
        return ALLOWED
    decision = check_write(
        LeaseStore(db_path(root)), request.agent, rel, current, proposed
    )
    _ = stderr.write(report(decision))
    return exit_code(decision)


def _judge(request: WriteRequest, stderr: IO[str]) -> int:
    root = find_root(Path(request.cwd))
    rel = relpath(root, request.target)
    return _verdict(root, rel, request, stderr) if rel is not None else ALLOWED


def run(
    stdin: IO[str] = sys.stdin,
    stderr: IO[str] = sys.stderr,
    env: Mapping[str, str] = os.environ,
) -> int:
    request = _request(stdin.read(), env)
    return _judge(request, stderr) if request is not None else ALLOWED
