"""Reference graph: which symbols depend on which, and how.

The graph is directed and typed: an Edge(src, dst, kind) says ``src`` uses
``dst`` by calling it, naming its type, touching its fields, importing it or
implementing it (see edges.py). Two sources feed it:

- ScipGraph (scip.py): exact references from a SCIP index built by a real
  indexer (``librarian index``). Authoritative for files unchanged since then.
- Names (here): tree-sitter call sites matched by simple name. Over-
  approximates (``x.save()`` counts as a reference to every ``save``), which is
  the safe direction for change notices. Covers new files, files edited since
  indexing, or everything when there is no index.

``load_graph`` returns the persistent GraphStore (graphdb.py), which keeps both
in SQLite next to the leases and updates incrementally. ScipGraph and
NameGraph are the in-memory builders it uses.
"""

from __future__ import annotations

import os
import shlex
import subprocess
import sys
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Protocol

from tree_sitter import Node

from .edges import Edge, kind_for_target
from .languages import LanguageSpec, parser_for, spec_for
from .symbols import DECL_KINDS, TOPLEVEL, Symbol, extract, innermost, symbol_id

if TYPE_CHECKING:
    from .graphdb import GraphStore


class Graph(Protocol):
    def edges_to(
        self, symbol_id: str
    ) -> list[Edge]: ...  # who uses it, and how
    def edges_from(
        self, symbol_id: str
    ) -> list[Edge]: ...  # what it uses, and how
    def dependents(self, symbol_id: str) -> set[str]: ...
    def dependencies(self, symbol_id: str) -> set[str]: ...


# ---------------------------------------------------------------------------
# Name-based heuristic
# ---------------------------------------------------------------------------


def _callee_name(node: Node, spec: LanguageSpec) -> str | None:
    """The simple name a call refers to: f(), a.b.f(), Foo::f(), f::<T>(), new F()."""
    callee = node.child_by_field_name(spec.call_fields[node.type])
    for _ in range(8):  # unwrap member access / paths / generics down to a name
        if callee is None or callee.type not in spec.member_fields:
            break
        callee = callee.child_by_field_name(spec.member_fields[callee.type])
    if callee is None or callee.type not in spec.identifier_types:
        return None
    return callee.text.decode()


def references(path: str, source: bytes) -> dict[str, set[str]]:
    """Map each symbol id in the file to the simple names it calls."""
    spec = spec_for(path)
    if spec is None:
        return {}
    symbols = [
        s for s in extract(path, source).values() if s.kind in DECL_KINDS
    ]
    out: dict[str, set[str]] = defaultdict(set)
    stack = [parser_for(spec).parse(source).root_node]
    while stack:
        node = stack.pop()
        if node.type in spec.call_fields:
            name = _callee_name(node, spec)
            if name:
                owner = innermost(
                    symbols, node.start_point[0] + 1, node.start_point[1]
                )
                out[owner.id if owner else symbol_id(path, TOPLEVEL)].add(name)
        stack.extend(node.children)
    return dict(out)


@dataclass
class NameGraph:
    """In-memory name-matched graph over a set of files."""

    edges: list[Edge] = field(default_factory=list)
    names_called: dict[str, set[str]] = field(
        default_factory=lambda: defaultdict(set)
    )
    callers_by_name: dict[str, set[tuple[str, str]]] = field(
        default_factory=lambda: defaultdict(set)
    )
    defs_by_name: dict[str, set[tuple[str, str]]] = field(
        default_factory=lambda: defaultdict(set)
    )

    @classmethod
    def build(
        cls, root: Path, files: list[str], defs_from: list[str] | None = None
    ) -> "NameGraph":
        """Callers come from ``files``; definitions from ``defs_from`` (default: same files)."""
        graph = cls()
        for rel in defs_from if defs_from is not None else files:
            source = _read(root, rel)
            if source is not None:
                for s in extract(rel, source).values():
                    if s.kind in DECL_KINDS:
                        graph.defs_by_name[s.name].add((s.id, s.kind))
        for rel in files:
            source = _read(root, rel)
            if source is None:
                continue
            for caller, names in references(rel, source).items():
                graph.names_called[caller] |= names
                for name in names:
                    graph.callers_by_name[name].add((caller, rel))
                    for target, target_kind in graph.defs_by_name.get(name, ()):
                        if target != caller:
                            graph.edges.append(
                                Edge(
                                    caller,
                                    target,
                                    kind_for_target(target_kind),
                                    rel,
                                    "name",
                                )
                            )
        return graph

    def edges_to(self, symbol_id: str) -> list[Edge]:
        # By name, so a symbol that no longer exists (removed, renamed) still finds its callers.
        name, kind = _simple_name(symbol_id), None
        for target, target_kind in self.defs_by_name.get(name, ()):
            if target == symbol_id:
                kind = target_kind
        return [
            Edge(caller, symbol_id, kind_for_target(kind), path, "name")
            for caller, path in sorted(self.callers_by_name.get(name, ()))
            if caller != symbol_id
        ]

    def edges_from(self, symbol_id: str) -> list[Edge]:
        return [e for e in self.edges if e.src == symbol_id]

    def dependents(self, symbol_id: str) -> set[str]:
        return {e.src for e in self.edges_to(symbol_id)}

    def dependencies(self, symbol_id: str) -> set[str]:
        return {e.dst for e in self.edges_from(symbol_id)}


ReferenceGraph = NameGraph  # v1 name


def _simple_name(sid: str) -> str:
    return sid.split("::", 1)[-1].rsplit(".", 1)[-1]


def _read(root: Path, rel: str) -> bytes | None:
    if spec_for(rel) is None:
        return None
    try:
        return (root / rel).read_bytes()
    except OSError:
        return None


def index_path(root: Path) -> Path:
    override = os.environ.get("LIBRARIAN_SCIP")
    if override:
        return Path(override)
    from .repo import db_path  # same shared directory as the lease DB

    return db_path(root).parent / "index.scip"


def load_graph(root: Path) -> "GraphStore":
    """The persistent graph for ``root``, brought up to date with the working tree."""
    from .graphdb import GraphStore

    store = GraphStore(root)
    store.sync()
    return store


# ---------------------------------------------------------------------------
# Building the index
# ---------------------------------------------------------------------------

INDEXERS = {
    # language: (detect: tracked-file predicate, executable, command)
    "python": (
        lambda f: f.endswith((".py", ".pyi")),
        "scip-python",
        "scip-python index . --project-name {project} --output {output} --quiet",
    ),
    "typescript": (
        lambda f: f.endswith((".ts", ".tsx", ".mts", ".cts", ".js", ".jsx")),
        "scip-typescript",
        "scip-typescript index --output {output}",
    ),
    "rust": (
        lambda f: f == "Cargo.toml",
        "rust-analyzer",
        "rust-analyzer scip . --output {output}",
    ),
}


def detect_indexers(root: Path) -> list[str]:
    """One command per language present in the repo whose indexer is installed."""
    import shutil

    from .repo import tracked_files

    files = tracked_files(root)
    commands = []
    for lang, (present, exe, command) in INDEXERS.items():
        if any(present(f) for f in files):
            if shutil.which(exe):
                if (
                    lang == "typescript"
                    and not (root / "tsconfig.json").exists()
                ):
                    command += " --infer-tsconfig"  # plain JavaScript projects
                commands.append(command)
            else:
                print(
                    f"librarian: {lang} files found but {exe} is not installed; "
                    f"{lang} will use the name heuristic",
                    file=sys.stderr,
                )
    return commands


def build_index(root: Path, commands: "list[str] | str | None" = None) -> Path:
    """Run SCIP indexers and merge their output into one index.

    ``commands`` may use {project} and {output}. Default: $LIBRARIAN_INDEXER
    (commands separated by ``;;``), else one indexer per detected language.
    Serialized protobuf messages merge by concatenation, so per-language
    indexes are simply joined.
    """
    from .repo import head_commit
    from .scip import write_meta

    if isinstance(commands, str):
        commands = [commands]
    if not commands:
        env = os.environ.get("LIBRARIAN_INDEXER")
        commands = (
            [c.strip() for c in env.split(";;") if c.strip()]
            if env
            else detect_indexers(root)
        )
    if not commands:
        raise RuntimeError(
            "no SCIP indexer found; install scip-python, scip-typescript or rust-analyzer"
        )

    output = index_path(root)
    output.parent.mkdir(parents=True, exist_ok=True)
    parts = []
    for i, command in enumerate(commands):
        part = output.with_name(f"{output.name}.part{i}")
        cmd = command.format(
            project=shlex.quote(root.name), output=shlex.quote(str(part))
        )
        subprocess.run(cmd, shell=True, cwd=root, check=True)
        parts.append(part)
    tmp = output.with_suffix(".tmp")
    tmp.write_bytes(b"".join(p.read_bytes() for p in parts))
    for p in parts:
        p.unlink()
    tmp.replace(output)  # atomic: readers never see a half-written index
    write_meta(output, root, head_commit(root))
    return output
