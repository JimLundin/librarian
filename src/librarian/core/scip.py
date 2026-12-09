import hashlib
import re
from dataclasses import dataclass
from enum import IntEnum
from itertools import chain, starmap
from typing import Final, final
lazy from collections.abc import Mapping, Sequence

from ordered.types import FrozenList, FrozenOrderedDict, FrozenOrderedSet

from librarian.core.edges import Edge, EdgeKind, kind_for_target
from librarian.core.grouping import group
from librarian.core.languages import spec_for
from librarian.core.symbols import (
    TOPLEVEL,
    Position,
    Symbol,
    SymbolKind,
    declarations,
    extract,
    import_lines,
    innermost,
    path_of,
    symbol_id,
)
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
INFO_RELATIONSHIPS: Final = 4
RELATIONSHIP_SYMBOL: Final = 1
RELATIONSHIP_IS_IMPLEMENTATION: Final = 3
LOCAL: Final = "local "
MODULE_SUFFIXES: Final = ("/", "/__init__:")

RUST_TRAIT_IMPL: Final = re.compile(
    r"impl#\[[^\]]*\]\[([^\]]+)\]([^/#\[\]().]+)\(\)\.$"
)
METHOD: Final = re.compile(r"(?:^|[/ ])([^/# ]+)#([^/#().]+)\(\)\.$")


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
    path: str
    hash: str
    symbols: Listed[Symbol]
    imports: Listed[int]


@final
@dataclass(frozen=True, slots=True)
class IndexMeta:
    commit: str | None
    files: Listed[Snapshot]
    commands: Listed[str]

    def snapshots(self) -> FrozenOrderedDict[str, Snapshot]:
        return FrozenOrderedDict((snap.path, snap) for snap in self.files)


@final
@dataclass(frozen=True, slots=True)
class SymbolHashes:
    id: str
    header_hash: str
    body_hash: str


@final
@dataclass(frozen=True, slots=True)
class Target:
    id: str
    kind: SymbolKind
    own: bool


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


def snapshot(path: str, source: bytes) -> Snapshot:
    return Snapshot(
        path,
        content_hash(source),
        FrozenList(extract(path, source).values()),
        FrozenList(import_lines(path, source)),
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
        FrozenList(starmap(snapshot, sources.items())),
        FrozenList(commands),
    )


def symbol_hashes(symbols: Sequence[Symbol]) -> FrozenList[SymbolHashes]:
    return FrozenList(
        SymbolHashes(symbol.id, symbol.header_hash, symbol.body_hash)
        for symbol in symbols
    )


def indexed_hashes(meta: IndexMeta) -> FrozenList[SymbolHashes]:
    return symbol_hashes(
        FrozenList(chain.from_iterable(snap.symbols for snap in meta.files))
    )


def exact_symbols(
    symbols: Sequence[SymbolHashes], indexed: Sequence[SymbolHashes]
) -> FrozenList[str]:
    known = FrozenOrderedSet(indexed)
    return FrozenList(symbol.id for symbol in symbols if symbol in known)


def _containers(
    documents: Sequence[Document], snapshots: Mapping[str, Snapshot]
) -> FrozenOrderedDict[str, FrozenList[Symbol]]:
    return FrozenOrderedDict(
        (doc.relative_path, declarations(snap.symbols))
        for doc in documents
        if spec_for(doc.relative_path) is not None
        and (snap := snapshots.get(doc.relative_path)) is not None
    )


def _definition_target(
    path: str, found: Occurrence, containers: Sequence[Symbol]
) -> Target:
    empty = found.start == found.end
    owner = None if empty else innermost(containers, found.start)
    if owner is None:
        return Target(symbol_id(path, TOPLEVEL), SymbolKind.TOPLEVEL, empty)
    return Target(owner.id, owner.kind, owner.name_at == found.start)


def _is_named_definition(found: Occurrence) -> bool:
    return (
        found.is_definition
        and bool(found.symbol)
        and not found.symbol.startswith(LOCAL)
    )


def _defined(
    documents: Sequence[Document], containers: Mapping[str, FrozenList[Symbol]]
) -> FrozenOrderedDict[str, Target]:
    return FrozenOrderedDict(
        (found.symbol, _definition_target(doc.relative_path, found, symbols))
        for doc in documents
        if (symbols := containers.get(doc.relative_path)) is not None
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
            path_of(implementer.id),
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
    containers: Mapping[str, FrozenList[Symbol]],
    defined: Mapping[str, Target],
    snapshots: Mapping[str, Snapshot],
) -> FrozenList[Edge]:
    return FrozenList(
        Edge(
            owner.id if owner else symbol_id(doc.relative_path, TOPLEVEL),
            target.id,
            _reference_kind(found, target, snap.imports),
            doc.relative_path,
        )
        for doc in documents
        if (symbols := containers.get(doc.relative_path)) is not None
        and (snap := snapshots.get(doc.relative_path)) is not None
        for found in doc.occurrences
        if not found.is_definition
        and (target := defined.get(found.symbol)) is not None
        for owner in (innermost(symbols, found.start),)
    )


def _kept(edge: Edge) -> bool:
    return edge.src != edge.dst and not edge.dst.startswith(edge.src + ".")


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
    snapshots = meta.snapshots()
    containers = _containers(documents, snapshots)
    defined = _defined(documents, containers)
    edges = chain(
        _implementation_edges(_declared_implementations(documents, defined)),
        _implementation_edges(_rust_implementations(defined)),
        _reference_edges(documents, containers, defined, snapshots),
    )
    return FrozenList(FrozenOrderedSet(edge for edge in edges if _kept(edge)))
