import argparse
import os
from pathlib import Path
from typing import Annotated, Final
lazy from collections.abc import Sequence

from pydantic import Field, TypeAdapter

from librarian.core.leases import Mode
from librarian.shell.front.commands import (
    ClaimCommand,
    DiffCommand,
    ExpireCommand,
    GateCommand,
    GraphCommand,
    HookCommand,
    ImpactCommand,
    IndexCommand,
    McpCommand,
    NoticesCommand,
    ReleaseCommand,
    RenewCommand,
    StatusCommand,
    SymbolsCommand,
)
from librarian.shell.operations import Librarian

NOT_A_REPOSITORY: Final = "librarian: not inside a git repository"

type Command = Annotated[
    SymbolsCommand
    | DiffCommand
    | ClaimCommand
    | ReleaseCommand
    | RenewCommand
    | StatusCommand
    | NoticesCommand
    | ExpireCommand
    | IndexCommand
    | GraphCommand
    | ImpactCommand
    | HookCommand
    | GateCommand
    | McpCommand,
    Field(discriminator="command"),
]
COMMAND: Final = TypeAdapter[Command](Command)


def _agent_option(parser: argparse.ArgumentParser) -> None:
    _ = parser.add_argument("--agent")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="librarian",
        description="Symbol-level leases for parallel coding agents.",
    )
    _ = parser.add_argument(
        "--repo", default=".", help="path inside the repository (default: cwd)"
    )
    sub = parser.add_subparsers(dest="command", required=True)

    found = sub.add_parser("symbols", help="list symbols in a file")
    _ = found.add_argument("path")

    found = sub.add_parser(
        "diff", help="symbol-level diff of a file against a revision"
    )
    _ = found.add_argument("path")
    _ = found.add_argument("--rev", default="HEAD")

    found = sub.add_parser("claim", help="claim symbols (all or nothing)")
    _ = found.add_argument("symbols", nargs="+")
    _ = found.add_argument("--mode", choices=list(Mode), default=Mode.BODY)
    _ = found.add_argument("--intent", default="")
    _agent_option(found)

    found = sub.add_parser("release", help="release some or all of your leases")
    _ = found.add_argument("symbols", nargs="*")
    _agent_option(found)

    _agent_option(sub.add_parser("renew", help="extend all your leases"))
    _agent_option(sub.add_parser("status", help="show active leases"))

    found = sub.add_parser("notices", help="show change notices for an agent")
    _agent_option(found)
    _ = found.add_argument(
        "--peek", action="store_true", help="do not mark as seen"
    )

    _ = sub.add_parser("expire", help="drop expired leases")

    found = sub.add_parser("index", help="build the SCIP index")
    _ = found.add_argument(
        "--command",
        dest="command_line",
        action="append",
        help="indexer command (repeatable; may use {project} and {output}); default: auto-detect",
    )

    found = sub.add_parser(
        "graph",
        help="who uses a symbol, and how (or, with --deps, what it uses)",
    )
    _ = found.add_argument("symbols", nargs="+")
    _ = found.add_argument("--deps", action="store_true")
    _ = found.add_argument(
        "--kinds",
        help="comma-separated: call,type,member,import,implements,ref",
    )

    found = sub.add_parser(
        "impact",
        help="everything transitively affected by changing symbols, and its tests",
    )
    _ = found.add_argument("symbols", nargs="+")
    _ = found.add_argument(
        "--depth", type=int, help="max hops (default: unlimited)"
    )
    _ = found.add_argument(
        "--tests", action="store_true", help="print only the affected tests"
    )

    _ = sub.add_parser(
        "hook", help="Claude Code PreToolUse hook (reads JSON on stdin)"
    )

    found = sub.add_parser("gate", help="pre-commit check of staged changes")
    _agent_option(found)
    _ = found.add_argument("--no-notify", action="store_true")

    _ = sub.add_parser("mcp", help="run the MCP server over stdio")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    namespace = build_parser().parse_args(argv)
    command = COMMAND.validate_python(vars(namespace))
    match Librarian.at(Path(command.repo), os.environ):
        case None:
            raise SystemExit(NOT_A_REPOSITORY)
        case librarian:
            return command.run(librarian)
