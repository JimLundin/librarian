import os
import sys
from pathlib import Path
from typing import Final
lazy from collections.abc import Callable, Mapping
lazy from typing import IO

from pydantic import TypeAdapter, ValidationError

from librarian.core.claims import AGENT_ENV
from librarian.core.writes import (
    ALLOWED,
    Payload,
    WriteRequest,
    exit_code,
    report,
    write_request,
)
from librarian.shell.application import Librarian
lazy from librarian.core.check import Decision

PAYLOAD: Final = TypeAdapter(Payload)


def _decode(text: str) -> Payload:
    try:
        return PAYLOAD.validate_json(text)
    except ValidationError:
        return Payload()


def _decision(request: WriteRequest, env: Mapping[str, str]) -> Decision | None:
    match Librarian.at(Path(request.cwd), env):
        case None:
            return None
        case librarian:
            return librarian.check_write(request)


def _judge(
    request: WriteRequest, stderr: IO[str], env: Mapping[str, str]
) -> int:
    match _decision(request, env):
        case None:
            return ALLOWED
        case decision:
            _ = stderr.write(report(decision))
            return exit_code(decision)


def run(
    stdin: IO[str] = sys.stdin,
    stderr: IO[str] = sys.stderr,
    env: Mapping[str, str] = os.environ,
    cwd: Callable[[], Path] = Path.cwd,
) -> int:
    match write_request(_decode(stdin.read()), env.get(AGENT_ENV), str(cwd())):
        case None:
            return ALLOWED
        case request:
            return _judge(request, stderr, env)
