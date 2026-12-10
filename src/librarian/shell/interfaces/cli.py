import argparse
import os
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Final, Literal, Protocol, final
lazy from collections.abc import Callable, Mapping, Sequence

from pydantic import Field, TypeAdapter

from librarian.core.claims import AGENT_ENV, agent_name
from librarian.core.codemap import page, summary
from librarian.core.writes import report
from librarian.shell.application import Librarian
from librarian.shell.interfaces import hook, mcp
lazy from librarian.core.check import Decision
lazy from librarian.core.codemap import CodeMap
lazy from librarian.core.holds import AgentName

NO_AGENT: Final = "error: pass --agent or set LIBRARIAN_AGENT"
OK: Final = 0
REFUSED: Final = 1


class Application(mcp.Application, Protocol):
    def gate(self, agent: AgentName, *, notify: bool) -> Decision: ...

    def codemap(self, base: str | None) -> CodeMap: ...


type Opener = Callable[[Path, Mapping[str, str]], Application | None]


def _agent(value: str | None, environment: str | None) -> AgentName:
    found = agent_name(value, environment)
    if found is None:
        raise SystemExit(NO_AGENT)
    return found


@final
@dataclass(frozen=True, slots=True)
class HookCommand:
    command: Literal["hook"]
    repo: str

    @staticmethod
    def run(_librarian: Application, _agent: str | None) -> int:
        return hook.run()


@final
@dataclass(frozen=True, slots=True)
class GateCommand:
    command: Literal["gate"]
    repo: str
    agent: str | None
    no_notify: bool

    def run(self, librarian: Application, agent: str | None) -> int:
        decision = librarian.gate(
            _agent(self.agent, agent), notify=not self.no_notify
        )
        _ = sys.stderr.write(report(decision))
        return OK if decision.allowed else REFUSED


@final
@dataclass(frozen=True, slots=True)
class McpCommand:
    command: Literal["mcp"]
    repo: str

    @staticmethod
    def run(librarian: Application, agent: str | None) -> int:
        mcp.build_server(librarian, agent).run()
        return OK


@final
@dataclass(frozen=True, slots=True)
class MapCommand:
    command: Literal["map"]
    repo: str
    base: str | None
    summary: bool

    def run(self, librarian: Application, _agent: str | None) -> int:
        codemap = librarian.codemap(self.base)
        _ = sys.stdout.write(
            summary(codemap) if self.summary else page(codemap)
        )
        return OK


NOT_A_REPOSITORY: Final = "librarian: not inside a git repository"

type Command = Annotated[
    HookCommand | GateCommand | McpCommand | MapCommand,
    Field(discriminator="command"),
]
COMMAND: Final = TypeAdapter[Command](Command)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="librarian",
        description="Symbol-level holds for parallel coding agents.",
    )
    _ = parser.add_argument(
        "--repo", default=".", help="path inside the repository (default: cwd)"
    )
    sub = parser.add_subparsers(dest="command", required=True)

    _ = sub.add_parser("mcp", help="run the MCP server over stdio")

    _ = sub.add_parser(
        "hook", help="Claude Code PreToolUse hook (reads JSON on stdin)"
    )

    found = sub.add_parser("gate", help="pre-commit check of staged changes")
    _ = found.add_argument("--agent")
    _ = found.add_argument("--no-notify", action="store_true")

    drawn = sub.add_parser(
        "map", help="write an HTML map of the codebase to stdout for CI"
    )
    _ = drawn.add_argument(
        "--base", help="mark the symbols changed since this revision"
    )
    _ = drawn.add_argument(
        "--summary",
        action="store_true",
        help="write a Markdown summary instead of the HTML",
    )
    return parser


def main(
    argv: Sequence[str] | None = None,
    environment: Mapping[str, str] = os.environ,
    open_application: Opener = Librarian.at,
) -> int:
    namespace = build_parser().parse_args(argv)
    command: Command = COMMAND.validate_python(vars(namespace))
    match open_application(Path(command.repo), environment):
        case None:
            raise SystemExit(NOT_A_REPOSITORY)
        case librarian:
            return command.run(librarian, environment.get(AGENT_ENV))
