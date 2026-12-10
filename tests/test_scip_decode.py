from timeit import repeat

import pytest
from hypothesis import given
from hypothesis import strategies as st
from ordered.types import FrozenList

from librarian.core.scip import (
    DisplayedType,
    Document,
    Field,
    Implementation,
    LocalType,
    Occurrence,
    QualifiedType,
    TruncatedVarintError,
    UnsupportedWireError,
    decode_index,
    document,
    fields,
    indexable,
    occurrence,
)
from librarian.core.symbols import Position
from tests.scip_fixtures import (
    doc,
    field_bytes,
    field_int,
    index,
    occ,
    tag,
    varint,
)


@given(st.integers(min_value=0, max_value=(1 << 64) - 1))
def test_a_varint_field_reads_back_its_value(value: int) -> None:
    assert fields(field_int(5, value)) == FrozenList((Field(5, value),))


def test_fields_read_each_wire_type_in_order() -> None:
    data = (
        field_int(1, 300)
        + tag(2, 1)
        + b"ABCDEFGH"
        + field_bytes(3, b"xyz")
        + tag(4, 5)
        + b"WXYZ"
        + field_int(16, 7)
    )
    assert fields(data) == FrozenList((
        Field(1, 300),
        Field(2, b"ABCDEFGH"),
        Field(3, b"xyz"),
        Field(4, b"WXYZ"),
        Field(16, 7),
    ))


def test_a_varint_cut_short_is_truncated() -> None:
    with pytest.raises(TruncatedVarintError, match=r"^truncated varint$"):
        _ = fields(tag(1, 0) + b"\x80")


@pytest.mark.parametrize("wire", [3, 4, 6, 7])
def test_an_unknown_wire_type_is_unsupported(wire: int) -> None:
    with pytest.raises(
        UnsupportedWireError, match=rf"^unsupported wire type {wire}$"
    ):
        _ = fields(tag(1, wire))


def test_an_empty_occurrence_has_no_symbol_roles_or_range() -> None:
    assert occurrence(b"") == Occurrence("", 0, Position(1, 0), Position(1, 0))


def test_the_last_symbol_and_roles_win() -> None:
    data = (
        field_bytes(2, b"first")
        + field_bytes(2, b"last")
        + field_int(3, 1)
        + field_int(3, 6)
    )
    found = occurrence(data)
    assert (found.symbol, found.roles) == ("last", 6)
    assert not found.is_definition
    assert found.is_import


def test_roles_mark_a_definition_apart_from_an_import() -> None:
    found = occurrence(field_int(3, 1))
    assert found.is_definition
    assert not found.is_import


def test_a_legacy_packed_range_on_one_line() -> None:
    found = occurrence(field_bytes(1, varint(4) + varint(2) + varint(9)))
    assert (found.start, found.end) == (Position(5, 2), Position(5, 9))


def test_a_legacy_packed_range_over_lines() -> None:
    data = field_bytes(1, varint(4) + varint(2) + varint(6) + varint(1))
    found = occurrence(data)
    assert (found.start, found.end) == (Position(5, 2), Position(7, 1))


def test_a_legacy_range_of_loose_ints() -> None:
    data = field_int(1, 4) + field_int(1, 2) + field_int(1, 9)
    found = occurrence(data)
    assert (found.start, found.end) == (Position(5, 2), Position(5, 9))


def test_a_legacy_range_joins_packed_then_loose_values() -> None:
    data = field_bytes(1, varint(4) + varint(2)) + field_int(1, 9)
    found = occurrence(data)
    assert (found.start, found.end) == (Position(5, 2), Position(5, 9))


def test_a_legacy_range_reads_negative_int32() -> None:
    data = field_bytes(1, varint(4) + varint(2) + varint(-1))
    assert occurrence(data).end == Position(5, -1)


def test_loose_range_ints_are_int32() -> None:
    data = field_int(1, 4) + field_int(1, 2) + field_int(1, (1 << 32) + 9)
    assert occurrence(data).end == Position(5, 9)


def test_a_range_of_the_wrong_length_is_the_file_start() -> None:
    found = occurrence(field_bytes(1, varint(4) + varint(2)))
    assert (found.start, found.end) == (Position(1, 0), Position(1, 0))


def single_line(line: int, start: int, end: int) -> bytes:
    return field_bytes(
        8, field_int(1, line) + field_int(2, start) + field_int(3, end)
    )


def multi_line(line: int, start: int, end_line: int, end: int) -> bytes:
    return field_bytes(
        9,
        field_int(1, line)
        + field_int(2, start)
        + field_int(3, end_line)
        + field_int(4, end),
    )


def test_a_typed_single_line_range() -> None:
    found = occurrence(single_line(4, 2, 9))
    assert (found.start, found.end) == (Position(5, 2), Position(5, 9))


def test_a_typed_single_line_range_reads_fields_by_number() -> None:
    data = field_bytes(
        8, field_int(3, 9) + field_int(2, 2) + field_int(1, 4) + field_int(4, 1)
    )
    found = occurrence(data)
    assert (found.start, found.end) == (Position(5, 2), Position(5, 9))


def test_a_typed_range_defaults_missing_fields_to_zero() -> None:
    found = occurrence(field_bytes(8, field_int(3, 9)))
    assert (found.start, found.end) == (Position(1, 0), Position(1, 9))


def test_a_typed_multi_line_range() -> None:
    found = occurrence(multi_line(4, 2, 6, 1))
    assert (found.start, found.end) == (Position(5, 2), Position(7, 1))


def test_a_typed_multi_line_range_wins_over_single_and_legacy() -> None:
    data = (
        multi_line(4, 2, 6, 1)
        + single_line(10, 0, 3)
        + field_bytes(1, varint(20) + varint(0) + varint(1))
    )
    found = occurrence(data)
    assert (found.start, found.end) == (Position(5, 2), Position(7, 1))


def test_a_typed_single_line_range_wins_over_legacy() -> None:
    data = single_line(4, 2, 9) + field_bytes(
        1, varint(20) + varint(0) + varint(1)
    )
    found = occurrence(data)
    assert (found.start, found.end) == (Position(5, 2), Position(5, 9))


def test_the_last_typed_range_wins() -> None:
    found = occurrence(single_line(1, 1, 1) + single_line(4, 2, 9))
    assert (found.start, found.end) == (Position(5, 2), Position(5, 9))
    found = occurrence(multi_line(1, 1, 1, 1) + multi_line(4, 2, 6, 1))
    assert (found.start, found.end) == (Position(5, 2), Position(7, 1))


def relationship(symbol: bytes | None, implementation: int | None) -> bytes:
    return (field_bytes(1, symbol) if symbol is not None else b"") + (
        field_int(3, implementation) if implementation is not None else b""
    )


def info(symbol: bytes, *relationships: bytes) -> bytes:
    return field_bytes(1, symbol) + b"".join(
        field_bytes(4, found) for found in relationships
    )


def test_a_document_reads_path_occurrences_and_implementations() -> None:
    data = (
        field_bytes(1, b"old.py")
        + field_bytes(1, b"a.py")
        + field_bytes(2, field_bytes(2, b"x"))
        + field_bytes(2, field_bytes(2, b"y"))
        + field_bytes(
            3,
            info(
                b"impl",
                relationship(b"base", 1),
                relationship(b"ref", 0),
                relationship(b"loose", None),
                relationship(None, 1),
                relationship(b"other", 1),
            ),
        )
        + field_bytes(3, info(b"second", relationship(b"third", 1)))
    )
    empty = Position(1, 0)
    assert document(data) == Document(
        "a.py",
        FrozenList((
            Occurrence("x", 0, empty, empty),
            Occurrence("y", 0, empty, empty),
        )),
        FrozenList((
            Implementation("impl", "base"),
            Implementation("impl", "other"),
            Implementation("second", "third"),
        )),
        FrozenList(),
    )


def test_an_implementation_of_an_empty_symbol_is_kept() -> None:
    data = field_bytes(3, info(b"impl", relationship(b"", 1)))
    assert document(data).implementations == FrozenList((
        Implementation("impl", ""),
    ))


def documented(symbol: bytes, documentation: bytes) -> bytes:
    return field_bytes(
        3, field_bytes(1, symbol) + field_bytes(3, documentation)
    )


def test_a_document_reads_the_type_scip_gives_a_local() -> None:
    data = (
        documented(b"local 0", b"```python\nsrc.pkg.Plain\n```")
        + documented(b"local 1", b"```python\n(variable) each: Plain\n```")
        + documented(b"py a/f().", b"```python\nsrc.pkg.Plain\n```")
        + field_bytes(3, field_bytes(1, b"local 2"))
        + documented(
            b"local 3", b"```python\n(variable) each: list[Plain]\n```"
        )
        + documented(b"local 4", b"```python\n(constant) EACH: Plain\n```")
        + documented(b"local 5", b"```python\nsrc.pkg.Site = adapt(1)\n```")
    )
    assert document(data).local_types == FrozenList((
        LocalType("local 0", QualifiedType("src.pkg.Plain")),
        LocalType("local 1", DisplayedType("Plain")),
        LocalType("local 4", DisplayedType("Plain")),
        LocalType("local 5", QualifiedType("src.pkg.Site")),
    ))


def test_an_index_reads_only_its_documents() -> None:
    data = (
        field_bytes(1, field_bytes(1, b"meta.py"))
        + field_bytes(2, field_bytes(1, b"a.py"))
        + field_bytes(3, field_bytes(1, b"external.py"))
        + field_bytes(2, field_bytes(1, b"b.rs"))
    )
    assert [found.relative_path for found in decode_index(data)] == [
        "a.py",
        "b.rs",
    ]


def test_indexable_keeps_documents_in_known_languages() -> None:
    documents = tuple(
        Document(path, FrozenList(), FrozenList(), FrozenList())
        for path in ("a.py", "notes.txt", "b.rs")
    )
    assert indexable(documents) == FrozenList(("a.py", "b.rs"))


def _many_documents(count: int) -> bytes:
    return index(
        *(
            doc(f"m{number}.py", occ("py . s m/f().", (number, 0, 1)))
            for number in range(count)
        )
    )


def _decode_seconds(data: bytes) -> float:
    return min(repeat(lambda: decode_index(data), number=1, repeat=3))


def test_decoding_time_grows_linearly_with_index_size() -> None:
    small = _decode_seconds(_many_documents(1000))
    large = _decode_seconds(_many_documents(8000))
    assert large < 16 * small
