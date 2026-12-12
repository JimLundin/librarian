import os
import sys
from argparse import ArgumentParser
from functools import partial
from pathlib import Path
from typing import Final, Literal, Protocol, final
lazy from collections.abc import Callable, Mapping, Sequence
lazy from typing import IO

from std.record import record

from librarian.core.agents import AGENT_ENV, SESSION_ENV, committer
from librarian.core.codemap import NoMergeBase, page, summary
from librarian.core.writes import report
from librarian.shell.application import Librarian, worktrees
from librarian.shell.interfaces import hook, mcp
lazy from librarian.core.agents import Committer

NO_AGENT: Final = "error: pass --agent, set LIBRARIAN_AGENT or commit from a Claude Code session"
OK: Final = 0
REFUSED: Final = 1


class Opener(Protocol):
    def __call__(
        self, start: Path, *, environment: Mapping[str, str]
    ) -> mcp.Application | None: ...


def _committer(value: str | None, *, fallback: Committer | None) -> Committer:
    found = committer(named=value, session=None) or fallback
    if found is None:
        raise SystemExit(NO_AGENT)
    return found


@final
@record
class Invocation:
    librarian: mcp.Application
    fallback: Committer | None
    worktree: Callable[[Path], mcp.Application | None]


@final
@record
class HookCommand:
    repo: str


@final
@record
class GateCommand:
    repo: str
    agent: str | None
    no_notify: bool

    def run(self, invocation: Invocation) -> int:
        decision = invocation.librarian.gate(
            _committer(self.agent, fallback=invocation.fallback),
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
        mcp.build_server(
            invocation.librarian,
            fallback=invocation.fallback,
            worktree=invocation.worktree,
        ).run()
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
    stdin: IO[str] = sys.stdin,
) -> int:
    match parse(argv):
        case HookCommand():
            return hook.run(stdin=stdin, env=environment)
        case command:
            return _in_repository(
                command,
                environment=environment,
                open_application=open_application,
            )


def _in_repository(
    command: GateCommand | McpCommand | MapCommand,
    *,
    environment: Mapping[str, str],
    open_application: Opener,
) -> int:
    match open_application(Path(command.repo), environment=environment):
        case None:
            raise SystemExit(NOT_A_REPOSITORY)
        case librarian:
            return command.run(
                Invocation(
                    librarian=librarian,
                    fallback=committer(
                        named=environment.get(AGENT_ENV),
                        session=environment.get(SESSION_ENV),
                    ),
                    worktree=worktrees(
                        partial(open_application, environment=environment)
                    ),
                )
            )
