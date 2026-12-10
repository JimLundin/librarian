import hashlib
import re
from dataclasses import dataclass
from enum import IntEnum
from itertools import chain
from typing import Final, assert_never, final
lazy from collections.abc import Mapping, Sequence

from ordered.types import FrozenList, FrozenOrderedDict, FrozenOrderedSet

from librarian.core.digests import Digest
from librarian.core.edges import Edge, EdgeKind, kind_for_target
from librarian.core.grouping import group
from librarian.core.implicit import (
    CONSTRUCTION_DUNDERS,
    Construction,
    Conversion,
    Dispatch,
    Dunder,
    ImplicitCall,
    Named,
    Receiver,
    TypedName,
    TypeRef,
    dispatch,
    implicit_calls,
    typed_names,
)
from librarian.core.languages import spec_for
from librarian.core.symbols import (
    TOPLEVEL,
    Position,
    Span,
    Symbol,
    SymbolId,
    SymbolKind,
    WireId,
    declarations,
    extract,
    import_lines,
    innermost,
)
from librarian.core.tree import RepoPath, WirePath, parse_path
lazy from librarian.core.wire import Listed

DEFINITION: Final = 0x1
IMPORT_ROLE: Final = 0x2
INDEX_DOCUMENTS: Final = 2
DOCUMENT_PATH: Final = 1
DOCUMENT_OCCURRENCES: Final = 2
DOCUMENT_SYMBOLS: Final = 3
OCCURRENCE_RANGE: Final = 1
OCCURRENCE_SYMBOL: Final = 2
OCCURRENCE_ROLES: Final = 3
OCCURRENCE_SINGLE_LINE: Final = 8
OCCURRENCE_MULTI_LINE: Final = 9
INFO_SYMBOL: Final = 1
INFO_DOCUMENTATION: Final = 3
INFO_RELATIONSHIPS: Final = 4
RELATIONSHIP_SYMBOL: Final = 1
RELATIONSHIP_IS_IMPLEMENTATION: Final = 3
LOCAL: Final = "local "
MODULE_SUFFIXES: Final = ("/", "/__init__:")

RUST_TRAIT_IMPL: Final = re.compile(
    r"impl#\[[^\]]*\]\[([^\]]+)\]([^/#\[\]().]+)\(\)\.$"
)
METHOD: Final = re.compile(r"(?:^|[/ ])([^/# ]+)#([^/#().]+)\(\)\.$")
TYPE_FENCE: Final = ("```python\n", "\n```")
DISPLAYED_LABELS: Final = FrozenOrderedSet(("(variable)", "(constant)"))
DECLARED_AS: Final = ": "
PYTHON_SCHEME: Final = "scip-python"
SYMBOL_FIELDS: Final = 4
CLASS_SUFFIX: Final = "#"
MODULE_SUFFIX: Final = "/"
ASSIGNED: Final = " = "


class Wire(IntEnum):
    VARINT = 0
    FIXED64 = 1
    LENGTH = 2
    FIXED32 = 5


@final
class TruncatedVarintError(ValueError):
    def __init__(self) -> None:
        super().__init__("truncated varint")


@final
class UnsupportedWireError(ValueError):
    def __init__(self, wire: int) -> None:
        super().__init__(f"unsupported wire type {wire}")


@final
@dataclass(frozen=True, slots=True)
class Field:
    number: int
    value: int | bytes


@final
@dataclass(frozen=True, slots=True)
class Occurrence:
    symbol: str
    roles: int
    start: Position
    end: Position

    @property
    def is_definition(self) -> bool:
        return bool(self.roles & DEFINITION)

    @property
    def is_import(self) -> bool:
        return bool(self.roles & IMPORT_ROLE)

    @property
    def names_module(self) -> bool:
        return self.symbol.endswith(MODULE_SUFFIXES)


@final
@dataclass(frozen=True, slots=True)
class Implementation:
    implementer: str
    implemented: str


@final
@dataclass(frozen=True, slots=True)
class QualifiedType:
    name: str


@final
@dataclass(frozen=True, slots=True)
class DisplayedType:
    name: str


type TypeName = QualifiedType | DisplayedType


@final
@dataclass(frozen=True, slots=True)
class LocalType:
    local: str
    type_name: TypeName


@final
@dataclass(frozen=True, slots=True)
class Document:
    relative_path: str
    occurrences: FrozenList[Occurrence]
    implementations: FrozenList[Implementation]
    local_types: FrozenList[LocalType]


@final
@dataclass(frozen=True, slots=True)
class Snapshot:
    path: WirePath
    hash: str
    symbols: Listed[Symbol]
    imports: Listed[int]
    implicit: Listed[ImplicitCall]
    typed_names: Listed[TypedName]
    dispatch: Dispatch


@final
@dataclass(frozen=True, slots=True)
class IndexMeta:
    commit: str | None
    files: Listed[Snapshot]
    commands: Listed[str]

    def snapshots(self) -> FrozenOrderedDict[str, Snapshot]:
        return FrozenOrderedDict((str(snap.path), snap) for snap in self.files)


@final
@dataclass(frozen=True, slots=True)
class SymbolHashes:
    id: WireId
    signature: Digest
    body: Digest


@final
@dataclass(frozen=True, slots=True)
class Target:
    id: SymbolId
    kind: SymbolKind
    own: bool


@final
@dataclass(frozen=True, slots=True)
class Container:
    path: RepoPath
    symbols: FrozenList[Symbol]
    snapshot: Snapshot


def _varint(buf: bytes, start: int) -> tuple[int, int]:
    result = 0
    for offset, byte in enumerate(memoryview(buf)[start:]):
        result |= (byte & 0x7F) << (7 * offset)
        if not byte & 0x80:
            return result, start + offset + 1
    raise TruncatedVarintError


def _field(buf: bytes, start: int) -> tuple[Field, int]:
    tag, index = _varint(buf, start)
    number, wire = tag >> 3, tag & 7
    match wire:
        case Wire.VARINT:
            value, end = _varint(buf, index)
            return Field(number, value), end
        case Wire.LENGTH:
            size, begin = _varint(buf, index)
            return Field(number, buf[begin : begin + size]), begin + size
        case Wire.FIXED64:
            return Field(number, buf[index : index + 8]), index + 8
        case Wire.FIXED32:
            return Field(number, buf[index : index + 4]), index + 4
        case _:
            raise UnsupportedWireError(wire)


def fields(buf: bytes) -> FrozenList[Field]:
    found: list[Field] = []
    index = 0
    while index < len(buf):
        field, index = _field(buf, index)
        found.append(field)
    return FrozenList(found)


def _int32(value: int) -> int:
    value &= 0xFFFFFFFF
    return value - (1 << 32) if value & 0x80000000 else value


def _packed(buf: bytes) -> FrozenList[int]:
    values: list[int] = []
    index = 0
    while index < len(buf):
        value, index = _varint(buf, index)
        values.append(_int32(value))
    return FrozenList(values)


def _blobs(found: Sequence[Field], number: int) -> FrozenList[bytes]:
    return FrozenList(
        field.value
        for field in found
        if field.number == number and isinstance(field.value, bytes)
    )


def _ints(found: Sequence[Field], number: int) -> FrozenList[int]:
    return FrozenList(
        _int32(field.value)
        for field in found
        if field.number == number and isinstance(field.value, int)
    )


def _text(found: Sequence[Field], number: int) -> str:
    return next(reversed(_blobs(found, number)), b"").decode()


def _int(found: Sequence[Field], number: int) -> int:
    return next(reversed(_ints(found, number)), 0)


def _span(values: Sequence[int]) -> tuple[Position, Position]:
    match values:
        case [line, start, end]:
            return Position(line + 1, start), Position(line + 1, end)
        case [start_line, start, end_line, end]:
            return Position(start_line + 1, start), Position(end_line + 1, end)
        case _:
            return Position(1, 0), Position(1, 0)


def _legacy_range(found: Sequence[Field]) -> FrozenList[int]:
    return FrozenList(
        chain(
            chain.from_iterable(
                _packed(blob) for blob in _blobs(found, OCCURRENCE_RANGE)
            ),
            _ints(found, OCCURRENCE_RANGE),
        )
    )


def _typed_range(found: Sequence[Field]) -> FrozenList[int] | None:
    single = next(reversed(_blobs(found, OCCURRENCE_SINGLE_LINE)), None)
    multi = next(reversed(_blobs(found, OCCURRENCE_MULTI_LINE)), None)
    if multi is not None:
        inner = fields(multi)
        return FrozenList(_int(inner, number) for number in (1, 2, 3, 4))
    if single is not None:
        inner = fields(single)
        return FrozenList(_int(inner, number) for number in (1, 2, 3))
    return None


def occurrence(buf: bytes) -> Occurrence:
    found = fields(buf)
    start, end = _span(_typed_range(found) or _legacy_range(found))
    return Occurrence(
        _text(found, OCCURRENCE_SYMBOL),
        _int(found, OCCURRENCE_ROLES),
        start,
        end,
    )


def _implemented(relationship: bytes) -> str | None:
    found = fields(relationship)
    target = _blobs(found, RELATIONSHIP_SYMBOL)
    if not _int(found, RELATIONSHIP_IS_IMPLEMENTATION) or not target:
        return None
    return _text(found, RELATIONSHIP_SYMBOL)


def _implementations(info: bytes) -> FrozenList[Implementation]:
    found = fields(info)
    implementer = _text(found, INFO_SYMBOL)
    return FrozenList(
        Implementation(implementer, implemented)
        for relationship in _blobs(found, INFO_RELATIONSHIPS)
        if (implemented := _implemented(relationship)) is not None
    )


def _local_type(info: bytes) -> LocalType | None:
    found = fields(info)
    local = _text(found, INFO_SYMBOL)
    type_name = _documented_type(_text(found, INFO_DOCUMENTATION))
    if not local.startswith(LOCAL) or type_name is None:
        return None
    return LocalType(local, type_name)


def document(buf: bytes) -> Document:
    found = fields(buf)
    infos = _blobs(found, DOCUMENT_SYMBOLS)
    return Document(
        _text(found, DOCUMENT_PATH),
        FrozenList(
            occurrence(blob) for blob in _blobs(found, DOCUMENT_OCCURRENCES)
        ),
        FrozenList(
            chain.from_iterable(_implementations(info) for info in infos)
        ),
        FrozenList(
            typed for info in infos if (typed := _local_type(info)) is not None
        ),
    )


def decode_index(data: bytes) -> FrozenList[Document]:
    return FrozenList(
        document(blob) for blob in _blobs(fields(data), INDEX_DOCUMENTS)
    )


def content_hash(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def snapshot(path: RepoPath, source: bytes) -> Snapshot:
    return Snapshot(
        path,
        content_hash(source),
        FrozenList(extract(path, source).values()),
        FrozenList(import_lines(path, source)),
        FrozenList(implicit_calls(path, source)),
        FrozenList(typed_names(path, source)),
        dispatch(path, source),
    )


def indexable(documents: Sequence[Document]) -> FrozenList[str]:
    return FrozenList(
        doc.relative_path
        for doc in documents
        if spec_for(doc.relative_path) is not None
    )


def index_meta(
    commit: str | None, commands: Sequence[str], sources: Mapping[str, bytes]
) -> IndexMeta:
    return IndexMeta(
        commit,
        FrozenList(
            snapshot(path, source)
            for text, source in sources.items()
            if isinstance(path := parse_path(text), RepoPath)
        ),
        FrozenList(commands),
    )


def symbol_hashes(symbols: Sequence[Symbol]) -> FrozenList[SymbolHashes]:
    return FrozenList(
        SymbolHashes(symbol.id, symbol.signature, symbol.body)
        for symbol in symbols
    )


def indexed_hashes(meta: IndexMeta) -> FrozenList[SymbolHashes]:
    return symbol_hashes(
        FrozenList(chain.from_iterable(snap.symbols for snap in meta.files))
    )


def exact_symbols(
    symbols: Sequence[SymbolHashes], indexed: Sequence[SymbolHashes]
) -> FrozenList[SymbolId]:
    known = FrozenOrderedSet(indexed)
    return FrozenList(symbol.id for symbol in symbols if symbol in known)


def _containers(
    documents: Sequence[Document], snapshots: Mapping[str, Snapshot]
) -> FrozenOrderedDict[str, Container]:
    return FrozenOrderedDict(
        (
            doc.relative_path,
            Container(snap.path, declarations(snap.symbols), snap),
        )
        for doc in documents
        if spec_for(doc.relative_path) is not None
        and (snap := snapshots.get(doc.relative_path)) is not None
    )


def _definition_target(container: Container, found: Occurrence) -> Target:
    empty = found.start == found.end
    owner = None if empty else innermost(container.symbols, found.start)
    if owner is None:
        return Target(
            SymbolId(container.path, TOPLEVEL), SymbolKind.TOPLEVEL, empty
        )
    return Target(owner.id, owner.kind, owner.name_at == found.start)


def _is_named_definition(found: Occurrence) -> bool:
    return (
        found.is_definition
        and bool(found.symbol)
        and not found.symbol.startswith(LOCAL)
    )


def _defined(
    documents: Sequence[Document], containers: Mapping[str, Container]
) -> FrozenOrderedDict[str, Target]:
    return FrozenOrderedDict(
        (found.symbol, _definition_target(container, found))
        for doc in documents
        if (container := containers.get(doc.relative_path)) is not None
        for found in doc.occurrences
        if _is_named_definition(found)
    )


def _declared_implementations(
    documents: Sequence[Document], defined: Mapping[str, Target]
) -> FrozenList[tuple[Target, Target]]:
    return FrozenList(
        (implementer, implemented)
        for doc in documents
        for pair in doc.implementations
        if (implementer := defined.get(pair.implementer)) is not None
        and (implemented := defined.get(pair.implemented)) is not None
    )


def _rust_implementations(
    defined: Mapping[str, Target],
) -> FrozenList[tuple[Target, Target]]:
    methods = group(
        FrozenList(
            (match.groups(), symbol)
            for symbol in defined
            if (match := METHOD.search(symbol)) is not None
        )
    )
    return FrozenList(
        (implementer, implemented)
        for symbol, implementer in defined.items()
        if (match := RUST_TRAIT_IMPL.search(symbol)) is not None
        for target in methods.get(match.groups(), ())
        if (implemented := defined.get(target)) is not None
    )


def _implementation_edges(
    pairs: Sequence[tuple[Target, Target]],
) -> FrozenList[Edge]:
    return FrozenList(
        Edge(
            implementer.id,
            implemented.id,
            EdgeKind.IMPLEMENTS,
            implementer.id.path,
        )
        for implementer, implemented in pairs
    )


def _reference_kind(
    found: Occurrence, target: Target, imports: Sequence[int]
) -> EdgeKind:
    if found.is_import or found.names_module or found.start.line in imports:
        return EdgeKind.IMPORT
    if not target.own:
        return EdgeKind.MEMBER
    return kind_for_target(target.kind)


def _reference_edges(
    documents: Sequence[Document],
    containers: Mapping[str, Container],
    defined: Mapping[str, Target],
) -> FrozenList[Edge]:
    return FrozenList(
        Edge(
            _owner(container, found.start),
            target.id,
            _reference_kind(found, target, container.snapshot.imports),
            container.path,
        )
        for doc in documents
        if (container := containers.get(doc.relative_path)) is not None
        for found in doc.occurrences
        if not found.is_definition
        and (target := defined.get(found.symbol)) is not None
    )


def _dotted(names: Sequence[str]) -> str | None:
    if not all(name.isidentifier() for name in names):
        return None
    return ".".join(names)


def _fenced(documentation: str) -> str | None:
    opening, closing = TYPE_FENCE
    if not documentation.startswith(opening):
        return None
    inner = documentation.removeprefix(opening)
    if not inner.endswith(closing):
        return None
    return inner.removesuffix(closing)


def _displayed(hover: str) -> DisplayedType | None:
    label, _, declaration = hover.partition(" ")
    name, _, shown = declaration.partition(DECLARED_AS)
    if label not in DISPLAYED_LABELS or not name.isidentifier():
        return None
    return DisplayedType(shown) if shown.isidentifier() else None


def _documented_type(documentation: str) -> TypeName | None:
    inner = _fenced(documentation)
    if inner is None:
        return None
    displayed = _displayed(inner)
    if displayed is not None:
        return displayed
    declared, _, _ = inner.partition(ASSIGNED)
    qualified = _dotted(declared.split("."))
    return QualifiedType(qualified) if qualified is not None else None


def qualified_class(symbol: str) -> str | None:
    match symbol.split(" ", SYMBOL_FIELDS):
        case [scheme, _, _, _, descriptor] if scheme == PYTHON_SCHEME:
            module, _, classes = descriptor.rpartition("/")
            if not classes.endswith(CLASS_SUFFIX):
                return None
            return _dotted((
                *module.strip("`").split("."),
                *classes.removesuffix(CLASS_SUFFIX).split(CLASS_SUFFIX),
            ))
        case _:
            return None


def module_name(symbol: str) -> str | None:
    match symbol.split(" ", SYMBOL_FIELDS):
        case [scheme, _, _, _, descriptor] if (
            scheme == PYTHON_SCHEME and descriptor.endswith(MODULE_SUFFIX)
        ):
            return _dotted(
                descriptor.removesuffix(MODULE_SUFFIX).strip("`").split(".")
            )
        case _:
            return None


@final
@dataclass(frozen=True, slots=True)
class Classes:
    defined: FrozenOrderedDict[str, Target]
    bases: FrozenOrderedDict[str, FrozenOrderedSet[str]]
    named: FrozenOrderedDict[str, str]
    displayed: FrozenOrderedDict[str, str]

    def class_named(self, type_name: TypeName) -> str | None:
        match type_name:
            case QualifiedType(name):
                return self.named.get(name)
            case DisplayedType(name):
                return self.displayed.get(name)
            case _:
                assert_never(type_name)

    def lineage(self, cls: str) -> FrozenOrderedSet[str]:
        order: list[str] = []
        stack = [cls]
        while stack:
            current = stack.pop()
            if current in order:
                continue
            order.append(current)
            stack.extend(reversed(self.bases.get(current, ())))
        return FrozenOrderedSet(order)

    def member(self, cls: str, descriptor: str) -> Target | None:
        return next(
            (
                target
                for ancestor in self.lineage(cls)
                if (target := self.defined.get(f"{ancestor}{descriptor}"))
                is not None
            ),
            None,
        )

    def implementation(self, cls: str, dunder: Dunder) -> Target | None:
        return self.member(cls, dunder.descriptor)

    def constructed(self, symbol: str) -> str | None:
        target = self.defined.get(symbol)
        if target is None or target.kind is not SymbolKind.CLASS:
            return None
        return symbol


@final
@dataclass(frozen=True, slots=True)
class Sites:
    symbols: FrozenOrderedDict[Span, str]
    local_types: FrozenOrderedDict[str, TypeName]
    declared_classes: FrozenOrderedDict[str, str]

    def symbol_at(self, span: Span) -> str:
        return self.symbols.get(span, "")

    def class_of(self, span: Span, classes: Classes) -> str | None:
        symbol = self.symbol_at(span)
        declared = self.declared_classes.get(symbol)
        if declared is not None:
            return declared
        local = self.local_types.get(symbol)
        return classes.class_named(local) if local is not None else None


def _shown(qualified: str) -> str:
    _, _, name = qualified.rpartition(".")
    return name


def displayed_classes(named: Mapping[str, str]) -> FrozenOrderedDict[str, str]:
    shown = group(
        FrozenList((_shown(name), symbol) for name, symbol in named.items())
    )
    return FrozenOrderedDict(
        (name, next(iter(symbols)))
        for name, symbols in shown.items()
        if len(symbols) == 1
    )


def _classes(
    documents: Sequence[Document], defined: Mapping[str, Target]
) -> Classes:
    named = FrozenOrderedDict(
        (name, symbol)
        for symbol, target in defined.items()
        if target.kind is SymbolKind.CLASS
        and (name := qualified_class(symbol)) is not None
    )
    return Classes(
        FrozenOrderedDict(defined),
        group(
            FrozenList(
                (pair.implementer, pair.implemented)
                for doc in documents
                for pair in doc.implementations
            )
        ),
        named,
        displayed_classes(named),
    )


def _spans(
    occurrences: Sequence[Occurrence], *, definitions: bool
) -> FrozenOrderedDict[Span, str]:
    return FrozenOrderedDict(
        (Span(found.start, found.end), found.symbol)
        for found in occurrences
        if found.is_definition is definitions
    )


def declared_classes(
    typed_names: Sequence[TypedName],
    occurrences: Sequence[Occurrence],
    classes: Classes,
) -> FrozenOrderedDict[str, str]:
    defined = _spans(occurrences, definitions=True)
    named = FrozenOrderedDict(
        chain(defined.items(), _spans(occurrences, definitions=False).items())
    )
    return FrozenOrderedDict(
        (declared, cls)
        for typed in typed_names
        if (declared := defined.get(typed.name)) is not None
        and (cls := classes.constructed(named.get(typed.type_name, "")))
        is not None
    )


def _sites(doc: Document, container: Container, classes: Classes) -> Sites:
    return Sites(
        _spans(doc.occurrences, definitions=False),
        FrozenOrderedDict(
            (typed.local, typed.type_name) for typed in doc.local_types
        ),
        declared_classes(
            container.snapshot.typed_names, doc.occurrences, classes
        ),
    )


def _class_of(receiver: Receiver, sites: Sites, classes: Classes) -> str | None:
    match receiver:
        case Named(name):
            return sites.class_of(name, classes)
        case Construction(callee):
            return classes.constructed(sites.symbol_at(callee))
        case _:
            assert_never(receiver)


def _rendered(
    found: Conversion, sites: Sites, classes: Classes
) -> FrozenList[Target]:
    cls = _class_of(found.receiver, sites, classes)
    if cls is None:
        return FrozenList()
    return FrozenList(
        next(
            (
                (target,)
                for dunder in found.rendering.lookup
                if (target := classes.implementation(cls, dunder)) is not None
            ),
            (),
        )
    )


def _initialised(
    found: Construction, sites: Sites, classes: Classes
) -> FrozenList[Target]:
    cls = _class_of(found, sites, classes)
    if cls is None:
        return FrozenList()
    return FrozenList(
        target
        for dunder in CONSTRUCTION_DUNDERS
        if (target := classes.implementation(cls, dunder)) is not None
    )


def implemented(
    call: ImplicitCall, sites: Sites, classes: Classes
) -> FrozenList[Target]:
    match call:
        case Construction():
            return _initialised(call, sites, classes)
        case Conversion():
            return _rendered(call, sites, classes)
        case _:
            assert_never(call)


def _implicit_edges(
    documents: Sequence[Document],
    containers: Mapping[str, Container],
    classes: Classes,
) -> FrozenList[Edge]:
    return FrozenList(
        chain.from_iterable(
            _document_implicit_edges(doc, container, classes)
            for doc in documents
            if (container := containers.get(doc.relative_path)) is not None
        )
    )


def _document_implicit_edges(
    doc: Document, container: Container, classes: Classes
) -> FrozenList[Edge]:
    sites = _sites(doc, container, classes)
    return FrozenList(
        Edge(
            _owner(container, call.at),
            target.id,
            kind_for_target(target.kind),
            container.path,
        )
        for call in container.snapshot.implicit
        for target in implemented(call, sites, classes)
    )


def _named(occurrences: Sequence[Occurrence]) -> FrozenOrderedDict[Span, str]:
    return FrozenOrderedDict(
        chain(
            _spans(occurrences, definitions=True).items(),
            _spans(occurrences, definitions=False).items(),
        )
    )


@final
@dataclass(frozen=True, slots=True)
class Unions:
    declared: FrozenOrderedDict[str, FrozenList[str]]
    aliases: FrozenOrderedDict[str, FrozenList[str]]
    displayed: FrozenOrderedDict[str, str]

    def alias_named(self, type_name: TypeName) -> str | None:
        match type_name:
            case QualifiedType(name):
                return name if name in self.aliases else None
            case DisplayedType(name):
                return self.displayed.get(name)
            case _:
                assert_never(type_name)

    def receiver(
        self, symbol: str, sites: Sites, classes: Classes
    ) -> FrozenList[str]:
        match self.declared.get(symbol), sites.local_types.get(symbol):
            case FrozenList() as declared, _:
                return declared
            case _, QualifiedType() | DisplayedType() as local:
                return FrozenList(
                    key
                    for key in (
                        self.alias_named(local),
                        classes.class_named(local),
                    )
                    if key is not None
                )
            case _:
                return FrozenList()

    def members(
        self, types: Sequence[str], classes: Classes
    ) -> FrozenOrderedSet[str]:
        order: list[str] = []
        stack = [*reversed(types)]
        while stack:
            current = stack.pop()
            if current in order:
                continue
            order.append(current)
            stack.extend(reversed(self.aliases.get(current, ())))
        return FrozenOrderedSet(
            cls
            for key in order
            if (cls := classes.constructed(key)) is not None
        )


def type_key(
    ref: TypeRef, named: Mapping[Span, str], classes: Classes
) -> str | None:
    symbol = named.get(ref.name, "")
    cls = classes.constructed(symbol)
    if cls is not None:
        return cls
    module = module_name(symbol)
    return f"{module}.{ref.text}" if module is not None else None


def _type_keys(
    types: Sequence[TypeRef], named: Mapping[Span, str], classes: Classes
) -> FrozenList[str]:
    return FrozenList(
        key
        for ref in types
        if (key := type_key(ref, named, classes)) is not None
    )


def declared_unions(
    dispatches: Sequence[tuple[Dispatch, Sequence[Occurrence]]],
    classes: Classes,
) -> Unions:
    named = FrozenList(
        (found, _spans(occurrences, definitions=True), _named(occurrences))
        for found, occurrences in dispatches
    )
    aliases = FrozenOrderedDict(
        (key, _type_keys(alias.types, spans, classes))
        for found, _, spans in named
        for alias in found.aliases
        if (key := type_key(alias.alias, spans, classes)) is not None
    )
    return Unions(
        FrozenOrderedDict(
            (symbol, _type_keys(declared.types, spans, classes))
            for found, defined, spans in named
            for declared in found.declared
            if (symbol := defined.get(declared.declared)) is not None
        ),
        aliases,
        displayed_classes(FrozenOrderedDict((key, key) for key in aliases)),
    )


def dispatched(
    member: str, types: Sequence[str], unions: Unions, classes: Classes
) -> FrozenList[Target]:
    owner, _, descriptor = member.rpartition(CLASS_SUFFIX)
    if not owner or not descriptor:
        return FrozenList()
    return FrozenList(
        target
        for cls in unions.members(types, classes)
        if (target := classes.member(cls, descriptor)) is not None
    )


def _dispatch_edges(
    documents: Sequence[Document],
    containers: Mapping[str, Container],
    classes: Classes,
) -> FrozenList[Edge]:
    found = FrozenList(
        (doc, container)
        for doc in documents
        if (container := containers.get(doc.relative_path)) is not None
    )
    unions = declared_unions(
        FrozenList(
            (container.snapshot.dispatch, doc.occurrences)
            for doc, container in found
        ),
        classes,
    )
    return FrozenList(
        chain.from_iterable(
            _document_dispatch_edges(doc, container, classes, unions)
            for doc, container in found
        )
    )


def _document_dispatch_edges(
    doc: Document, container: Container, classes: Classes, unions: Unions
) -> FrozenList[Edge]:
    sites = _sites(doc, container, classes)
    return FrozenList(
        Edge(
            _owner(container, access.member.start),
            target.id,
            kind_for_target(target.kind),
            container.path,
        )
        for access in container.snapshot.dispatch.accesses
        for target in dispatched(
            sites.symbol_at(access.member),
            unions.receiver(sites.symbol_at(access.receiver), sites, classes),
            unions,
            classes,
        )
    )


def _owner(container: Container, at: Position) -> SymbolId:
    match innermost(container.symbols, at):
        case Symbol() as owner:
            return owner.id
        case _:
            return SymbolId(container.path, TOPLEVEL)


def _kept(edge: Edge) -> bool:
    return edge.src != edge.dst and not edge.src.encloses(edge.dst)


@final
@dataclass(frozen=True, slots=True)
class IndexContents:
    edges: FrozenList[Edge]
    meta: IndexMeta


NO_CONTENTS: Final = IndexContents(
    FrozenList(), IndexMeta(None, FrozenList(), FrozenList())
)


def scip_edges(
    documents: Sequence[Document], meta: IndexMeta
) -> FrozenList[Edge]:
    containers = _containers(documents, meta.snapshots())
    defined = _defined(documents, containers)
    classes = _classes(documents, defined)
    edges = chain(
        _implementation_edges(_declared_implementations(documents, defined)),
        _implementation_edges(_rust_implementations(defined)),
        _reference_edges(documents, containers, defined),
        _implicit_edges(documents, containers, classes),
        _dispatch_edges(documents, containers, classes),
    )
    return FrozenList(FrozenOrderedSet(edge for edge in edges if _kept(edge)))
