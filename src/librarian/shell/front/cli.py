import argparse
import os
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Final, Literal, final
lazy from collections.abc import Sequence

from ordered.types import FrozenList
from pydantic import Field, TypeAdapter

from librarian.core import render
from librarian.core.edges import parse_kinds
from librarian.core.indexers import missing_message
from librarian.core.leases import AGENT_ENV, Mode, Request, agent_name
from librarian.core.writes import report
from librarian.shell.front import hook
from librarian.shell.front.mcp import build_server
from librarian.shell.operations import Librarian
lazy from librarian.core.wire import Listed

NO_AGENT: Final = "error: pass --agent or set LIBRARIAN_AGENT"
OK: Final = 0
REFUSED: Final = 1


def _write(text: str) -> None:
    _ = sys.stdout.write(text)


def _agent(value: str | None) -> str:
    found = agent_name(value, os.environ.get(AGENT_ENV))
    if found is None:
        raise SystemExit(NO_AGENT)
    return found


def _path(librarian: Librarian, path: str) -> str:
    return librarian.relative(Path.cwd() / path)


def _graph(librarian: Librarian) -> Librarian:
    _write(render.graph_header(librarian.stats()))
    return librarian


@final
@dataclass(frozen=True, slots=True)
class SymbolsCommand:
    command: Literal["symbols"]
    repo: str
    path: str

    def run(self, librarian: Librarian) -> int:
        symbols = librarian.symbols(_path(librarian, self.path))
        _write(
            render.lines(FrozenList(render.symbol(found) for found in symbols))
        )
        return OK


@final
@dataclass(frozen=True, slots=True)
class DiffCommand:
    command: Literal["diff"]
    repo: str
    path: str
    rev: str

    def run(self, librarian: Librarian) -> int:
        changes = librarian.diff(_path(librarian, self.path), self.rev)
        _write(render.lines(FrozenList(str(change) for change in changes)))
        return OK


@final
@dataclass(frozen=True, slots=True)
class ClaimCommand:
    command: Literal["claim"]
    repo: str
    symbols: Listed[str]
    mode: Mode
    intent: str
    agent: str | None

    def run(self, librarian: Librarian) -> int:
        result = librarian.claim(
            _agent(self.agent),
            FrozenList(Request(sid, self.mode) for sid in self.symbols),
            self.intent,
        )
        _write(render.claim(result))
        return OK if result.ok else REFUSED


@final
@dataclass(frozen=True, slots=True)
class ReleaseCommand:
    command: Literal["release"]
    repo: str
    symbols: Listed[str]
    agent: str | None

    def run(self, librarian: Librarian) -> int:
        _write(
            f"released {librarian.release(_agent(self.agent), self.symbols)}\n"
        )
        return OK


@final
@dataclass(frozen=True, slots=True)
class RenewCommand:
    command: Literal["renew"]
    repo: str
    agent: str | None

    def run(self, librarian: Librarian) -> int:
        _write(f"renewed {librarian.renew(_agent(self.agent))}\n")
        return OK


@final
@dataclass(frozen=True, slots=True)
class StatusCommand:
    command: Literal["status"]
    repo: str
    agent: str | None

    def run(self, librarian: Librarian) -> int:
        _write(render.status(librarian.held(self.agent)))
        return OK


@final
@dataclass(frozen=True, slots=True)
class NoticesCommand:
    command: Literal["notices"]
    repo: str
    agent: str | None
    peek: bool

    def run(self, librarian: Librarian) -> int:
        found = librarian.notices(_agent(self.agent), mark_seen=not self.peek)
        _write(render.lines(FrozenList(notice.message for notice in found)))
        return OK


@final
@dataclass(frozen=True, slots=True)
class ExpireCommand:
    command: Literal["expire"]
    repo: str

    @staticmethod
    def run(librarian: Librarian) -> int:
        _write(f"expired {librarian.expire()}\n")
        return OK


@final
@dataclass(frozen=True, slots=True)
class IndexCommand:
    command: Literal["index"]
    repo: str
    command_line: Listed[str] | None

    def run(self, librarian: Librarian) -> int:
        indexed = librarian.build_index(self.command_line or ())
        _ = sys.stderr.write("".join(map(missing_message, indexed.missing)))
        _write(render.indexed(indexed.meta, indexed.stats, str(indexed.path)))
        return OK


@final
@dataclass(frozen=True, slots=True)
class GraphCommand:
    command: Literal["graph"]
    repo: str
    symbols: Listed[str]
    deps: bool
    kinds: str | None

    def run(self, librarian: Librarian) -> int:
        graph = _graph(librarian)
        kinds = parse_kinds(self.kinds)
        lookup = graph.dependencies if self.deps else graph.dependents
        _write(
            render.lines(
                FrozenList(
                    render.edge(sid, edge, dependencies=self.deps)
                    for sid in self.symbols
                    for edge in lookup(sid, kinds)
                )
            )
        )
        return OK


@final
@dataclass(frozen=True, slots=True)
class ImpactCommand:
    command: Literal["impact"]
    repo: str
    symbols: Listed[str]
    depth: int | None
    tests: bool

    def run(self, librarian: Librarian) -> int:
        found = _graph(librarian).impact(self.symbols, self.depth)
        _write(
            render.lines(found.tests) if self.tests else render.impact(found)
        )
        return OK


@final
@dataclass(frozen=True, slots=True)
class HookCommand:
    command: Literal["hook"]
    repo: str

    @staticmethod
    def run(_librarian: Librarian) -> int:
        return hook.run()


@final
@dataclass(frozen=True, slots=True)
class GateCommand:
    command: Literal["gate"]
    repo: str
    agent: str | None
    no_notify: bool

    def run(self, librarian: Librarian) -> int:
        decision = librarian.gate(_agent(self.agent), notify=not self.no_notify)
        _ = sys.stderr.write(report(decision))
        return OK if decision.allowed else REFUSED


@final
@dataclass(frozen=True, slots=True)
class McpCommand:
    command: Literal["mcp"]
    repo: str

    @staticmethod
    def run(librarian: Librarian) -> int:
        build_server(librarian, os.environ.get(AGENT_ENV)).run()
        return OK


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
