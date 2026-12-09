import hashlib
from typing import Final

from ordered.types import FrozenList, FrozenOrderedSet

from librarian.core.names import references
from librarian.core.symbols import (
    Position,
    Symbol,
    SymbolKind,
    extract,
    import_lines,
    path_of,
    simple_name,
)
from tests.support import entry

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


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()[:16]


def joined(*parts: bytes) -> str:
    return digest(b"\n".join(parts))


def symbol(
    qualname: str,
    kind: SymbolKind,
    parent: str,
    span: tuple[Position, Position, Position | None],
    hashes: tuple[str, str],
) -> Symbol:
    start, end, name_at = span
    header_hash, body_hash = hashes
    return Symbol(
        id=f"a.py::{qualname}",
        path="a.py",
        qualname=qualname,
        kind=kind,
        parent=parent,
        start=start,
        end=end,
        name_at=name_at,
        header_hash=header_hash,
        body_hash=body_hash,
    )


def test_python_symbols_have_exact_spans_and_hashes() -> None:
    assert FrozenList(extract("a.py", PY.encode()).values()) == FrozenList((
        symbol(
            "A.m",
            SymbolKind.FUNCTION,
            "a.py::A",
            (Position(13, 4), Position(14, 28), Position(13, 8)),
            (digest(b"defm(self):"), joined(b"return self.n().o(p)")),
        ),
        symbol(
            "A",
            SymbolKind.CLASS,
            "a.py::",
            (Position(8, 0), Position(14, 28), Position(9, 6)),
            (digest(b"@decoclassA(B):"), joined(b"z = 1", b"w = 2")),
        ),
        symbol(
            "f",
            SymbolKind.FUNCTION,
            "a.py::",
            (Position(17, 0), Position(17, 13), Position(17, 4)),
            (digest(b"deff():"), joined(b"pass")),
        ),
        symbol(
            "<toplevel>",
            SymbolKind.TOPLEVEL,
            "a.py::",
            (Position(1, 0), Position(20, 0), None),
            (
                "",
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
    assert FrozenList(extract("notes.yaml", source).values()) == FrozenList((
        Symbol(
            id="notes.yaml::*",
            path="notes.yaml",
            qualname="*",
            kind=SymbolKind.FILE,
            parent="notes.yaml::",
            start=Position(1, 0),
            end=Position(3, 0),
            name_at=None,
            header_hash="",
            body_hash=digest(source),
        ),
    ))


def test_contains_includes_both_ends() -> None:
    found = symbol(
        "f",
        SymbolKind.FUNCTION,
        "a.py::",
        (Position(2, 4), Position(5, 1), None),
        ("", ""),
    )
    assert found.contains(Position(2, 4))
    assert found.contains(Position(5, 1))
    assert not found.contains(Position(2, 3))
    assert not found.contains(Position(5, 2))


def test_import_lines_cover_each_import_line() -> None:
    assert import_lines("a.py", PY.encode()) == FrozenOrderedSet((2, 3, 4, 5))


def test_python_references_skip_computed_callees() -> None:
    found = references("a.py", PY.encode())
    assert FrozenOrderedSet(found) == FrozenOrderedSet((
        "a.py::A.m",
        "a.py::<toplevel>",
    ))
    assert entry(found, "a.py::A.m") == FrozenOrderedSet(("o", "n"))
    assert entry(found, "a.py::<toplevel>") == FrozenOrderedSet(("print", "f"))


def test_rust_impl_names_unwrap_generic_reference_and_scoped_types() -> None:
    found = extract("lib.rs", RS.encode())
    assert FrozenOrderedSet(found) == FrozenOrderedSet((
        "lib.rs::Wrap.g",
        "lib.rs::impl Wrap",
        "lib.rs::impl Debug for Wrap",
        "lib.rs::impl X for [a::B]",
        "lib.rs::<toplevel>",
    ))
    impl = entry(found, "lib.rs::impl Wrap")
    assert (impl.start, impl.end) == (Position(1, 0), Position(3, 1))


def test_ids_split_at_the_first_separator() -> None:
    sid = "lib.rs::impl X for [a::B]"
    assert sid in extract("lib.rs", RS.encode())
    assert path_of(sid) == "lib.rs"
    assert simple_name(sid) == "impl X for [a::B]"


def test_trailing_attribute_is_toplevel_body() -> None:
    toplevel = entry(extract("lib.rs", RS.encode()), "lib.rs::<toplevel>")
    assert toplevel.body_hash == joined(b"#[cfg(test)]")


def test_rust_reference_through_generic_method_call() -> None:
    found = references("lib.rs", RS.encode())
    assert FrozenOrderedSet(found) == FrozenOrderedSet(("lib.rs::Wrap.g",))
    assert entry(found, "lib.rs::Wrap.g") == FrozenOrderedSet(("f",))


def test_later_declarator_spans_only_itself() -> None:
    found = extract("b.ts", TS.encode())
    assert FrozenOrderedSet(found) == FrozenOrderedSet((
        "b.ts::p",
        "b.ts::q",
        "b.ts::N.inner",
        "b.ts::N",
        "b.ts::<toplevel>",
    ))
    assert entry(found, "b.ts::q") == Symbol(
        id="b.ts::q",
        path="b.ts",
        qualname="q",
        kind=SymbolKind.FUNCTION,
        parent="b.ts::",
        start=Position(1, 19),
        end=Position(1, 48),
        name_at=Position(1, 19),
        header_hash=digest(b"q=function()"),
        body_hash=joined(b"{ return 2; }"),
    )
    assert entry(found, "b.ts::p").start == Position(1, 0)


def test_namespace_statement_is_a_class_scope() -> None:
    found = extract("b.ts", TS.encode())
    namespace = entry(found, "b.ts::N")
    assert (namespace.kind, namespace.start) == (
        SymbolKind.CLASS,
        Position(2, 0),
    )
    assert entry(found, "b.ts::N.inner").parent == "b.ts::N"
