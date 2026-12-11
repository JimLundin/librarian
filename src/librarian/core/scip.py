import hashlib
import re
from dataclasses import dataclass
from enum import IntEnum, StrEnum, auto
from itertools import chain
from typing import Final, assert_never, final
lazy from collections.abc import Mapping, Sequence

from ordered.types import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
    OrderedSet,
)

from librarian.core.digests import Digest
from librarian.core.edges import Edge, EdgeKind, kind_for_target
from librarian.core.grouping import group
from librarian.core.implicit import (
    CONSTRUCTION_DUNDERS,
    Construction,
    Conversion,
    DeclaredType,
    Dispatch,
    Dunder,
    ImplicitCall,
    Named,
    Rendering,
    Element,
    Elements,
    Lookup,
    TypeAlias,
    TypeRef,
    Typed,
    dispatch,
    implicit_calls,
    module_names,
)
from librarian.core.languages import spec_for
from librarian.core.symbols import (
    Alias,
    Class,
    Declaration,
    Position,
    Span,
    SymbolId,
    TopLevel,
    WireId,
    body_of,
    declarations,
    extract,
    import_lines,
    innermost,
    signature_of,
)
from librarian.core.tree import RepoPath, WirePath, parse_path
lazy from librarian.core.symbols import Symbol
lazy from librarian.core.wire import Listed, WireSymbol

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
INFO_RELATIONSHIPS: Final = 4
RELATIONSHIP_SYMBOL: Final = 1
RELATIONSHIP_IS_IMPLEMENTATION: Final = 3
LOCAL: Final = "local "
MODULE_SUFFIXES: Final = ("/", "/__init__:")

RUST_TRAIT_IMPL: Final = re.compile(
    r"impl#\[[^\]]*\]\[([^\]]+)\]([^/#\[\]().]+)\(\)\.$"
)
METHOD: Final = re.compile(r"(?:^|[/ ])([^/# ]+)#([^/#().]+)\(\)\.$")
PYTHON_SCHEME: Final = "scip-python"
SYMBOL_FIELDS: Final = 4
CLASS_SUFFIX: Final = "#"
MODULE_SUFFIX: Final = "/"
FIELD_SUFFIX: Final = "."
METHOD_SUFFIX: Final = "()."
ITERABLE_FORMS: Final = FrozenOrderedSet((
    "builtins.list",
    "builtins.tuple",
    "builtins.set",
    "builtins.frozenset",
    "builtins.dict",
    "typing.Iterable",
    "typing.Iterator",
    "typing.Collection",
    "typing.Sequence",
    "typing.MutableSequence",
    "typing.AbstractSet",
    "typing.MutableSet",
    "typing.Mapping",
    "typing.MutableMapping",
    "ordered.types.FrozenList",
    "ordered.types.FrozenOrderedSet",
    "ordered.types.FrozenOrderedDict",
))
MAPPING_FORMS: Final = FrozenOrderedSet((
    "builtins.dict",
    "typing.Mapping",
    "typing.MutableMapping",
    "ordered.types.FrozenOrderedDict",
))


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
class Document:
    relative_path: str
    occurrences: FrozenList[Occurrence]
    implementations: FrozenList[Implementation]


@final
@dataclass(frozen=True, slots=True)
class Snapshot:
    path: WirePath
    hash: str
    symbols: Listed[WireSymbol]
    imports: Listed[int]
    module_names: Listed[TypeRef]
    implicit: Listed[ImplicitCall]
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
    symbol: Declaration | TopLevel
    own: bool

    @property
    def id(self) -> SymbolId:
        return self.symbol.id

    @property
    def is_class(self) -> bool:
        match self.symbol:
            case Class():
                return True
            case _:
                return False


@final
@dataclass(frozen=True, slots=True)
class Container:
    path: RepoPath
    symbols: FrozenList[Declaration]
    named: FrozenOrderedDict[Position, Declaration]
    toplevel: TopLevel
    snapshot: Snapshot

    def owners(self, at: Position) -> FrozenList[SymbolId]:
        match innermost(self.symbols, at):
            case None:
                return FrozenList((self.toplevel.id,))
            case owner:
                return FrozenList(
                    symbol.id
                    for symbol in self.symbols
                    if symbol.span == owner.span
                )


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


def document(buf: bytes) -> Document:
    found = fields(buf)
    return Document(
        _text(found, DOCUMENT_PATH),
        FrozenList(
            occurrence(blob) for blob in _blobs(found, DOCUMENT_OCCURRENCES)
        ),
        FrozenList(
            chain.from_iterable(
                _implementations(info)
                for info in _blobs(found, DOCUMENT_SYMBOLS)
            )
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
        FrozenList(module_names(path, source)),
        FrozenList(implicit_calls(path, source)),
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
        SymbolHashes(symbol.id, signature_of(symbol), body_of(symbol))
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
        (doc.relative_path, container)
        for doc in documents
        if (snap := _indexed(doc.relative_path, snapshots)) is not None
        and (container := _container(snap)) is not None
    )


def _indexed(path: str, snapshots: Mapping[str, Snapshot]) -> Snapshot | None:
    return snapshots.get(path) if spec_for(path) is not None else None


def _container(snap: Snapshot) -> Container | None:
    match _toplevel(snap.symbols):
        case TopLevel() as toplevel:
            symbols = declarations(snap.symbols)
            named = FrozenOrderedDict(
                (symbol.name_at, symbol) for symbol in symbols
            )
            return Container(snap.path, symbols, named, toplevel, snap)
        case None:
            return None


def _as_toplevel(symbol: Symbol) -> TopLevel | None:
    match symbol:
        case TopLevel():
            return symbol
        case _:
            return None


def _toplevel(symbols: Sequence[Symbol]) -> TopLevel | None:
    return next(filter(None, map(_as_toplevel, symbols)), None)


def _definition_target(container: Container, found: Occurrence) -> Target:
    if found.start == found.end:
        return Target(container.toplevel, own=True)
    named = container.named.get(found.start)
    if named is not None:
        return Target(named, own=True)
    owner = innermost(container.symbols, found.start)
    return Target(owner or container.toplevel, own=False)


def _is_named_definition(found: Occurrence) -> bool:
    return (
        found.is_definition
        and bool(found.symbol)
        and not found.symbol.startswith(LOCAL)
        and not found.names_module
    )


def _alias_at(container: Container, found: Occurrence) -> Alias | None:
    if not found.is_definition or not found.names_module:
        return None
    match container.named.get(found.start):
        case Alias() as alias:
            return alias
        case _:
            return None


def _aliases(
    documents: Sequence[Document], containers: Mapping[str, Container]
) -> FrozenOrderedDict[tuple[str, str], Target]:
    return FrozenOrderedDict(
        ((found.symbol, alias.id.name), Target(alias, own=True))
        for doc in documents
        if (container := containers.get(doc.relative_path)) is not None
        for found in doc.occurrences
        if (alias := _alias_at(container, found)) is not None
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


def _reference_kind(target: Target) -> EdgeKind:
    if not target.own:
        return EdgeKind.MEMBER
    return kind_for_target(target.symbol)


@final
@dataclass(frozen=True, slots=True)
class Referable:
    defined: FrozenOrderedDict[str, Target]
    aliases: FrozenOrderedDict[tuple[str, str], Target]

    def target(
        self, found: Occurrence, names: Mapping[Span, str]
    ) -> Target | None:
        if not found.names_module:
            return self.defined.get(found.symbol)
        match names.get(Span(found.start, found.end)):
            case None:
                return None
            case name:
                return self.aliases.get((found.symbol, name))


def _is_reference(found: Occurrence, imports: OrderedSet[int]) -> bool:
    return not (
        found.is_definition or found.is_import or found.start.line in imports
    )


def _references(doc: Document, container: Container) -> FrozenList[Occurrence]:
    imports = FrozenOrderedSet(container.snapshot.imports)
    return FrozenList(
        found for found in doc.occurrences if _is_reference(found, imports)
    )


def _reference_edges(
    documents: Sequence[Document],
    containers: Mapping[str, Container],
    referable: Referable,
) -> FrozenList[Edge]:
    return FrozenList(
        chain.from_iterable(
            _document_reference_edges(doc, container, referable)
            for doc in documents
            if (container := containers.get(doc.relative_path)) is not None
        )
    )


def _document_reference_edges(
    doc: Document, container: Container, referable: Referable
) -> FrozenList[Edge]:
    names = _spelled(container.snapshot)
    return FrozenList(
        Edge(owner, target.id, _reference_kind(target), container.path)
        for found in _references(doc, container)
        if (target := referable.target(found, names)) is not None
        for owner in container.owners(found.start)
    )


def _spelled(snap: Snapshot) -> FrozenOrderedDict[Span, str]:
    return FrozenOrderedDict(
        (named.name, named.text) for named in snap.module_names
    )


def _dotted(names: Sequence[str]) -> str | None:
    if not all(name.isidentifier() for name in names):
        return None
    return ".".join(names)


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

    def rendering(self, cls: str, rendering: Rendering) -> Target | None:
        return next(
            (
                target
                for dunder in rendering.lookup
                if (target := self.implementation(cls, dunder)) is not None
            ),
            None,
        )

    def constructed(self, symbol: str) -> str | None:
        target = self.defined.get(symbol)
        if target is None or not target.is_class:
            return None
        return symbol


def _classes(
    documents: Sequence[Document], defined: Mapping[str, Target]
) -> Classes:
    return Classes(
        FrozenOrderedDict(defined),
        group(
            FrozenList(
                (pair.implementer, pair.implemented)
                for doc in documents
                for pair in doc.implementations
            )
        ),
    )


def _scoped(found: Occurrence, path: str) -> str:
    if found.symbol.startswith(LOCAL):
        return f"{found.symbol} {path}"
    return found.symbol


def _spans(doc: Document, *, definitions: bool) -> FrozenOrderedDict[Span, str]:
    return FrozenOrderedDict(
        (Span(found.start, found.end), _scoped(found, doc.relative_path))
        for found in doc.occurrences
        if found.is_definition is definitions
    )


@final
@dataclass(frozen=True, slots=True)
class Names:
    defined: FrozenOrderedDict[Span, str]
    referenced: FrozenOrderedDict[Span, str]

    def symbol_at(self, span: Span) -> str:
        return self.referenced.get(span, "")

    def named(self, span: Span) -> str:
        return self.referenced.get(span, self.defined.get(span, ""))


def names_of(doc: Document) -> Names:
    return Names(_spans(doc, definitions=True), _spans(doc, definitions=False))


class Part(StrEnum):
    DECLARED = auto()
    ELEMENT = auto()
    VALUE = auto()


@final
@dataclass(frozen=True, slots=True)
class Of:
    part: Part
    of: Ref


type Ref = str | Of


@final
@dataclass(frozen=True, slots=True)
class Resolved:
    members: FrozenList[Ref]
    elements: FrozenList[Resolved]
    values: FrozenList[Resolved]

    def part(self, part: Part) -> FrozenList[Resolved]:
        match part:
            case Part.ELEMENT:
                return self.elements
            case Part.VALUE:
                return self.values
            case Part.DECLARED:
                return FrozenList((self,))
            case _:
                assert_never(part)


UNDECLARED: Final = Resolved(FrozenList(), FrozenList(), FrozenList())


def of_refs(*refs: Ref) -> Resolved:
    return Resolved(FrozenList(refs), FrozenList(), FrozenList())


@final
@dataclass(frozen=True, slots=True)
class Types:
    declared: FrozenOrderedDict[str, Resolved]
    aliases: FrozenOrderedDict[str, Resolved]
    returns: FrozenOrderedDict[str, Resolved]

    def standing_for(self, key: str) -> Resolved:
        return self.aliases.get(key, self.returns.get(key, UNDECLARED))

    def _standing(self, ref: Ref, seen: list[Ref]) -> FrozenList[Resolved]:
        match ref:
            case str():
                return FrozenList((self.standing_for(ref),))
            case Of(part=Part.DECLARED, of=str() as symbol):
                return FrozenList((self.declared.get(symbol, UNDECLARED),))
            case Of(part=Part.DECLARED):
                return FrozenList()
            case Of(part=part, of=of):
                return FrozenList(
                    found
                    for each in self._reached(of_refs(of), seen)
                    for found in each.part(part)
                )
            case _:
                assert_never(ref)

    def _reached(
        self, start: Resolved, seen: list[Ref]
    ) -> FrozenList[Resolved]:
        order: list[Resolved] = []
        stack = [start]
        while stack:
            current = stack.pop()
            order.append(current)
            for member in reversed(current.members):
                if member in seen:
                    continue
                seen.append(member)
                stack.extend(reversed(self._standing(member, seen)))
        return FrozenList(order)

    def classes(
        self, start: Resolved, classes: Classes
    ) -> FrozenOrderedSet[str]:
        return FrozenOrderedSet(
            cls
            for each in self._reached(start, [])
            for member in each.members
            if isinstance(member, str)
            and (cls := classes.constructed(member)) is not None
        )

    def classes_of(
        self, symbol: str, classes: Classes
    ) -> FrozenOrderedSet[str]:
        return self.classes(of_refs(Of(Part.DECLARED, symbol)), classes)


def type_key(ref: TypeRef, names: Names, classes: Classes) -> str | None:
    symbol = names.named(ref.name)
    cls = classes.constructed(symbol)
    if cls is not None:
        return cls
    module = module_name(symbol)
    return f"{module}.{ref.text}" if module is not None else None


def _type_keys(
    types: Sequence[TypeRef], names: Names, classes: Classes
) -> FrozenList[str]:
    return FrozenList(
        key
        for ref in types
        if (key := type_key(ref, names, classes)) is not None
    )


def _form(form: TypeRef, names: Names) -> str | None:
    return qualified_class(names.named(form.name))


def _holds_its_parameter(alias: TypeAlias, names: Names) -> bool:
    match alias.parameters:
        case [first, *_]:
            return any(
                _form(elements.form, names) in ITERABLE_FORMS
                and FrozenList(
                    ref.text
                    for argument in elements.arguments
                    for ref in argument.members
                )
                == FrozenList((first,))
                for elements in alias.aliased.elements
            )
        case _:
            return False


def holders(
    dispatches: Sequence[tuple[Dispatch, Names]], classes: Classes
) -> FrozenOrderedSet[str]:
    return FrozenOrderedSet(
        key
        for each, names in dispatches
        for alias in each.aliases
        if _holds_its_parameter(alias, names)
        and (key := type_key(alias.alias, names, classes)) is not None
    )


def typed_ref(typed: Typed, names: Names) -> Ref | None:
    match typed:
        case Named(name):
            symbol = names.symbol_at(name)
            return Of(Part.DECLARED, symbol) if symbol else None
        case Construction(callee):
            return names.symbol_at(callee) or None
        case Element(iterable):
            found = typed_ref(iterable, names)
            return Of(Part.ELEMENT, found) if found is not None else None
        case Lookup(mapping):
            found = typed_ref(mapping, names)
            return Of(Part.VALUE, found) if found is not None else None
        case _:
            assert_never(typed)


@final
@dataclass(frozen=True, slots=True)
class Resolver:
    names: Names
    classes: Classes
    holding: OrderedSet[str]

    def _holds(self, elements: Elements) -> bool:
        return _form(elements.form, self.names) in ITERABLE_FORMS or (
            type_key(elements.form, self.names, self.classes) in self.holding
        )

    def _element(self, elements: Elements) -> FrozenList[Resolved]:
        match elements.arguments:
            case [first, *_] if self._holds(elements):
                return FrozenList((self.resolved(first),))
            case _:
                return FrozenList()

    def _value(self, elements: Elements) -> FrozenList[Resolved]:
        match elements.arguments:
            case [_, second, *_] if (
                _form(elements.form, self.names) in MAPPING_FORMS
            ):
                return FrozenList((self.resolved(second),))
            case _:
                return FrozenList()

    def resolved(self, declared: DeclaredType) -> Resolved:
        return Resolved(
            FrozenList(
                chain(
                    _type_keys(declared.members, self.names, self.classes),
                    (
                        ref
                        for source in declared.sources
                        if (ref := typed_ref(source, self.names)) is not None
                    ),
                )
            ),
            FrozenList(
                found
                for elements in declared.elements
                for found in self._element(elements)
            ),
            FrozenList(
                found
                for elements in declared.elements
                for found in self._value(elements)
            ),
        )


def declared_types(
    dispatches: Sequence[tuple[Dispatch, Names]], classes: Classes
) -> Types:
    holding = holders(dispatches, classes)
    resolvers = FrozenList(
        (each, Resolver(names, classes, holding)) for each, names in dispatches
    )
    return Types(
        FrozenOrderedDict(
            chain(
                (
                    (symbol, resolver.resolved(declared.declared))
                    for each, resolver in resolvers
                    for declared in each.declared
                    if (symbol := resolver.names.defined.get(declared.name))
                    is not None
                ),
                (
                    (variable, of_refs(ref))
                    for each, resolver in resolvers
                    for iteration in each.iterations
                    if (
                        variable := resolver.names.defined.get(
                            iteration.variable
                        )
                    )
                    is not None
                    and (ref := typed_ref(iteration.element, resolver.names))
                    is not None
                ),
            )
        ),
        FrozenOrderedDict(
            (key, resolver.resolved(alias.aliased))
            for each, resolver in resolvers
            for alias in each.aliases
            if not alias.parameters
            and (key := type_key(alias.alias, resolver.names, classes))
            is not None
        ),
        FrozenOrderedDict(
            (symbol, resolver.resolved(returned.declared))
            for each, resolver in resolvers
            for returned in each.returns
            if (symbol := resolver.names.defined.get(returned.name)) is not None
        ),
    )


def _constructed(
    found: Construction, names: Names, classes: Classes
) -> FrozenOrderedSet[str]:
    cls = classes.constructed(names.symbol_at(found.callee))
    return FrozenOrderedSet((cls,) if cls is not None else ())


def _receiver_classes(
    receiver: Typed, names: Names, types: Types, classes: Classes
) -> FrozenOrderedSet[str]:
    ref = typed_ref(receiver, names)
    if ref is None:
        return FrozenOrderedSet()
    return types.classes(of_refs(ref), classes)


def implemented(
    call: ImplicitCall, names: Names, types: Types, classes: Classes
) -> FrozenList[Target]:
    match call:
        case Construction():
            return FrozenList(
                target
                for cls in _constructed(call, names, classes)
                for dunder in CONSTRUCTION_DUNDERS
                if (target := classes.implementation(cls, dunder)) is not None
            )
        case Conversion():
            return FrozenList(
                target
                for cls in _receiver_classes(
                    call.receiver, names, types, classes
                )
                if (target := classes.rendering(cls, call.rendering))
                is not None
            )
        case _:
            assert_never(call)


def dispatched(
    member: str, receivers: OrderedSet[str], classes: Classes
) -> FrozenList[Target]:
    owner, _, descriptor = member.rpartition(CLASS_SUFFIX)
    if not owner or not descriptor:
        return FrozenList()
    return FrozenList(
        target
        for cls in receivers
        if (target := _accessed(cls, descriptor, classes)) is not None
    )


def _accessed(cls: str, descriptor: str, classes: Classes) -> Target | None:
    name = descriptor.removesuffix(METHOD_SUFFIX).removesuffix(FIELD_SUFFIX)
    spellings = (descriptor, f"{name}{FIELD_SUFFIX}", f"{name}{METHOD_SUFFIX}")
    return next(
        (
            target
            for spelling in spellings
            if (target := classes.member(cls, spelling)) is not None
        ),
        None,
    )


def _typed_edges(
    documents: Sequence[Document],
    containers: Mapping[str, Container],
    classes: Classes,
) -> FrozenList[Edge]:
    found = FrozenList(
        (container, names_of(doc))
        for doc in documents
        if (container := containers.get(doc.relative_path)) is not None
    )
    types = declared_types(
        FrozenList(
            (container.snapshot.dispatch, names) for container, names in found
        ),
        classes,
    )
    return FrozenList(
        chain.from_iterable(
            _document_typed_edges(container, names, types, classes)
            for container, names in found
        )
    )


def _document_typed_edges(
    container: Container, names: Names, types: Types, classes: Classes
) -> FrozenList[Edge]:
    implicit = (
        (call.at, target)
        for call in container.snapshot.implicit
        for target in implemented(call, names, types, classes)
    )
    accesses = (
        (access.member.start, target)
        for access in container.snapshot.dispatch.accesses
        for target in dispatched(
            names.symbol_at(access.member),
            types.classes_of(names.symbol_at(access.receiver), classes),
            classes,
        )
    )
    return FrozenList(
        Edge(owner, target.id, kind_for_target(target.symbol), container.path)
        for at, target in chain(implicit, accesses)
        for owner in container.owners(at)
    )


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
    referable = Referable(defined, _aliases(documents, containers))
    edges = chain(
        _implementation_edges(_declared_implementations(documents, defined)),
        _implementation_edges(_rust_implementations(defined)),
        _reference_edges(documents, containers, referable),
        _typed_edges(documents, containers, classes),
    )
    return FrozenList(FrozenOrderedSet(edge for edge in edges if _kept(edge)))
