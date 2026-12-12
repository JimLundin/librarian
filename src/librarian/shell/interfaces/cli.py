import os
import sys
from argparse import ArgumentParser
from pathlib import Path
from typing import Final, Literal, Protocol, final
lazy from collections.abc import Mapping, Sequence

from std.record import record

from librarian.core.claims import AGENT_ENV, agent_name
from librarian.core.codemap import NoMergeBase, page, summary
from librarian.core.writes import report
from librarian.shell.application import Librarian
from librarian.shell.interfaces import hook, mcp
lazy from librarian.core.holds import AgentName

NO_AGENT: Final = "error: pass --agent or set LIBRARIAN_AGENT"
OK: Final = 0
REFUSED: Final = 1


class Opener(Protocol):
    def __call__(
        self, start: Path, *, environment: Mapping[str, str]
    ) -> mcp.Application | None: ...


def _agent(value: str | None, *, environment: str | None) -> AgentName:
    found = agent_name(value, environment=environment)
    if found is None:
        raise SystemExit(NO_AGENT)
    return found


@final
@record
class Invocation:
    librarian: mcp.Application
    agent: str | None


@final
@record
class HookCommand:
    repo: str

    @staticmethod
    def run(_invocation: Invocation) -> int:
        return hook.run()


@final
@record
class GateCommand:
    repo: str
    agent: str | None
    no_notify: bool

    def run(self, invocation: Invocation) -> int:
        decision = invocation.librarian.gate(
            _agent(self.agent, environment=invocation.agent),
            notify=not self.no_notify,
        )
        _ = sys.stderr.write(report(decision))
        return OK if decision.allowed else REFUSED


@final
@record
class McpCommand:
    repo: str

    @staticmethod
    def run(invocation: Invocation) -> int:
        mcp.build_server(invocation.librarian, agent=invocation.agent).run()
        return OK


@final
@record
class MapCommand:
    repo: str
    base: str | None
    summary: bool

    def run(self, invocation: Invocation) -> int:
        match invocation.librarian.codemap(self.base):
            case NoMergeBase() as unrelated:
                _ = sys.stderr.write(f"librarian: {unrelated}\n")
                return REFUSED
            case codemap:
                _ = sys.stdout.write(
                    summary(codemap) if self.summary else page(codemap)
                )
                return OK


NOT_A_REPOSITORY: Final = "librarian: not inside a git repository"

type Command = HookCommand | GateCommand | McpCommand | MapCommand


@final
class Arguments:
    command: Literal["hook", "gate", "mcp", "map"] = "mcp"
    repo: str = "."
    agent: str | None = None
    no_notify: bool = False
    base: str | None = None
    summary: bool = False

    def parsed(self) -> Command:
        match self.command:
            case "hook":
                return HookCommand(repo=self.repo)
            case "gate":
                return GateCommand(
                    repo=self.repo, agent=self.agent, no_notify=self.no_notify
                )
            case "mcp":
                return McpCommand(repo=self.repo)
            case _:
                return MapCommand(
                    repo=self.repo, base=self.base, summary=self.summary
                )


def build_parser() -> ArgumentParser:
    parser = ArgumentParser(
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


def parse(argv: Sequence[str] | None) -> Command:
    return build_parser().parse_args(argv, namespace=Arguments()).parsed()


def main(
    argv: Sequence[str] | None = None,
    *,
    environment: Mapping[str, str] = os.environ,
    open_application: Opener = Librarian.at,
) -> int:
    command = parse(argv)
    match open_application(Path(command.repo), environment=environment):
        case None:
            raise SystemExit(NOT_A_REPOSITORY)
        case librarian:
            return command.run(
                Invocation(
                    librarian=librarian, agent=environment.get(AGENT_ENV)
                )
            )
