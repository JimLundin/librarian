from dataclasses import dataclass
from typing import Literal
lazy from pathlib import Path

from ordered.types import FrozenList

from librarian.core import render
from librarian.core.edges import parse_kinds
from librarian.shell.console import OK, write
from librarian.shell.graph import GraphStore, load_graph
from librarian.shell.index import build_index, read_meta
lazy from librarian.core.wire import Listed


def _graph(root: Path) -> GraphStore:
    store = load_graph(root)
    write(render.graph_header(store.stats()))
    return store


@dataclass(frozen=True, slots=True)
class IndexCommand:
    command: Literal["index"]
    repo: str
    command_line: Listed[str] | None

    def run(self, root: Path) -> int:
        path = build_index(root, self.command_line or ())
        meta = read_meta(path)
        stats = load_graph(root).stats()
        write(render.indexed(len(meta.files), meta.commit, stats, str(path)))
        return OK


@dataclass(frozen=True, slots=True)
class GraphCommand:
    command: Literal["graph"]
    repo: str
    symbols: Listed[str]
    deps: bool
    kinds: str | None

    def run(self, root: Path) -> int:
        store = _graph(root)
        kinds = parse_kinds(self.kinds)
        lookup = store.edges_from if self.deps else store.edges_to
        write(
            render.lines(
                FrozenList(
                    render.edge(sid, edge, dependencies=self.deps)
                    for sid in self.symbols
                    for edge in lookup(sid, kinds)
                )
            )
        )
        return OK


@dataclass(frozen=True, slots=True)
class ImpactCommand:
    command: Literal["impact"]
    repo: str
    symbols: Listed[str]
    depth: int | None
    tests: bool

    def run(self, root: Path) -> int:
        store = _graph(root)
        reach = store.impact(self.symbols, self.depth)
        tests = store.affected_tests(self.symbols, self.depth)
        write(
            render.lines(tests) if self.tests else render.impact(reach, tests)
        )
        return OK
