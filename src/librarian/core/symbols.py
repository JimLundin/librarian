import hashlib
from dataclasses import dataclass
from enum import StrEnum, auto
from itertools import chain
from typing import Final, final
lazy from collections.abc import Sequence

from ordered.types import FrozenList, FrozenOrderedDict, FrozenOrderedSet
from tree_sitter import Node

from librarian.core.languages import LanguageSpec, Naming, parse, spec_for, text

MODULE: Final = ""
TOPLEVEL: Final = "<toplevel>"
WHOLE_FILE: Final = "*"
RUST_TYPE_WRAPPERS: Final = FrozenOrderedSet((
    "generic_type",
    "scoped_type_identifier",
    "reference_type",
))


class SymbolKind(StrEnum):
    FUNCTION = auto()
    CLASS = auto()
    CONTRACT = auto()
    TOPLEVEL = auto()
    FILE = auto()


DECLARATIONS: Final = FrozenOrderedSet((
    SymbolKind.FUNCTION,
    SymbolKind.CLASS,
    SymbolKind.CONTRACT,
))


@final
@dataclass(frozen=True, slots=True, order=True)
class Position:
    line: int
    column: int


@final
@dataclass(frozen=True, slots=True)
class Symbol:
    id: str
    path: str
    qualname: str
    kind: SymbolKind
    parent: str
    start: Position
    end: Position
    name_at: Position | None
    header_hash: str
    body_hash: str

    def contains(self, position: Position) -> bool:
        return self.start <= position <= self.end

    @property
    def name(self) -> str:
        _, _, name = self.qualname.rpartition(".")
        return name

    @property
    def size(self) -> Position:
        return Position(
            self.end.line - self.start.line, self.end.column - self.start.column
        )


@final
@dataclass(frozen=True, slots=True)
class Scope:
    path: str
    prefix: str
    parent: str

    def qualify(self, name: str) -> str:
        return f"{self.prefix}.{name}" if self.prefix else name


@final
@dataclass(frozen=True, slots=True)
class Declaration:
    name: str
    child_prefix: str
    kind: SymbolKind
    node: Node
    body: Node | None
    name_node: Node | None


@final
@dataclass(frozen=True, slots=True)
class Run:
    lead: FrozenList[Node]
    node: Node


@final
@dataclass(frozen=True, slots=True)
class Found:
    symbols: FrozenList[Symbol]
    loose: FrozenList[bytes]


def symbol_id(path: str, qualname: str) -> str:
    return f"{path}::{qualname}"


def module_id(path: str) -> str:
    return symbol_id(path, MODULE)


def path_of(sid: str) -> str:
    path, _, _ = sid.partition("::")
    return path


def simple_name(sid: str) -> str:
    _, _, qualname = sid.partition("::")
    _, _, name = qualname.rpartition(".")
    return name


def start_of(node: Node) -> Position:
    return Position(node.start_point.row + 1, node.start_point.column)


def end_of(node: Node) -> Position:
    return Position(node.end_point.row + 1, node.end_point.column)


def _hash(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()[:16]


def _normalize(data: bytes) -> bytes:
    return b"".join(data.split())


def _bytes(source: bytes, node: Node) -> bytes:
    return source[node.start_byte : node.end_byte]


def keyed(symbols: Sequence[Symbol]) -> FrozenOrderedDict[str, Symbol]:
    return FrozenOrderedDict((symbol.id, symbol) for symbol in symbols)


def extract(path: str, source: bytes) -> FrozenOrderedDict[str, Symbol]:
    spec = spec_for(path)
    end = Position(source.count(b"\n") + 1, 0)
    if spec is None:
        return keyed((_whole_file(path, source, end),))
    found = _scope(
        Scope(path, "", module_id(path)),
        parse(spec, source).root_node.children,
        spec,
        source,
    )
    toplevel = Symbol(
        id=symbol_id(path, TOPLEVEL),
        path=path,
        qualname=TOPLEVEL,
        kind=SymbolKind.TOPLEVEL,
        parent=module_id(path),
        start=Position(1, 0),
        end=end,
        name_at=None,
        header_hash="",
        body_hash=_hash(b"\n".join(found.loose)),
    )
    return keyed((*found.symbols, toplevel))


def _whole_file(path: str, source: bytes, end: Position) -> Symbol:
    return Symbol(
        id=symbol_id(path, WHOLE_FILE),
        path=path,
        qualname=WHOLE_FILE,
        kind=SymbolKind.FILE,
        parent=module_id(path),
        start=Position(1, 0),
        end=end,
        name_at=None,
        header_hash="",
        body_hash=_hash(source),
    )


def innermost(symbols: Sequence[Symbol], position: Position) -> Symbol | None:
    return min(
        (symbol for symbol in symbols if symbol.contains(position)),
        key=lambda symbol: symbol.size,
        default=None,
    )


def declarations(symbols: Sequence[Symbol]) -> FrozenList[Symbol]:
    return FrozenList(
        symbol for symbol in symbols if symbol.kind in DECLARATIONS
    )


def import_lines(path: str, source: bytes) -> FrozenOrderedSet[int]:
    spec = spec_for(path)
    if spec is None:
        return FrozenOrderedSet()
    return FrozenOrderedSet(
        line
        for child in parse(spec, source).root_node.children
        if child.type in spec.import_types
        for line in range(child.start_point.row + 1, child.end_point.row + 2)
    )


def _runs(
    children: Sequence[Node], spec: LanguageSpec
) -> tuple[FrozenList[Run], FrozenList[Node]]:
    runs: list[Run] = []
    lead: list[Node] = []
    for child in children:
        if child.type in spec.leading_types:
            lead.append(child)
        else:
            runs.append(Run(FrozenList(lead), child))
            lead = []
    return FrozenList(runs), FrozenList(lead)


def _scope(
    scope: Scope, children: Sequence[Node], spec: LanguageSpec, source: bytes
) -> Found:
    runs, trailing = _runs(children, spec)
    found = FrozenList(_run(scope, run, spec, source) for run in runs)
    return Found(
        FrozenList(chain.from_iterable(part.symbols for part in found)),
        FrozenList((
            *chain.from_iterable(part.loose for part in found),
            *(_bytes(source, node) for node in trailing),
        )),
    )


def _run(scope: Scope, run: Run, spec: LanguageSpec, source: bytes) -> Found:
    found = _declarations(run.node, spec, source)
    if not found:
        return Found(
            FrozenList(),
            FrozenList(_bytes(source, node) for node in (*run.lead, run.node)),
        )
    first = next(iter(run.lead), run.node)
    return Found(
        FrozenList(
            chain.from_iterable(
                _declared(
                    scope,
                    declaration,
                    (first, run.node) if index == 0 else None,
                    spec,
                    source,
                )
                for index, declaration in enumerate(found)
            )
        ),
        FrozenList(),
    )


def _declared(
    scope: Scope,
    declaration: Declaration,
    span: tuple[Node, Node] | None,
    spec: LanguageSpec,
    source: bytes,
) -> FrozenList[Symbol]:
    start, end = span or (declaration.node, declaration.node)
    qualname = scope.qualify(declaration.name)
    sid = symbol_id(scope.path, qualname)
    body = _body(
        Scope(scope.path, scope.qualify(declaration.child_prefix), sid),
        declaration,
        spec,
        source,
    )
    header = source[start.start_byte : _header_end(declaration)]
    name_node = declaration.name_node
    symbol = Symbol(
        id=sid,
        path=scope.path,
        qualname=qualname,
        kind=declaration.kind,
        parent=scope.parent,
        start=start_of(start),
        end=end_of(end),
        name_at=start_of(name_node) if name_node is not None else None,
        header_hash=_hash(_normalize(header)),
        body_hash=_hash(b"\n".join(body.loose)),
    )
    return FrozenList((*body.symbols, symbol))


def _header_end(declaration: Declaration) -> int:
    body = declaration.body
    if body is None or declaration.kind is SymbolKind.CONTRACT:
        return declaration.node.end_byte
    return body.start_byte


def _body(
    nested: Scope, declaration: Declaration, spec: LanguageSpec, source: bytes
) -> Found:
    body = declaration.body
    if body is None or declaration.kind is SymbolKind.CONTRACT:
        return Found(FrozenList(), FrozenList())
    if declaration.kind is SymbolKind.CLASS:
        return _scope(nested, body.children, spec, source)
    return Found(FrozenList(), FrozenList((_bytes(source, body),)))


def _only_named_child(node: Node) -> Node | None:
    match node.named_children:
        case [only]:
            return only
        case _:
            return None


def _definition(child: Node, spec: LanguageSpec) -> Node:
    match spec.wrapper_fields.get(child.type):
        case None:
            return child
        case "":
            return _only_named_child(child) or child
        case field:
            return child.child_by_field_name(field) or child


def _kind(node: Node, spec: LanguageSpec) -> SymbolKind | None:
    kinds = (
        (SymbolKind.FUNCTION, spec.function_types),
        (SymbolKind.CLASS, spec.class_types),
        (SymbolKind.CONTRACT, spec.contract_types),
    )
    return next((kind for kind, types in kinds if node.type in types), None)


def _declarations(
    child: Node, spec: LanguageSpec, source: bytes
) -> FrozenList[Declaration]:
    definition = _definition(child, spec)
    kind = _kind(definition, spec)
    if kind is None:
        return _bound_functions(definition, spec, source)
    named = _named(definition, kind, spec)
    return FrozenList((named,) if named is not None else ())


def _named(
    definition: Node, kind: SymbolKind, spec: LanguageSpec
) -> Declaration | None:
    name_node = definition.child_by_field_name(spec.name_field)
    names = _custom_names(definition, spec) or (
        (text(name_node), text(name_node)) if name_node is not None else None
    )
    if names is None:
        return None
    name, child_prefix = names
    return Declaration(
        name,
        child_prefix,
        kind,
        definition,
        definition.child_by_field_name(spec.body_field),
        name_node,
    )


def _custom_names(node: Node, spec: LanguageSpec) -> tuple[str, str] | None:
    if spec.naming is not Naming.RUST_IMPL or node.type != "impl_item":
        return None
    implemented = _rust_type_name(node.child_by_field_name("type"))
    trait = node.child_by_field_name("trait")
    if trait is None:
        return f"impl {implemented}", implemented
    name = _rust_type_name(trait)
    return f"impl {name} for {implemented}", f"{implemented} as {name}"


def _rust_type_name(node: Node | None) -> str:
    if node is None:
        return "?"
    if node.type not in RUST_TYPE_WRAPPERS:
        return text(node)
    inner = "name" if node.type == "scoped_type_identifier" else "type"
    return _rust_type_name(node.child_by_field_name(inner))


def _declarators(node: Node, spec: LanguageSpec) -> FrozenList[Node]:
    if node.type in spec.var_decl_types:
        return FrozenList(
            child
            for child in node.named_children
            if child.type in spec.declarator_types
        )
    if node.type in spec.declarator_types:
        return FrozenList((node,))
    return FrozenList()


def _bound_functions(
    node: Node, spec: LanguageSpec, source: bytes
) -> FrozenList[Declaration]:
    return FrozenList(
        found
        for declarator in _declarators(node, spec)
        if (found := _bound_function(declarator, spec, source)) is not None
    )


def _bound_function(
    declarator: Node, spec: LanguageSpec, source: bytes
) -> Declaration | None:
    match (
        declarator.child_by_field_name(spec.value_field),
        declarator.child_by_field_name(spec.name_field),
    ):
        case Node() as value, Node() as name_node if (
            value.type in spec.fn_value_types
        ):
            name = _bytes(source, name_node).decode()
            return Declaration(
                name,
                name,
                SymbolKind.FUNCTION,
                declarator,
                value.child_by_field_name(spec.body_field),
                name_node,
            )
        case _:
            return None
