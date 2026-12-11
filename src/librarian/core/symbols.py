from dataclasses import dataclass
from enum import StrEnum, auto
from hashlib import sha256
from itertools import chain
from typing import Annotated, Final, NewType, assert_never, final, override
lazy from collections.abc import Callable, Sequence

from standards_runtime.collections import FrozenList, FrozenOrderedDict, FrozenOrderedSet
from pydantic import PlainSerializer, PlainValidator
from tree_sitter import Node

from librarian.core.digests import Digest
from librarian.core.languages import LanguageSpec, Naming, parse, spec_for, text
from librarian.core.tree import InvalidPath, RepoPath, WirePath, parse_path

Name = NewType("Name", str)

ID_SEPARATOR: Final = "::"
QUALIFIER: Final = "."
NO_NAME: Final = Name("")
NO_DIGEST: Final = Digest("")
BOUND_NAME: Final = "left"
BOUND_VALUE: Final = "right"
ANNOTATION: Final = "type"
NAME_WRAPPERS: Final = FrozenOrderedSet(("type", "generic_type"))
NAME_PATTERNS: Final = FrozenOrderedSet((
    "pattern_list",
    "tuple_pattern",
    "list_pattern",
    "list_splat_pattern",
))
RUST_TYPE_WRAPPERS: Final = FrozenOrderedSet((
    "generic_type",
    "scoped_type_identifier",
    "reference_type",
))


class SymbolKind(StrEnum):
    FUNCTION = auto()
    CLASS = auto()
    CONTRACT = auto()
    CONSTANT = auto()
    ALIAS = auto()
    TOPLEVEL = auto()
    FILE = auto()


class IdFault(StrEnum):
    SEPARATOR = auto()
    NAME = auto()


@final
@dataclass(frozen=True, slots=True, order=True)
class QualName:
    parts: FrozenList[Name]

    @override
    def __str__(self) -> str:
        return QUALIFIER.join(self.parts)

    @property
    def name(self) -> Name:
        return next(reversed(self.parts), NO_NAME)

    def child(self, name: Name) -> QualName:
        return QualName(FrozenList((*self.parts, name)))

    def encloses(self, inner: QualName) -> bool:
        return (
            bool(self.parts)
            and inner.parts != self.parts
            and inner.parts[: len(self.parts)] == self.parts
        )


MODULE: Final = QualName(FrozenList())
TOPLEVEL: Final = QualName(FrozenList((Name("<toplevel>"),)))
WHOLE_FILE: Final = QualName(FrozenList((Name("*"),)))


@final
@dataclass(frozen=True, slots=True, order=True)
class SymbolId:
    path: RepoPath
    qualname: QualName

    @override
    def __str__(self) -> str:
        return f"{self.path}{ID_SEPARATOR}{self.qualname}"

    @property
    def name(self) -> Name:
        return self.qualname.name

    def encloses(self, inner: SymbolId) -> bool:
        return self.path == inner.path and self.qualname.encloses(
            inner.qualname
        )


@final
@dataclass(frozen=True, slots=True)
class InvalidSymbolId:
    text: str
    fault: IdFault | InvalidPath

    @override
    def __str__(self) -> str:
        return f"{self.text!r} is not a symbol id ({self.fault})"


@final
class InvalidSymbolIdError(ValueError):
    def __init__(self, invalid: InvalidSymbolId) -> None:
        super().__init__(str(invalid))


@final
@dataclass(frozen=True, slots=True, order=True)
class Position:
    line: int
    column: int


@final
@dataclass(frozen=True, slots=True)
class Span:
    start: Position
    end: Position


@final
@dataclass(frozen=True, slots=True)
class Function:
    id: WireId
    parent: WireId | None
    span: Span
    name_at: Position
    signature: Digest
    body: Digest


@final
@dataclass(frozen=True, slots=True)
class Class:
    id: WireId
    parent: WireId | None
    span: Span
    name_at: Position
    signature: Digest
    body: Digest


@final
@dataclass(frozen=True, slots=True)
class Contract:
    id: WireId
    parent: WireId | None
    span: Span
    name_at: Position
    signature: Digest


@final
@dataclass(frozen=True, slots=True)
class Constant:
    id: WireId
    span: Span
    name_at: Position
    signature: Digest
    body: Digest


@final
@dataclass(frozen=True, slots=True)
class Alias:
    id: WireId
    span: Span
    name_at: Position
    signature: Digest


@final
@dataclass(frozen=True, slots=True)
class TopLevel:
    path: WirePath
    span: Span
    body: Digest

    @property
    def id(self) -> SymbolId:
        return SymbolId(self.path, TOPLEVEL)


@final
@dataclass(frozen=True, slots=True)
class File:
    path: WirePath
    content: Digest

    @property
    def id(self) -> SymbolId:
        return SymbolId(self.path, WHOLE_FILE)


type Declaration = Function | Class | Contract | Constant | Alias
type Symbol = Declaration | TopLevel | File


@final
@dataclass(frozen=True, slots=True)
class Scope:
    path: RepoPath
    prefix: QualName
    parent: SymbolId | None

    def qualify(self, name: Name) -> QualName:
        return self.prefix.child(name)


@final
@dataclass(frozen=True, slots=True)
class Header:
    id: SymbolId
    parent: SymbolId | None
    span: Span
    name_at: Position
    start: Node


type Build = Callable[
    [Scope, DeclarationSyntax, Header, LanguageSpec, bytes], FrozenList[Symbol]
]


@final
@dataclass(frozen=True, slots=True)
class DeclarationSyntax:
    name: Name
    child_prefix: Name
    build: Build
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


def module_id(path: RepoPath) -> SymbolId:
    return SymbolId(path, MODULE)


def parse_qualname(text: str) -> QualName | IdFault:
    if not text:
        return MODULE
    parts = text.split(QUALIFIER)
    if not all(parts):
        return IdFault.NAME
    return QualName(FrozenList(Name(part) for part in parts))


def _qualified(
    text: str, path: RepoPath, qualname: QualName | IdFault
) -> SymbolId | InvalidSymbolId:
    match qualname:
        case QualName():
            return SymbolId(path, qualname)
        case _:
            return InvalidSymbolId(text, qualname)


def parse_symbol_id(text: str) -> SymbolId | InvalidSymbolId:
    path, separator, qualname = text.partition(ID_SEPARATOR)
    if not separator:
        return InvalidSymbolId(text, IdFault.SEPARATOR)
    match parse_path(path):
        case InvalidPath() as invalid:
            return InvalidSymbolId(text, invalid)
        case found:
            return _qualified(text, found, parse_qualname(qualname))


def read_symbol_id(text: str) -> SymbolId:
    match parse_symbol_id(text):
        case SymbolId() as found:
            return found
        case invalid:
            raise InvalidSymbolIdError(invalid)


type WireId = Annotated[
    SymbolId, PlainValidator(read_symbol_id), PlainSerializer(str)
]


def _declared_kind(declaration: Declaration) -> SymbolKind:
    match declaration:
        case Function():
            return SymbolKind.FUNCTION
        case Class():
            return SymbolKind.CLASS
        case Contract():
            return SymbolKind.CONTRACT
        case Constant():
            return SymbolKind.CONSTANT
        case Alias():
            return SymbolKind.ALIAS
        case _:
            assert_never(declaration)


def kind_of(symbol: Symbol) -> SymbolKind:
    match symbol:
        case TopLevel():
            return SymbolKind.TOPLEVEL
        case File():
            return SymbolKind.FILE
        case _:
            return _declared_kind(symbol)


def signature_of(symbol: Symbol) -> Digest:
    match symbol:
        case (
            Function(signature=signature)
            | Class(signature=signature)
            | Contract(signature=signature)
            | Constant(signature=signature)
            | Alias(signature=signature)
        ):
            return signature
        case TopLevel() | File():
            return NO_DIGEST
        case _:
            assert_never(symbol)


def body_of(symbol: Symbol) -> Digest:
    match symbol:
        case (
            Function(body=body)
            | Class(body=body)
            | Constant(body=body)
            | TopLevel(body=body)
        ):
            return body
        case File(content=content):
            return content
        case Contract() | Alias():
            return NO_DIGEST
        case _:
            assert_never(symbol)


def scope_of(symbol: Symbol) -> SymbolId:
    match symbol:
        case (
            Function(parent=SymbolId() as parent)
            | Class(parent=SymbolId() as parent)
            | Contract(parent=SymbolId() as parent)
        ):
            return parent
        case _:
            return module_id(symbol.id.path)


def start_of(node: Node) -> Position:
    return Position(node.start_point.row + 1, node.start_point.column)


def end_of(node: Node) -> Position:
    return Position(node.end_point.row + 1, node.end_point.column)


def _hash(data: bytes) -> Digest:
    return Digest(sha256(data).hexdigest()[:16])


def _normalize(data: bytes) -> bytes:
    return b"".join(data.split())


def _bytes(source: bytes, node: Node) -> bytes:
    return source[node.start_byte : node.end_byte]


def keyed(symbols: Sequence[Symbol]) -> FrozenOrderedDict[SymbolId, Symbol]:
    return FrozenOrderedDict((symbol.id, symbol) for symbol in symbols)


def extract(
    path: RepoPath, source: bytes
) -> FrozenOrderedDict[SymbolId, Symbol]:
    spec = spec_for(str(path))
    if spec is None:
        return keyed((File(path, _hash(source)),))
    found = _scope(
        Scope(path, MODULE, None),
        parse(spec, source).root_node.children,
        spec,
        source,
    )
    end = Position(source.count(b"\n") + 1, 0)
    toplevel = TopLevel(
        path, Span(Position(1, 0), end), _hash(b"\n".join(found.loose))
    )
    return keyed((*found.symbols, toplevel))


def _contains(declaration: Declaration, position: Position) -> bool:
    return declaration.span.start <= position <= declaration.span.end


def _size(declaration: Declaration) -> Position:
    start, end = declaration.span.start, declaration.span.end
    return Position(end.line - start.line, end.column - start.column)


def innermost(
    symbols: Sequence[Declaration], position: Position
) -> Declaration | None:
    return min(
        (symbol for symbol in symbols if _contains(symbol, position)),
        key=_size,
        default=None,
    )


def _declaration(symbol: Symbol) -> Declaration | None:
    match symbol:
        case Function() | Class() | Contract() | Constant() | Alias():
            return symbol
        case TopLevel() | File():
            return None
        case _:
            assert_never(symbol)


def declarations(symbols: Sequence[Symbol]) -> FrozenList[Declaration]:
    return FrozenList(
        declaration
        for symbol in symbols
        if (declaration := _declaration(symbol)) is not None
    )


def import_lines(path: RepoPath, source: bytes) -> FrozenOrderedSet[int]:
    spec = spec_for(str(path))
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
    found = _declarations(scope, run.node, spec, source)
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
                    syntax,
                    (first, run.node) if index == 0 else None,
                    spec,
                    source,
                )
                for index, syntax in enumerate(found)
            )
        ),
        FrozenList(),
    )


def _declared(
    scope: Scope,
    syntax: DeclarationSyntax,
    span: tuple[Node, Node] | None,
    spec: LanguageSpec,
    source: bytes,
) -> FrozenList[Symbol]:
    start, end = span or (syntax.node, syntax.node)
    header = Header(
        SymbolId(scope.path, scope.qualify(syntax.name)),
        scope.parent,
        Span(start_of(start), end_of(end)),
        start_of(syntax.name_node or syntax.node),
        start,
    )
    return syntax.build(scope, syntax, header, spec, source)


def _signature(header: Header, end: int, source: bytes) -> Digest:
    return _hash(_normalize(source[header.start.start_byte : end]))


def _header_end(syntax: DeclarationSyntax) -> int:
    body = syntax.body
    return body.start_byte if body is not None else syntax.node.end_byte


def _function(
    _scope: Scope,
    syntax: DeclarationSyntax,
    header: Header,
    _spec: LanguageSpec,
    source: bytes,
) -> FrozenList[Symbol]:
    body = syntax.body
    return FrozenList((
        Function(
            header.id,
            header.parent,
            header.span,
            header.name_at,
            _signature(header, _header_end(syntax), source),
            _hash(_bytes(source, body) if body is not None else b""),
        ),
    ))


def _members(
    scope: Scope,
    syntax: DeclarationSyntax,
    header: Header,
    spec: LanguageSpec,
    source: bytes,
) -> Found:
    body = syntax.body
    if body is None:
        return Found(FrozenList(), FrozenList())
    nested = Scope(scope.path, scope.qualify(syntax.child_prefix), header.id)
    return _scope(nested, body.children, spec, source)


def _class(
    scope: Scope,
    syntax: DeclarationSyntax,
    header: Header,
    spec: LanguageSpec,
    source: bytes,
) -> FrozenList[Symbol]:
    members = _members(scope, syntax, header, spec, source)
    return FrozenList((
        *members.symbols,
        Class(
            header.id,
            header.parent,
            header.span,
            header.name_at,
            _signature(header, _header_end(syntax), source),
            _hash(b"\n".join(members.loose)),
        ),
    ))


def _contract(
    _scope: Scope,
    syntax: DeclarationSyntax,
    header: Header,
    _spec: LanguageSpec,
    source: bytes,
) -> FrozenList[Symbol]:
    return FrozenList((
        Contract(
            header.id,
            header.parent,
            header.span,
            header.name_at,
            _signature(header, syntax.node.end_byte, source),
        ),
    ))


def _constant(
    _scope: Scope,
    syntax: DeclarationSyntax,
    header: Header,
    _spec: LanguageSpec,
    source: bytes,
) -> FrozenList[Symbol]:
    declared = (syntax.name_node, syntax.node.child_by_field_name(ANNOTATION))
    value = syntax.node.child_by_field_name(BOUND_VALUE)
    return FrozenList((
        Constant(
            header.id,
            header.span,
            header.name_at,
            _hash(
                _normalize(
                    b":".join(
                        _bytes(source, node)
                        for node in declared
                        if node is not None
                    )
                )
            ),
            _hash(_bytes(source, value) if value is not None else b""),
        ),
    ))


def _alias(
    _scope: Scope,
    syntax: DeclarationSyntax,
    header: Header,
    _spec: LanguageSpec,
    source: bytes,
) -> FrozenList[Symbol]:
    return FrozenList((
        Alias(
            header.id,
            header.span,
            header.name_at,
            _signature(header, syntax.node.end_byte, source),
        ),
    ))


def _bound_names(node: Node | None, spec: LanguageSpec) -> FrozenList[Node]:
    match node:
        case Node(type=kind) if kind in spec.identifier_types:
            return FrozenList((node,))
        case Node(type=kind, named_children=[first, *_]) if (
            kind in NAME_WRAPPERS
        ):
            return _bound_names(first, spec)
        case Node(type=kind) if kind in NAME_PATTERNS:
            return FrozenList(
                name
                for child in node.named_children
                for name in _bound_names(child, spec)
            )
        case _:
            return FrozenList()


def _name_nodes(
    definition: Node, spec: LanguageSpec
) -> FrozenList[Node | None]:
    named = definition.child_by_field_name(spec.name_field)
    bound = _bound_names(definition.child_by_field_name(BOUND_NAME), spec)
    if named is not None or not bound:
        return FrozenList((named,))
    return FrozenList(bound)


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


def _bindings(
    scope: Scope, spec: LanguageSpec
) -> FrozenList[tuple[Build, FrozenOrderedSet[str]]]:
    if scope.parent is not None:
        return FrozenList()
    return FrozenList((
        (_constant, spec.constant_types),
        (_alias, spec.alias_types),
    ))


def _builder(node: Node, spec: LanguageSpec, scope: Scope) -> Build | None:
    builders = FrozenList[tuple[Build, FrozenOrderedSet[str]]]((
        (_function, spec.function_types),
        (_class, spec.class_types),
        (_contract, spec.contract_types),
        *_bindings(scope, spec),
    ))
    return next(
        (build for build, types in builders if node.type in types), None
    )


def _declarations(
    scope: Scope, child: Node, spec: LanguageSpec, source: bytes
) -> FrozenList[DeclarationSyntax]:
    definition = _definition(child, spec)
    build = _builder(definition, spec, scope)
    if build is None:
        return _bound_functions(definition, spec, source)
    return FrozenList(
        named
        for name_node in _name_nodes(definition, spec)
        if (named := _named(definition, build, spec, name_node)) is not None
    )


def _named(
    definition: Node, build: Build, spec: LanguageSpec, name_node: Node | None
) -> DeclarationSyntax | None:
    names = _custom_names(definition, spec) or (
        (text(name_node), text(name_node)) if name_node is not None else None
    )
    if names is None:
        return None
    name, child_prefix = names
    return DeclarationSyntax(
        Name(name),
        Name(child_prefix),
        build,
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
) -> FrozenList[DeclarationSyntax]:
    return FrozenList(
        found
        for declarator in _declarators(node, spec)
        if (found := _bound_function(declarator, spec, source)) is not None
    )


def _bound_function(
    declarator: Node, spec: LanguageSpec, source: bytes
) -> DeclarationSyntax | None:
    match (
        declarator.child_by_field_name(spec.value_field),
        declarator.child_by_field_name(spec.name_field),
    ):
        case Node() as value, Node() as name_node if (
            value.type in spec.fn_value_types
        ):
            name = Name(_bytes(source, name_node).decode())
            return DeclarationSyntax(
                name,
                name,
                _function,
                declarator,
                value.child_by_field_name(spec.body_field),
                name_node,
            )
        case _:
            return None
