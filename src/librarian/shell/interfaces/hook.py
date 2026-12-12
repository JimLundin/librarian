import os
import sys
from pathlib import Path
from typing import Final, Protocol
lazy from collections.abc import Callable, Mapping
lazy from typing import IO

from pydantic import TypeAdapter, ValidationError

from librarian.core.agents import AGENT_ENV
from librarian.core.writes import (
    ALLOWED,
    BLOCKED,
    Caller,
    Payload,
    Unnamed,
    WriteRequest,
    exit_code,
    hook_request,
    report,
)
from librarian.shell.application import Librarian
lazy from librarian.core.agents import Identity, ToolUseId
lazy from librarian.core.check import Decision

PAYLOAD: Final = TypeAdapter(Payload)


class Callers(Protocol):
    def record_caller(
        self, tool_use: ToolUseId, *, agent: Identity
    ) -> None: ...


class Application(Protocol):
    def check_write(self, request: WriteRequest) -> Decision | None: ...

    @property
    def callers(self) -> Callers: ...


class Opener(Protocol):
    def __call__(
        self, start: Path, *, environment: Mapping[str, str]
    ) -> Application | None: ...


def _decode(text: str) -> Payload:
    try:
        return PAYLOAD.validate_json(text)
    except ValidationError:
        return Payload()


def _decision(
    request: WriteRequest, *, env: Mapping[str, str], open_application: Opener
) -> Decision | None:
    match open_application(Path(request.cwd), environment=env):
        case None:
            return None
        case librarian:
            return librarian.check_write(request)


def _judge(
    request: WriteRequest,
    *,
    stderr: IO[str],
    env: Mapping[str, str],
    open_application: Opener,
) -> int:
    match _decision(request, env=env, open_application=open_application):
        case None:
            return ALLOWED
        case decision:
            _ = stderr.write(report(decision))
            return exit_code(decision)


def _record(
    caller: Caller, *, env: Mapping[str, str], open_application: Opener
) -> int:
    librarian = open_application(Path(caller.cwd), environment=env)
    if librarian is not None:
        librarian.callers.record_caller(caller.tool_use, agent=caller.agent)
    return ALLOWED


def run(
    *,
    stdin: IO[str] = sys.stdin,
    stderr: IO[str] = sys.stderr,
    env: Mapping[str, str] = os.environ,
    cwd: Callable[[], Path] = Path.cwd,
    open_application: Opener = Librarian.at,
) -> int:
    match hook_request(
        _decode(stdin.read()), named=env.get(AGENT_ENV), cwd=str(cwd())
    ):
        case None:
            return ALLOWED
        case Unnamed() as unnamed:
            _ = stderr.write(f"{unnamed}\n")
            return BLOCKED
        case Caller() as caller:
            return _record(caller, env=env, open_application=open_application)
        case request:
            return _judge(
                request,
                stderr=stderr,
                env=env,
                open_application=open_application,
            )
