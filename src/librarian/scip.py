"""SCIP-backed reference graph.

SCIP (https://github.com/sourcegraph/scip) indexes are produced by
compiler-accurate indexers: scip-python, scip-typescript, scip-java,
scip-go, rust-analyzer, ... Each occurrence of a symbol in a document is
marked as a definition or a reference, so references resolve exactly,
including through imports, aliases and methods on typed receivers.

We map SCIP's symbols onto Librarian's tree-sitter symbol ids in two passes:
1. every *definition* maps its SCIP symbol to the innermost Librarian symbol
   containing it (a function's own name maps to that function; a field or
   module variable maps to the scope that owns it);
2. every *reference* becomes an edge from the innermost Librarian symbol
   containing it (the caller) to the mapped definition (the callee).

The index describes the code at the moment it was built. We record a content
hash per file at index time; files that changed since are left out of the
SCIP graph and covered by the name heuristic instead (see graph.load_graph).

The decoder below reads only the few protobuf fields we need, so Librarian has
no protobuf dependency and no generated-code version pins.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

from .edges import IMPLEMENTS, IMPORT, MEMBER, Edge, kind_for_target
from .languages import spec_for
from .symbols import (
    DECL_KINDS,
    TOPLEVEL,
    Symbol,
    extract,
    import_lines,
    innermost,
    symbol_id,
)

DEFINITION = 0x1  # SymbolRole.Definition
IMPORT_ROLE = 0x2  # SymbolRole.Import

# rust-analyzer emits no is_implementation relationships, but its symbols encode
# them: `.../impl#[Item][Priced]price().` implements `.../Priced#price().`
_RUST_TRAIT_IMPL = re.compile(
    r"impl#\[[^\]]*\]\[([^\]]+)\]([^/#\[\]().]+)\(\)\.$"
)
_METHOD = re.compile(r"(?:^|[/ ])([^/# ]+)#([^/#().]+)\(\)\.$")

# ---------------------------------------------------------------------------
# Minimal protobuf wire-format decoder for scip.Index
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Occurrence:
    symbol: str
    roles: int
    start_line: int  # 0-based, as in SCIP
    start_char: int
    end_line: int
    end_char: int

    @property
    def is_definition(self) -> bool:
        return bool(self.roles & DEFINITION)


@dataclass
class Document:
    relative_path: str
    occurrences: list[Occurrence] = field(default_factory=list)
    # (implementing symbol, implemented symbol): trait impls, `implements`, overrides
    implementations: list[tuple[str, str]] = field(default_factory=list)


def _varint(buf: bytes, i: int) -> tuple[int, int]:
    shift = result = 0
    while True:
        b = buf[i]
        i += 1
        result |= (b & 0x7F) << shift
        if not b & 0x80:
            return result, i
        shift += 7


def _fields(buf: bytes):
    """Yield (field_number, wire_type, value) for one message."""
    i, n = 0, len(buf)
    while i < n:
        tag, i = _varint(buf, i)
        num, wt = tag >> 3, tag & 7
        if wt == 0:
            val, i = _varint(buf, i)
        elif wt == 2:
            size, i = _varint(buf, i)
            val, i = buf[i : i + size], i + size
        elif wt == 1:
            val, i = buf[i : i + 8], i + 8
        elif wt == 5:
            val, i = buf[i : i + 4], i + 4
        else:
            raise ValueError(f"unsupported wire type {wt}")
        yield num, wt, val


def _int32(v: int) -> int:
    v &= 0xFFFFFFFF
    return v - (1 << 32) if v & 0x80000000 else v


def _packed(buf: bytes) -> list[int]:
    out, i = [], 0
    while i < len(buf):
        v, i = _varint(buf, i)
        out.append(_int32(v))
    return out


def _range(values: list[int]) -> tuple[int, int, int, int]:
    if len(values) == 3:  # same-line form
        return values[0], values[1], values[0], values[2]
    if len(values) == 4:
        return values[0], values[1], values[2], values[3]
    return 0, 0, 0, 0


def _occurrence(buf: bytes) -> Occurrence:
    symbol, roles, legacy, typed = "", 0, [], None
    for num, wt, val in _fields(buf):
        if num == 1:  # deprecated repeated int32 range, packed or not
            legacy += _packed(val) if wt == 2 else [_int32(val)]
        elif num == 2:
            symbol = val.decode()
        elif num == 3:
            roles = _int32(val)
        elif num == 8:  # SingleLineRange {line, start_character, end_character}
            f = {n: _int32(v) for n, _, v in _fields(val)}
            typed = (f.get(1, 0), f.get(2, 0), f.get(1, 0), f.get(3, 0))
        elif (
            num == 9
        ):  # MultiLineRange {start_line, start_character, end_line, end_character}
            f = {n: _int32(v) for n, _, v in _fields(val)}
            typed = (f.get(1, 0), f.get(2, 0), f.get(3, 0), f.get(4, 0))
    sl, sc, el, ec = typed or _range(legacy)  # typed range wins, per the spec
    return Occurrence(symbol, roles, sl, sc, el, ec)


def decode_index(data: bytes) -> list[Document]:
    docs: list[Document] = []
    for num, _, val in _fields(data):
        if num != 2:  # Index.documents
            continue
        doc = Document("")
        for dnum, _, dval in _fields(val):
            if dnum == 1:
                doc.relative_path = dval.decode()
            elif dnum == 2:
                doc.occurrences.append(_occurrence(dval))
            elif dnum == 3:  # SymbolInformation {symbol = 1, relationships = 4}
                sym, rels = "", []
                for snum, _, sval in _fields(dval):
                    if snum == 1:
                        sym = sval.decode()
                    elif (
                        snum == 4
                    ):  # Relationship {symbol = 1, is_implementation = 3}
                        rel = {rnum: rval for rnum, _, rval in _fields(sval)}
                        if rel.get(3) and 1 in rel:
                            rels.append(rel[1].decode())
                doc.implementations += [(sym, target) for target in rels]
        docs.append(doc)
    return docs


# ---------------------------------------------------------------------------
# Index metadata (which file contents the index describes)
# ---------------------------------------------------------------------------


def content_hash(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def meta_path(index_path: Path) -> Path:
    return index_path.with_name(index_path.name + ".json")


_SNAPSHOT_FIELDS = (
    "id",
    "kind",
    "start_line",
    "start_col",
    "end_line",
    "end_col",
    "name_line",
    "name_col",
    "header_hash",
    "body_hash",
)


def snapshot(path: str, source: bytes) -> dict:
    """What we need to read an index later, after the file has moved on: every
    symbol's extent, name position and hashes as of indexing, and import lines."""
    return {
        "hash": content_hash(source),
        "symbols": [
            [getattr(s, f) for f in _SNAPSHOT_FIELDS]
            for s in extract(path, source).values()
        ],
        "imports": sorted(import_lines(path, source)),
    }


def snapshot_symbols(path: str, snap: dict) -> list[Symbol]:
    out = []
    for row in snap.get("symbols", []):
        d = dict(zip(_SNAPSHOT_FIELDS, row))
        qual = d["id"].split("::", 1)[1]
        out.append(
            Symbol(
                id=d["id"],
                path=path,
                qualname=qual,
                kind=d["kind"],
                parent="",
                start_line=d["start_line"],
                end_line=d["end_line"],
                header_hash=d["header_hash"],
                body_hash=d["body_hash"],
                start_col=d["start_col"],
                end_col=d["end_col"],
                name_line=d["name_line"],
                name_col=d["name_col"],
            )
        )
    return out


def write_meta(index_path: Path, root: Path, commit: str | None) -> dict:
    docs = decode_index(index_path.read_bytes())
    files = {}
    for d in docs:
        p = root / d.relative_path
        if p.is_file() and spec_for(d.relative_path) is not None:
            files[d.relative_path] = snapshot(d.relative_path, p.read_bytes())
    meta = {"version": 2, "commit": commit, "files": files}
    meta_path(index_path).write_text(json.dumps(meta, separators=(",", ":")))
    return meta


def read_meta(index_path: Path) -> dict:
    p = meta_path(index_path)
    meta = (
        json.loads(p.read_text())
        if p.exists()
        else {"commit": None, "files": {}}
    )
    # v1 stored only {path: hash}
    meta["files"] = {
        k: (v if isinstance(v, dict) else {"hash": v})
        for k, v in meta.get("files", {}).items()
    }
    return meta


def indexed_hashes(meta: dict) -> dict[str, tuple[str, str]]:
    """symbol id -> (header_hash, body_hash) as of indexing."""
    out = {}
    for path, snap in meta["files"].items():
        for sym in snapshot_symbols(path, snap):
            out[sym.id] = (sym.header_hash, sym.body_hash)
    return out


# ---------------------------------------------------------------------------
# The graph
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class _Target:
    id: str  # the Librarian symbol it maps to
    kind: str  # that symbol's kind
    own: bool  # the SCIP symbol IS that symbol (not a field/variable it owns)


@dataclass
class ScipGraph:
    edges: list[Edge] = field(default_factory=list)
    files: set[str] = field(
        default_factory=set
    )  # files this graph is authoritative for

    @classmethod
    def build(
        cls, root: Path, index_path: Path, only_exact: bool = True
    ) -> "ScipGraph":
        """Typed edges from the index.

        Positions are read through the snapshot taken at indexing, so files that
        changed since still map correctly. With ``only_exact``, edges are kept
        only from symbols whose text is unchanged since indexing (the rest of the
        file may have moved on); the GraphStore instead keeps all edges and
        filters at query time.
        """
        docs = decode_index(index_path.read_bytes())
        meta = read_meta(index_path)["files"]
        graph = cls()

        containers: dict[str, list[Symbol]] = {}
        imports: dict[str, set[int]] = {}
        current: dict[str, dict[str, Symbol]] = {}
        for d in docs:
            path, snap = d.relative_path, meta.get(d.relative_path)
            p = root / path
            if spec_for(path) is None or snap is None:
                continue
            data = p.read_bytes() if p.is_file() else None
            if "symbols" in snap:
                symbols = snapshot_symbols(path, snap)
                imports[path] = set(snap.get("imports", []))
            elif (
                data is not None and content_hash(data) == snap["hash"]
            ):  # v1 meta: fresh files only
                symbols = list(extract(path, data).values())
                imports[path] = import_lines(path, data)
            else:
                continue
            containers[path] = [s for s in symbols if s.kind in DECL_KINDS]
            if data is not None and content_hash(data) == snap["hash"]:
                graph.files.add(path)
            elif only_exact:
                current[path] = extract(path, data) if data is not None else {}
        indexed = {
            s.id: (s.header_hash, s.body_hash)
            for syms in containers.values()
            for s in syms
        }

        def exact(sid: str) -> bool:
            path = sid.split("::", 1)[0]
            if path not in current:
                return True
            now = current[path].get(sid)
            return now is not None and indexed.get(
                sid, (now.header_hash, now.body_hash)
            ) == (now.header_hash, now.body_hash)

        # Pass 1: SCIP symbol -> Librarian symbol, from definitions.
        defined: dict[str, _Target] = {}
        for d in docs:
            if d.relative_path not in containers:
                continue
            for occ in d.occurrences:
                if (
                    occ.is_definition
                    and occ.symbol
                    and not occ.symbol.startswith("local ")
                ):
                    empty = (occ.start_line, occ.start_char) == (
                        occ.end_line,
                        occ.end_char,
                    )
                    # Empty-range definitions are the module itself (scip-typescript puts
                    # them at 0:0, which may fall inside the file's first declaration).
                    owner = (
                        None
                        if empty
                        else innermost(
                            containers[d.relative_path],
                            occ.start_line + 1,
                            occ.start_char,
                        )
                    )
                    if owner is None:
                        defined[occ.symbol] = _Target(
                            symbol_id(d.relative_path, TOPLEVEL),
                            "toplevel",
                            empty,
                        )
                    else:
                        own = (owner.name_line, owner.name_col) == (
                            occ.start_line + 1,
                            occ.start_char,
                        )
                        defined[occ.symbol] = _Target(owner.id, owner.kind, own)

        seen: set[tuple[str, str, str, str]] = set()

        def edge(user: str, used: str, kind: str, path: str) -> None:
            key = (user, used, kind, path)
            if only_exact and not exact(user):
                return
            if (
                user != used
                and not used.startswith(user + ".")
                and key not in seen
            ):
                seen.add(key)
                graph.edges.append(Edge(user, used, kind, path, "scip"))

        def path_of(sid: str) -> str:
            return sid.split("::", 1)[0]

        # Implementations depend on the contract they implement: changing a trait
        # method's signature must reach every impl of it, not just its callers.
        for d in docs:
            for impl, target in d.implementations:
                if impl in defined and target in defined:
                    edge(
                        defined[impl].id,
                        defined[target].id,
                        IMPLEMENTS,
                        path_of(defined[impl].id),
                    )
        methods: dict[tuple[str, str], list[str]] = defaultdict(
            list
        )  # (Trait, method) -> symbols
        for sym in defined:
            if m := _METHOD.search(sym):
                methods[(m[1], m[2])].append(sym)
        for sym in defined:
            if m := _RUST_TRAIT_IMPL.search(sym):
                for target in methods.get(
                    (m[1], m[2]), []
                ):  # same-named traits: link all (safe side)
                    edge(
                        defined[sym].id,
                        defined[target].id,
                        IMPLEMENTS,
                        path_of(defined[sym].id),
                    )

        # Pass 2: references -> typed edges user -> used.
        for d in docs:
            if d.relative_path not in containers:
                continue
            for occ in d.occurrences:
                if occ.is_definition or occ.symbol not in defined:
                    continue  # external symbols (stdlib, packages) and locals are skipped
                target = defined[occ.symbol]
                owner = innermost(
                    containers[d.relative_path],
                    occ.start_line + 1,
                    occ.start_char,
                )
                user = (
                    owner.id if owner else symbol_id(d.relative_path, TOPLEVEL)
                )
                if occ.roles & IMPORT_ROLE or (
                    occ.start_line + 1
                ) in imports.get(d.relative_path, ()):
                    kind = IMPORT
                elif not target.own:
                    kind = MEMBER
                else:
                    kind = kind_for_target(target.kind)
                edge(user, target.id, kind, d.relative_path)
        return graph

    def edges_to(self, symbol_id: str) -> list[Edge]:
        return [e for e in self.edges if e.dst == symbol_id]

    def edges_from(self, symbol_id: str) -> list[Edge]:
        return [e for e in self.edges if e.src == symbol_id]

    def dependents(self, symbol_id: str) -> set[str]:
        return {e.src for e in self.edges_to(symbol_id)}

    def dependencies(self, symbol_id: str) -> set[str]:
        return {e.dst for e in self.edges_from(symbol_id)}
