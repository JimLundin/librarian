"""Extract declarations from source with tree-sitter.

Every declaration becomes a Symbol with a stable id ``path::Qual.name`` and two
hashes: one of its *header* (name, parameters, return type, decorators, base
classes) and one of its *body*. Comparing the hashes of two versions tells a
signature change (the contract moved) apart from a body change (only the
internals moved).

Pseudo-symbols:
- ``path::``            the module scope; new top-level symbols are "added" here
- ``path::<toplevel>``  module-level code outside any declaration (imports, constants)
- ``path::*``           a whole file in a language we cannot parse yet
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass

from tree_sitter import Node

from .languages import LanguageSpec, parser_for, spec_for

MODULE = ""
TOPLEVEL = "<toplevel>"
WHOLE_FILE = "*"


@dataclass(frozen=True)
class Symbol:
    id: str
    path: str
    qualname: str
    kind: str  # function | class | toplevel | file
    parent: str  # id of the enclosing scope
    start_line: int  # 1-based
    end_line: int
    header_hash: str
    body_hash: str
    start_col: int = 0  # 0-based, with start_line/end_line: exact extent
    end_col: int = 0
    name_line: int = 0  # where its name is written (1-based; 0 = no name node)
    name_col: int = 0

    def contains(self, line: int, col: int) -> bool:
        """``line`` is 1-based, ``col`` 0-based (tree-sitter and SCIP columns)."""
        return (
            (self.start_line, self.start_col)
            <= (line, col)
            <= (self.end_line, self.end_col)
        )

    @property
    def name(self) -> str:
        return self.qualname.rsplit(".", 1)[-1]


def symbol_id(path: str, qualname: str) -> str:
    return f"{path}::{qualname}"


def module_id(path: str) -> str:
    return symbol_id(path, MODULE)


def _hash(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()[:16]


def _normalize(data: bytes) -> bytes:
    # Re-wrapping or re-spacing a signature is not a contract change.
    # (v2: hash tree-sitter leaf tokens instead, to also ignore comments.)
    return b"".join(data.split())


DECL_KINDS = ("function", "class", "contract")


@dataclass(frozen=True)
class _Decl:
    name: str  # symbol name, relative to the enclosing prefix
    child_prefix: (
        str  # prefix for nested symbols (differs for Rust impl blocks)
    )
    kind: str  # function | class | contract
    node: Node
    body: Node | None
    name_node: Node | None = None


def extract(path: str, source: bytes) -> dict[str, Symbol]:
    """Return every symbol in ``source`` keyed by id."""
    spec = spec_for(path)
    lines = source.count(b"\n") + 1
    if spec is None:
        sid = symbol_id(path, WHOLE_FILE)
        return {
            sid: Symbol(
                sid,
                path,
                WHOLE_FILE,
                "file",
                module_id(path),
                1,
                lines,
                "",
                _hash(source),
            )
        }

    tree = parser_for(spec).parse(source)
    out: dict[str, Symbol] = {}
    loose = _walk(
        tree.root_node.children, spec, path, "", module_id(path), source, out
    )
    sid = symbol_id(path, TOPLEVEL)
    out[sid] = Symbol(
        sid,
        path,
        TOPLEVEL,
        "toplevel",
        module_id(path),
        1,
        lines,
        "",
        _hash(b"\n".join(loose)),
    )
    return out


def innermost(symbols: "list[Symbol]", line: int, col: int) -> "Symbol | None":
    """The smallest symbol containing a position (1-based line, 0-based col)."""
    containing = [s for s in symbols if s.contains(line, col)]
    return min(
        containing,
        key=lambda s: (s.end_line - s.start_line, s.end_col - s.start_col),
        default=None,
    )


def import_lines(path: str, source: bytes) -> set[int]:
    """1-based lines covered by top-level import statements (``use``, ``import``)."""
    spec = spec_for(path)
    if spec is None or not spec.import_types:
        return set()
    out: set[int] = set()
    for child in parser_for(spec).parse(source).root_node.children:
        node = child
        if (
            child.type in spec.wrapper_fields
            and child.type not in spec.import_types
        ):
            continue
        if node.type in spec.import_types:
            out.update(range(node.start_point[0] + 1, node.end_point[0] + 2))
    return out


def _text(source: bytes, node: Node) -> bytes:
    return source[node.start_byte : node.end_byte]


def _declarations(
    child: Node, spec: LanguageSpec, source: bytes
) -> list[_Decl]:
    """The declarations a top-level child of a scope introduces (usually 0 or 1)."""
    defn = child
    if child.type in spec.wrapper_fields:
        fld = spec.wrapper_fields[child.type]
        inner = (
            child.child_by_field_name(fld)
            if fld
            else (
                child.named_children[0]
                if child.named_child_count == 1
                else None
            )
        )
        defn = inner or child

    kind = (
        "function"
        if defn.type in spec.function_types
        else "class"
        if defn.type in spec.class_types
        else "contract"
        if defn.type in spec.contract_types
        else None
    )
    if kind:
        named = spec.namer(defn, source) if spec.namer else None
        name_node = defn.child_by_field_name(spec.name_field)
        if named is None:
            if name_node is None:
                return []
            name = _text(source, name_node).decode()
            named = (name, name)
        return [
            _Decl(
                named[0],
                named[1],
                kind,
                defn,
                defn.child_by_field_name(spec.body_field),
                name_node,
            )
        ]

    # Functions bound to names: const f = () => {}, class fields holding arrows.
    if defn.type in spec.var_decl_types:
        declarators = [
            c for c in defn.named_children if c.type in spec.declarator_types
        ]
    elif defn.type in spec.declarator_types:
        declarators = [defn]
    else:
        return []
    out = []
    for d in declarators:
        value = d.child_by_field_name(spec.value_field)
        name_node = d.child_by_field_name(spec.name_field)
        if (
            value is not None
            and name_node is not None
            and value.type in spec.fn_value_types
        ):
            name = _text(source, name_node).decode()
            out.append(
                _Decl(
                    name,
                    name,
                    "function",
                    d,
                    value.child_by_field_name(spec.body_field),
                    name_node,
                )
            )
    return out


def _walk(
    children: list[Node],
    spec: LanguageSpec,
    path: str,
    prefix: str,
    parent: str,
    source: bytes,
    out: dict[str, Symbol],
) -> list[bytes]:
    """Record declarations among ``children``; return the text of everything else."""
    loose: list[bytes] = []
    lead: list[
        Node
    ] = []  # attributes / decorators waiting for their declaration
    for child in children:
        if child.type in spec.leading_types:
            lead.append(child)
            continue
        decls = _declarations(child, spec, source)
        if not decls:
            loose += [_text(source, n) for n in lead] + [_text(source, child)]
            lead = []
            continue
        first = lead[0] if lead else child
        lead = []
        for i, d in enumerate(decls):
            start = first if i == 0 else d.node
            qual = f"{prefix}.{d.name}" if prefix else d.name
            sid = symbol_id(path, qual)
            if d.kind == "contract" or d.body is None:
                header = source[start.start_byte : d.node.end_byte]
                body_bytes = b""
            else:
                header = source[start.start_byte : d.body.start_byte]
                if d.kind == "class":
                    # A class's own body is what is NOT a nested declaration: those
                    # are separate symbols, so a method edit is not a class edit.
                    nested = (
                        f"{prefix}.{d.child_prefix}"
                        if prefix
                        else d.child_prefix
                    )
                    body_bytes = b"\n".join(
                        _walk(
                            d.body.children,
                            spec,
                            path,
                            nested,
                            sid,
                            source,
                            out,
                        )
                    )
                else:
                    body_bytes = _text(source, d.body)
            end = child if i == 0 else d.node
            out[sid] = Symbol(
                id=sid,
                path=path,
                qualname=qual,
                kind=d.kind,
                parent=parent,
                start_line=start.start_point[0] + 1,
                end_line=end.end_point[0] + 1,
                header_hash=_hash(_normalize(header)),
                body_hash=_hash(body_bytes),
                start_col=start.start_point[1],
                end_col=end.end_point[1],
                name_line=d.name_node.start_point[0] + 1
                if d.name_node is not None
                else 0,
                name_col=d.name_node.start_point[1]
                if d.name_node is not None
                else 0,
            )
    loose += [_text(source, n) for n in lead]
    return loose
