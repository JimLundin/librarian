from dataclasses import dataclass
from typing import Literal
lazy from pathlib import Path

from ordered.types import FrozenList

from librarian.core import render
from librarian.core.diff import diff_source
from librarian.core.symbols import extract
from librarian.shell import gate, hook
from librarian.shell.console import OK, agent, rel, write
from librarian.shell.files import read_optional
from librarian.shell.git import read_revision
from librarian.shell.mcp import build_server


@dataclass(frozen=True, slots=True)
class SymbolsCommand:
    command: Literal["symbols"]
    repo: str
    path: str

    def run(self, root: Path) -> int:
        found = rel(root, self.path)
        symbols = extract(found, (root / found).read_bytes()).values()
        write(
            render.lines(
                FrozenList(render.symbol(symbol) for symbol in symbols)
            )
        )
        return OK


@dataclass(frozen=True, slots=True)
class DiffCommand:
    command: Literal["diff"]
    repo: str
    path: str
    rev: str

    def run(self, root: Path) -> int:
        found = rel(root, self.path)
        changes = diff_source(
            found,
            read_revision(root, found, self.rev),
            read_optional(root / found),
        )
        write(render.lines(FrozenList(str(change) for change in changes)))
        return OK


@dataclass(frozen=True, slots=True)
class HookCommand:
    command: Literal["hook"]
    repo: str

    @staticmethod
    def run(_root: Path) -> int:
        return hook.run()


@dataclass(frozen=True, slots=True)
class GateCommand:
    command: Literal["gate"]
    repo: str
    agent: str | None
    no_notify: bool

    def run(self, root: Path) -> int:
        return gate.run(
            root, agent(self.agent), notify_agents=not self.no_notify
        )


@dataclass(frozen=True, slots=True)
class McpCommand:
    command: Literal["mcp"]
    repo: str

    @staticmethod
    def run(root: Path) -> int:
        build_server(root).run()
        return OK
