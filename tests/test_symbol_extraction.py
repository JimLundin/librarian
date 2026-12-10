from hashlib import sha256
from typing import Final

from ordered.types import FrozenList, FrozenOrderedSet

from librarian.core.digests import Digest
from librarian.core.names import references
from librarian.core.symbols import (
    Name,
    Position,
    QualName,
    Span,
    Symbol,
    SymbolId,
    SymbolKind,
    extract,
    import_lines,
    parse_symbol_id,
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
    RS_PATH, QualName(FrozenList((Name("impl X for [a::B]"),)))
)


def digest(data: bytes) -> Digest:
    return Digest(sha256(data).hexdigest()[:16])


def joined(*parts: bytes) -> Digest:
    return digest(b"\n".join(parts))


def symbol(
    qualname: str,
    kind: SymbolKind,
    parent: SymbolId | None,
    span: tuple[Position, Position, Position | None],
    hashes: tuple[Digest, Digest],
) -> Symbol:
    start, end, name_at = span
    signature, body = hashes
    return Symbol(
        id=sid(f"a.py::{qualname}"),
        kind=kind,
        parent=parent,
        span=Span(start, end),
        name_at=name_at,
        signature=signature,
        body=body,
    )


def test_python_symbols_have_exact_spans_and_hashes() -> None:
    assert FrozenList(extract(PY_PATH, PY.encode()).values()) == FrozenList((
        symbol(
            "A.m",
            SymbolKind.FUNCTION,
            sid("a.py::A"),
            (Position(13, 4), Position(14, 28), Position(13, 8)),
            (digest(b"defm(self):"), joined(b"return self.n().o(p)")),
        ),
        symbol(
            "A",
            SymbolKind.CLASS,
            None,
            (Position(8, 0), Position(14, 28), Position(9, 6)),
            (digest(b"@decoclassA(B):"), joined(b"z = 1", b"w = 2")),
        ),
        symbol(
            "f",
            SymbolKind.FUNCTION,
            None,
            (Position(17, 0), Position(17, 13), Position(17, 4)),
            (digest(b"deff():"), joined(b"pass")),
        ),
        symbol(
            "<toplevel>",
            SymbolKind.TOPLEVEL,
            None,
            (Position(1, 0), Position(20, 0), None),
            (
                Digest(""),
                joined(
                    b'"""doc"""',
                    b"import os",
                    b"from x import (\n    y,\n)",
                    b"print(f())",
                    b"handlers[0]()",
                ),
            ),
        ),
    ))


def test_unknown_language_is_one_whole_file_symbol() -> None:
    source = b"a: 1\nb: 2\n"
    found = extract(repo_path("notes.yaml"), source)
    assert FrozenList(found.values()) == FrozenList((
        Symbol(
            id=sid("notes.yaml::*"),
            kind=SymbolKind.FILE,
            parent=None,
            span=Span(Position(1, 0), Position(3, 0)),
            name_at=None,
            signature=Digest(""),
            body=digest(source),
        ),
    ))
    assert entry(found, sid("notes.yaml::*")).scope == sid("notes.yaml::")


def test_contains_includes_both_ends() -> None:
    found = symbol(
        "f",
        SymbolKind.FUNCTION,
        None,
        (Position(2, 4), Position(5, 1), None),
        (Digest(""), Digest("")),
    )
    assert found.contains(Position(2, 4))
    assert found.contains(Position(5, 1))
    assert not found.contains(Position(2, 3))
    assert not found.contains(Position(5, 2))


def test_import_lines_cover_each_import_line() -> None:
    assert import_lines(PY_PATH, PY.encode()) == FrozenOrderedSet((2, 3, 4, 5))


def test_python_references_skip_computed_callees() -> None:
    found = references(PY_PATH, PY.encode())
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
    found = extract(RS_PATH, RS.encode())
    assert FrozenOrderedSet(found) == FrozenOrderedSet((
        sid("lib.rs::Wrap.g"),
        sid("lib.rs::impl Wrap"),
        sid("lib.rs::impl Debug for Wrap"),
        RUST_SLICE_IMPL,
        sid("lib.rs::<toplevel>"),
    ))
    impl = entry(found, sid("lib.rs::impl Wrap"))
    assert impl.span == Span(Position(1, 0), Position(3, 1))


def test_a_name_may_hold_the_id_separator() -> None:
    assert RUST_SLICE_IMPL in extract(RS_PATH, RS.encode())
    assert parse_symbol_id("lib.rs::impl X for [a::B]") == RUST_SLICE_IMPL
    assert RUST_SLICE_IMPL.path == RS_PATH
    assert RUST_SLICE_IMPL.name == Name("impl X for [a::B]")


def test_trailing_attribute_is_toplevel_body() -> None:
    toplevel = entry(extract(RS_PATH, RS.encode()), sid("lib.rs::<toplevel>"))
    assert toplevel.body == joined(b"#[cfg(test)]")


def test_rust_reference_through_generic_method_call() -> None:
    found = references(RS_PATH, RS.encode())
    assert FrozenOrderedSet(found) == FrozenOrderedSet((sid("lib.rs::Wrap.g"),))
    assert entry(found, sid("lib.rs::Wrap.g")) == FrozenOrderedSet(("f",))


def test_later_declarator_spans_only_itself() -> None:
    found = extract(TS_PATH, TS.encode())
    assert FrozenOrderedSet(found) == FrozenOrderedSet((
        sid("b.ts::p"),
        sid("b.ts::q"),
        sid("b.ts::N.inner"),
        sid("b.ts::N"),
        sid("b.ts::<toplevel>"),
    ))
    assert entry(found, sid("b.ts::q")) == Symbol(
        id=sid("b.ts::q"),
        kind=SymbolKind.FUNCTION,
        parent=None,
        span=Span(Position(1, 19), Position(1, 48)),
        name_at=Position(1, 19),
        signature=digest(b"q=function()"),
        body=joined(b"{ return 2; }"),
    )
    assert entry(found, sid("b.ts::p")).span.start == Position(1, 0)


def test_namespace_statement_is_a_class_scope() -> None:
    found = extract(TS_PATH, TS.encode())
    namespace = entry(found, sid("b.ts::N"))
    assert (namespace.kind, namespace.span.start) == (
        SymbolKind.CLASS,
        Position(2, 0),
    )
    assert entry(found, sid("b.ts::N.inner")).parent == sid("b.ts::N")
