import shutil
import subprocess
from pathlib import Path

import pytest

from librarian.graph import NameGraph, build_index, index_path, load_graph
from librarian.scip import ScipGraph, decode_index, write_meta

from conftest import BILLING

# ---------------------------------------------------------------------------
# A tiny protobuf encoder, enough to write scip.Index fixtures by hand
# ---------------------------------------------------------------------------


def _varint(n: int) -> bytes:
    n &= (1 << 64) - 1
    out = bytearray()
    while True:
        b = n & 0x7F
        n >>= 7
        out.append(b | (0x80 if n else 0))
        if not n:
            return bytes(out)


def _tag(num: int, wt: int) -> bytes:
    return _varint(num << 3 | wt)


def _bytes(num: int, data: bytes) -> bytes:
    return _tag(num, 2) + _varint(len(data)) + data


def _int(num: int, v: int) -> bytes:
    return _tag(num, 0) + _varint(v)


def occ(
    symbol: str,
    line: int,
    start: int,
    end: int,
    definition: bool = False,
    typed: bool = False,
) -> bytes:
    if typed:  # new-style SingleLineRange (field 8)
        rng = _bytes(8, _int(1, line) + _int(2, start) + _int(3, end))
    else:  # legacy packed repeated int32 (field 1)
        rng = _bytes(1, _varint(line) + _varint(start) + _varint(end))
    roles = _int(3, 1) if definition else b""
    return rng + _bytes(2, symbol.encode()) + roles


def doc(path: str, *occurrences: bytes) -> bytes:
    return _bytes(
        2,
        _bytes(1, path.encode()) + b"".join(_bytes(2, o) for o in occurrences),
    )


def index(*docs: bytes) -> bytes:
    return _bytes(1, b"") + b"".join(docs)  # empty Metadata, then documents


# Line numbers below are 0-based, into conftest.BILLING:
#   5: def total(items):           14: def amount(self):
#   9: class Invoice:              15:     return total(self.items)
#  17: @property                   18: def vat(self):
#  19:     return self.amount() * RATE
TOTAL, INVOICE, AMOUNT = (
    "py . shop billing/total().",
    "py . shop billing/Invoice#",
    "py . shop billing/Invoice#amount().",
)
CALLER = """\
from billing import total as t


def report(inv):
    return t(inv.items)


def total(x):  # same name, different symbol: names would confuse these
    return x
"""


def billing_index(typed: bool = False) -> bytes:
    return index(
        doc(
            "billing.py",
            occ(TOTAL, 5, 4, 9, definition=True, typed=typed),
            occ(INVOICE, 9, 6, 13, definition=True, typed=typed),
            occ(AMOUNT, 14, 8, 14, definition=True, typed=typed),
            occ(TOTAL, 15, 15, 20, typed=typed),
            occ(AMOUNT, 19, 20, 26, typed=typed),
            occ("local 0", 6, 15, 16, typed=typed),
        ),
        doc(
            "caller.py",
            occ(TOTAL, 0, 21, 26, typed=typed),
            occ(TOTAL, 4, 11, 12, typed=typed),
            occ(
                "py . shop caller/total().",
                7,
                4,
                9,
                definition=True,
                typed=typed,
            ),
        ),
    )


@pytest.mark.parametrize("typed", [False, True])
def test_decoder_reads_both_range_encodings(typed):
    docs = decode_index(billing_index(typed))
    assert [d.relative_path for d in docs] == ["billing.py", "caller.py"]
    first = docs[0].occurrences[0]
    assert (
        first.symbol,
        first.is_definition,
        first.start_line,
        first.start_char,
        first.end_char,
    ) == (TOTAL, True, 5, 4, 9)
    assert not docs[0].occurrences[3].is_definition


@pytest.fixture
def scip_repo(repo: Path) -> Path:
    (repo / "caller.py").write_text(CALLER)
    subprocess.run(["git", "-C", str(repo), "add", "."], check=True)
    subprocess.run(
        ["git", "-C", str(repo), "commit", "-qm", "caller"], check=True
    )
    path = index_path(repo)
    path.write_bytes(billing_index())
    write_meta(path, repo, None)
    return repo


def test_scip_graph_is_exact(scip_repo):
    g = ScipGraph.build(scip_repo, index_path(scip_repo))
    # alias `t` resolves to billing.total; caller.total is NOT a caller of billing.total
    assert g.dependents("billing.py::total") == {
        "billing.py::Invoice.amount",
        "caller.py::report",
        "caller.py::<toplevel>",
    }
    assert g.dependents("billing.py::Invoice.amount") == {
        "billing.py::Invoice.vat"
    }
    assert g.dependencies("caller.py::report") == {"billing.py::total"}


def test_name_graph_would_have_confused_them(scip_repo):
    names = NameGraph.build(scip_repo, ["billing.py", "caller.py"])
    # aliased call `t(...)` is invisible to names, and both `total`s look alike
    assert "caller.py::report" not in names.dependents("billing.py::total")


def test_typed_edges(scip_repo):
    g = load_graph(scip_repo)
    kinds = {(e.src, e.kind) for e in g.edges_to("billing.py::total")}
    assert kinds == {
        ("billing.py::Invoice.amount", "call"),
        ("caller.py::report", "call"),
        ("caller.py::<toplevel>", "import"),  # `from billing import total as t`
    }


def test_fully_fresh_index_is_exact_everywhere(scip_repo):
    g = load_graph(scip_repo)
    assert g.file_source("billing.py") == g.file_source("caller.py") == "scip"
    st = g.stats()
    assert st["exact_symbols"] == st["symbols"]


def test_edited_file_keeps_exact_edges_for_untouched_symbols(scip_repo):
    # shift every line and add a new caller: report() itself is unchanged
    (scip_repo / "caller.py").write_text(
        "# moved\n\n" + CALLER + "\n\ndef again():\n    return total(1)\n"
    )
    g = load_graph(scip_repo)
    assert (
        g.file_source("caller.py") == "name"
    )  # not every symbol is exact any more
    assert g.is_exact("caller.py::report") and not g.is_exact(
        "caller.py::again"
    )
    edges = {e.src: e.source for e in g.edges_to("billing.py::total")}
    assert (
        edges["caller.py::report"] == "scip"
    )  # alias call, only SCIP can see it: kept
    assert edges["caller.py::again"] == "name"  # new code, matched by name


def test_edited_body_drops_its_scip_edges(scip_repo):
    (scip_repo / "caller.py").write_text(
        CALLER.replace("return t(inv.items)", "return 0")
    )
    g = load_graph(scip_repo)
    assert not g.is_exact("caller.py::report")
    assert "caller.py::report" not in g.dependents("billing.py::total")


def test_edited_definition_file_still_maps_through_snapshot(scip_repo):
    (scip_repo / "billing.py").write_text(
        "\n\n" + BILLING
    )  # line numbers shift
    g = load_graph(scip_repo)
    assert {"billing.py::Invoice.amount", "caller.py::report"} <= g.dependents(
        "billing.py::total"
    )


def test_no_index_means_names(repo):
    g = load_graph(repo)
    assert g.stats()["scip_edges"] == 0
    assert {e.source for e in g.edges_to("billing.py::total")} == {"name"}
    assert "billing.py::Invoice.amount" in g.dependents("billing.py::total")


@pytest.mark.skipif(
    shutil.which("scip-python") is None, reason="scip-python not installed"
)
def test_real_scip_python_end_to_end(scip_repo):
    index_path(scip_repo).unlink()
    build_index(scip_repo)
    g = load_graph(scip_repo)
    assert g.stats()["exact_symbols"] == g.stats()["symbols"]
    assert {"billing.py::Invoice.amount", "caller.py::report"} <= g.dependents(
        "billing.py::total"
    )
    assert "caller.py::total" not in g.dependents("billing.py::total")


def test_empty_range_definition_is_the_module(scip_repo):
    # a module symbol "defined" at 0:0-0:0 must not be pinned on the first declaration
    path = index_path(scip_repo)
    first_decl_at_origin = "def total(items):\n    return items\n"
    (scip_repo / "mod.py").write_text(first_decl_at_origin)
    path.write_bytes(
        index(
            doc(
                "mod.py",
                occ("py . mod/", 0, 0, 0, definition=True),
                occ("py . mod/total().", 0, 4, 9, definition=True),
            ),
            doc("caller.py", occ("py . mod/", 0, 5, 12)),
        )
    )
    write_meta(path, scip_repo, None)
    g = ScipGraph.build(scip_repo, path)
    assert g.dependents("mod.py::total") == set()
    assert g.dependents("mod.py::<toplevel>") == {"caller.py::<toplevel>"}


@pytest.mark.skipif(
    shutil.which("scip-typescript") is None,
    reason="scip-typescript not installed",
)
def test_real_scip_typescript_end_to_end(repo):
    (repo / "tsconfig.json").write_text(
        '{"compilerOptions": {"target": "es2020"}, "include": ["src"]}'
    )
    (repo / "src").mkdir()
    (repo / "src/billing.ts").write_text(
        "export interface Item { price: number }\n\n"
        "export function total(items: Item[]): number {\n  return items.length;\n}\n"
    )
    (repo / "src/report.ts").write_text(
        'import { total as t } from "./billing";\n\n'
        "export const summary = (): number => {\n  return t([]);\n};\n\n"
        "export function total(x: number): number {\n  return x;\n}\n"
    )
    build_index(repo, "scip-typescript index --output {output}")
    g = load_graph(
        repo
    )  # TS-only index: billing.py (Python) falls back to names
    assert (
        g.file_source("billing.py") == "name"
        and g.file_source("src/billing.ts") == "scip"
    )
    assert "src/report.ts::summary" in g.dependents("src/billing.ts::total")
    assert "src/report.ts::<toplevel>" not in g.dependents(
        "src/billing.ts::Item"
    )


@pytest.mark.skipif(
    shutil.which("scip-typescript") is None
    or shutil.which("scip-python") is None,
    reason="needs scip-python and scip-typescript",
)
def test_polyglot_repo_merges_indexes(repo):
    (repo / "tsconfig.json").write_text(
        '{"compilerOptions": {"target": "es2020"}, "include": ["src"]}'
    )
    (repo / "src").mkdir()
    (repo / "src/billing.ts").write_text(
        "export function total(n: number): number {\n  return n;\n}\n"
    )
    (repo / "src/report.ts").write_text(
        'import { total } from "./billing";\n\nexport function report(): number {\n  return total(1);\n}\n'
    )
    import subprocess

    subprocess.run(
        ["git", "-C", str(repo), "add", "."], check=True
    )  # detection reads tracked files
    build_index(repo)  # auto-detects both languages
    g = load_graph(repo)
    assert (
        g.stats()["exact_symbols"] == g.stats()["symbols"]
    )  # every file covered: exact
    assert g.dependents("src/billing.ts::total") == {
        "src/report.ts::report",
        "src/report.ts::<toplevel>",
    }
    assert g.dependents("billing.py::total") == {
        "billing.py::Invoice.amount"
    }  # TS total is not confused


# ---------------------------------------------------------------------------
# Implementations: trait impls, `implements`, overrides
# ---------------------------------------------------------------------------

IMPL_SRC = """\
class Priced:
    def price(self):
        raise NotImplementedError


class Book(Priced):
    def price(self):
        return 1
"""


def symbol_info(symbol: str, implements: str) -> bytes:
    relationship = _bytes(1, implements.encode()) + _int(
        3, 1
    )  # is_implementation
    return _bytes(1, symbol.encode()) + _bytes(4, relationship)


def test_is_implementation_relationship_links_impl_to_contract(repo):
    (repo / "impl.py").write_text(IMPL_SRC)
    base, override = "py . impl/Priced#price().", "py . impl/Book#price()."
    path = index_path(repo)
    occurrences = (
        occ("py . impl/Priced#", 0, 6, 12, definition=True),
        occ(base, 1, 8, 13, definition=True),
        occ("py . impl/Book#", 5, 6, 10, definition=True),
        occ(override, 6, 8, 13, definition=True),
    )
    document = (
        _bytes(1, b"impl.py")
        + b"".join(_bytes(2, o) for o in occurrences)
        + _bytes(3, symbol_info(override, base))  # Document.symbols
    )
    path.write_bytes(index(_bytes(2, document)))
    write_meta(path, repo, None)
    g = ScipGraph.build(repo, path)
    assert "impl.py::Book.price" in g.dependents("impl.py::Priced.price")


def test_rust_trait_impl_derived_from_symbol_names(repo):
    src = (
        "pub trait Priced {\n    fn price(&self) -> f64;\n}\n\n"
        "impl Priced for Item {\n    fn price(&self) -> f64 {\n        1.0\n    }\n}\n"
    )
    (repo / "lib.rs").write_text(src)
    ra = "rust-analyzer cargo shop 0.1.0 "
    path = index_path(repo)
    path.write_bytes(
        index(
            doc(
                "lib.rs",
                occ(ra + "Priced#", 0, 10, 16, definition=True),
                occ(ra + "Priced#price().", 1, 7, 12, definition=True),
                occ(
                    ra + "impl#[Item][Priced]price().",
                    5,
                    7,
                    12,
                    definition=True,
                ),
            )
        )
    )
    write_meta(path, repo, None)
    g = ScipGraph.build(repo, path)
    assert g.dependents("lib.rs::Priced.price") == {
        "lib.rs::Item as Priced.price"
    }


@pytest.mark.skipif(
    shutil.which("rust-analyzer") is None or shutil.which("cargo") is None,
    reason="needs a Rust toolchain with rust-analyzer",
)
def test_real_rust_analyzer_end_to_end(repo):
    (repo / "Cargo.toml").write_text(
        '[package]\nname = "shop"\nversion = "0.1.0"\nedition = "2021"\n'
    )
    (repo / "src").mkdir()
    (repo / "src/lib.rs").write_text("pub mod billing;\npub mod report;\n")
    (repo / "src/billing.rs").write_text(
        "pub struct Invoice {\n    pub items: Vec<f64>,\n}\n\n"
        "impl Invoice {\n    pub fn amount(&self) -> f64 {\n        total(&self.items)\n    }\n}\n\n"
        "pub trait Priced {\n    fn price(&self) -> f64;\n}\n\n"
        "impl Priced for Invoice {\n    fn price(&self) -> f64 {\n        self.amount()\n    }\n}\n\n"
        "pub fn total(items: &[f64]) -> f64 {\n    items.iter().sum()\n}\n"
    )
    (repo / "src/report.rs").write_text(
        "use crate::billing::{total as t, Invoice};\n\n"
        "pub fn summary(inv: &Invoice) -> f64 {\n    inv.amount() + t(&[])\n}\n\n"
        "pub fn total(x: f64) -> f64 {\n    x\n}\n"
    )
    import subprocess

    subprocess.run(["git", "-C", str(repo), "add", "."], check=True)
    build_index(repo)  # auto-detects Python (billing.py) and Rust (Cargo.toml)
    g = load_graph(repo)
    assert (
        g.stats()["exact_symbols"] == g.stats()["symbols"]
    )  # both languages exact
    rs = "src/billing.rs::"
    assert {rs + "Invoice.amount", "src/report.rs::summary"} <= g.dependents(
        rs + "total"
    )  # alias resolved
    assert (
        g.dependents("src/report.rs::total") == set()
    )  # same name, not confused
    assert rs + "Invoice as Priced.price" in g.dependents(
        rs + "Priced.price"
    )  # impl reached
    kinds = {(e.src, e.kind) for e in g.edges_to(rs + "Invoice")}
    assert (
        rs + "Invoice.amount",
        "member",
    ) in kinds  # self.items: a field of the struct
    assert (
        "src/report.rs::summary",
        "type",
    ) in kinds  # &Invoice in its signature
    assert (
        "src/report.rs::<toplevel>",
        "import",
    ) in kinds  # use crate::billing::Invoice
    assert {(e.src, e.kind) for e in g.edges_to(rs + "Priced.price")} >= {
        (rs + "Invoice as Priced.price", "implements")
    }
