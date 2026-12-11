from hashlib import sha256
from typing import Final

import pytest
from standards_runtime.collections import FrozenList, FrozenOrderedSet

from librarian.core.digests import Digest
from librarian.core.names import references
from librarian.core.symbols import (
    Class,
    File,
    Function,
    Name,
    Position,
    QualName,
    Span,
    SymbolId,
    TopLevel,
    extract,
    import_lines,
    innermost,
    parse_symbol_id,
    scope_of,
)
from tests.support import entry, repo_path
from tests.support import symbol as sid

PY: Final = '''\
"""doc"""
import os
from x import (
    y,
)


@deco
class A(B):
    z = 1
    w = 2

    def m(self):
        return self.n().o(p)


def f(): pass
print(f())
handlers[0]()
'''

RS: Final = """\
impl<T> Wrap<T> {
    fn g(&self) { x.f::<u8>(); }
}
impl fmt::Debug for &a::Wrap {}
impl X for [a::B] {}
#[cfg(test)]
"""

TS: Final = """\
const p = () => 1, q = function () { return 2; };
namespace N {
  function inner() {}
}
"""


PY_PATH: Final = repo_path("a.py")
RS_PATH: Final = repo_path("lib.rs")
TS_PATH: Final = repo_path("b.ts")
RUST_SLICE_IMPL: Final = SymbolId(
    path=RS_PATH,
    qualname=QualName(parts=FrozenList((Name("impl X for [a::B]"),))),
)


def digest(data: bytes) -> Digest:
    return Digest(sha256(data).hexdigest()[:16])


def joined(*parts: bytes) -> Digest:
    return digest(b"\n".join(parts))


def function(
    qualname: str,
    parent: SymbolId | None,
    span: tuple[Position, Position, Position],
    hashes: tuple[Digest, Digest],
) -> Function:
    start, end, name_at = span
    signature, body = hashes
    return Function(
        id=sid(f"a.py::{qualname}"),
        parent=parent,
        span=Span(start=start, end=end),
        name_at=name_at,
        signature=signature,
        body=body,
    )


def test_python_symbols_have_exact_spans_and_hashes() -> None:
    assert FrozenList(
        extract(PY_PATH, source=PY.encode()).values()
    ) == FrozenList((
        function(
            "A.m",
            sid("a.py::A"),
            (
                Position(line=13, column=4),
                Position(line=14, column=28),
                Position(line=13, column=8),
            ),
            (digest(b"defm(self):"), joined(b"return self.n().o(p)")),
        ),
        Class(
            id=sid("a.py::A"),
            parent=None,
            span=Span(
                start=Position(line=8, column=0),
                end=Position(line=14, column=28),
            ),
            name_at=Position(line=9, column=6),
            signature=digest(b"@decoclassA(B):"),
            body=joined(b"z = 1", b"w = 2"),
        ),
        function(
            "f",
            None,
            (
                Position(line=17, column=0),
                Position(line=17, column=13),
                Position(line=17, column=4),
            ),
            (digest(b"deff():"), joined(b"pass")),
        ),
        TopLevel(
            path=PY_PATH,
            span=Span(
                start=Position(line=1, column=0),
                end=Position(line=20, column=0),
            ),
            body=joined(
                b'"""doc"""',
                b"import os",
                b"from x import (\n    y,\n)",
                b"print(f())",
                b"handlers[0]()",
            ),
        ),
    ))


def test_unknown_language_is_one_whole_file_symbol() -> None:
    source = b"a: 1\nb: 2\n"
    found = extract(repo_path("notes.yaml"), source=source)
    assert FrozenList(found.values()) == FrozenList((
        File(path=repo_path("notes.yaml"), content=digest(source)),
    ))
    assert scope_of(entry(found, sid("notes.yaml::*"))) == sid("notes.yaml::")


def test_a_declaration_contains_both_ends() -> None:
    found = function(
        "f",
        None,
        (
            Position(line=2, column=4),
            Position(line=5, column=1),
            Position(line=2, column=8),
        ),
        (Digest(""), Digest("")),
    )
    assert innermost((found,), position=Position(line=2, column=4)) == found
    assert innermost((found,), position=Position(line=5, column=1)) == found
    assert innermost((found,), position=Position(line=2, column=3)) is None
    assert innermost((found,), position=Position(line=5, column=2)) is None


def test_import_lines_cover_each_import_line() -> None:
    assert import_lines(PY_PATH, source=PY.encode()) == FrozenOrderedSet((
        2,
        3,
        4,
        5,
    ))


def test_python_references_skip_computed_callees() -> None:
    found = references(PY_PATH, source=PY.encode())
    assert FrozenOrderedSet(found) == FrozenOrderedSet((
        sid("a.py::A.m"),
        sid("a.py::<toplevel>"),
    ))
    assert entry(found, sid("a.py::A.m")) == FrozenOrderedSet(("o", "n"))
    assert entry(found, sid("a.py::<toplevel>")) == FrozenOrderedSet((
        "print",
        "f",
    ))


def test_rust_impl_names_unwrap_generic_reference_and_scoped_types() -> None:
    found = extract(RS_PATH, source=RS.encode())
    assert FrozenOrderedSet(found) == FrozenOrderedSet((
        sid("lib.rs::Wrap.g"),
        sid("lib.rs::impl Wrap"),
        sid("lib.rs::impl Debug for Wrap"),
        RUST_SLICE_IMPL,
        sid("lib.rs::<toplevel>"),
    ))
    match entry(found, sid("lib.rs::impl Wrap")):
        case Class(span=span, name_at=name_at):
            assert (span, name_at) == (
                Span(
                    start=Position(line=1, column=0),
                    end=Position(line=3, column=1),
                ),
                Position(line=1, column=0),
            )
        case other:
            pytest.fail(f"impl Wrap is not a class: {other}")


def test_a_name_may_hold_the_id_separator() -> None:
    assert RUST_SLICE_IMPL in extract(RS_PATH, source=RS.encode())
    assert parse_symbol_id("lib.rs::impl X for [a::B]") == RUST_SLICE_IMPL
    assert RUST_SLICE_IMPL.path == RS_PATH
    assert RUST_SLICE_IMPL.name == Name("impl X for [a::B]")


def test_trailing_attribute_is_toplevel_body() -> None:
    toplevel = entry(
        extract(RS_PATH, source=RS.encode()), sid("lib.rs::<toplevel>")
    )
    assert toplevel == TopLevel(
        path=RS_PATH,
        span=Span(
            start=Position(line=1, column=0), end=Position(line=7, column=0)
        ),
        body=joined(b"#[cfg(test)]"),
    )


def test_rust_reference_through_generic_method_call() -> None:
    found = references(RS_PATH, source=RS.encode())
    assert FrozenOrderedSet(found) == FrozenOrderedSet((sid("lib.rs::Wrap.g"),))
    assert entry(found, sid("lib.rs::Wrap.g")) == FrozenOrderedSet(("f",))


def test_later_declarator_spans_only_itself() -> None:
    found = extract(TS_PATH, source=TS.encode())
    assert FrozenOrderedSet(found) == FrozenOrderedSet((
        sid("b.ts::p"),
        sid("b.ts::q"),
        sid("b.ts::N.inner"),
        sid("b.ts::N"),
        sid("b.ts::<toplevel>"),
    ))
    assert entry(found, sid("b.ts::q")) == Function(
        id=sid("b.ts::q"),
        parent=None,
        span=Span(
            start=Position(line=1, column=19), end=Position(line=1, column=48)
        ),
        name_at=Position(line=1, column=19),
        signature=digest(b"q=function()"),
        body=joined(b"{ return 2; }"),
    )
    match entry(found, sid("b.ts::p")):
        case Function(span=span):
            assert span.start == Position(line=1, column=0)
        case other:
            pytest.fail(f"b.ts::p is not a function: {other}")


def test_namespace_statement_is_a_class_scope() -> None:
    found = extract(TS_PATH, source=TS.encode())
    match entry(found, sid("b.ts::N")), entry(found, sid("b.ts::N.inner")):
        case Class(span=span), Function(parent=parent):
            assert (span.start, parent) == (
                Position(line=2, column=0),
                sid("b.ts::N"),
            )
        case other:
            pytest.fail(f"b.ts::N is not a class holding a function: {other}")
