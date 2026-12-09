import shutil
from typing import Final
lazy from collections.abc import Mapping, Sequence
lazy from pathlib import Path

import pytest
from ordered.types import FrozenList, FrozenOrderedSet

from librarian.core.edges import Edge, EdgeKind, Evidence
from librarian.core.scip import (
    SymbolHashes,
    decode_index,
    exact_symbols,
    index_meta,
    scip_edges,
)
from librarian.core.symbols import Position
from tests.scip_fixtures import (
    CALLER,
    IMPL_SRC,
    TOTAL,
    billing_index,
    doc,
    field_bytes,
    index,
    occ,
    symbol_info,
)
from tests.support import (
    BILLING,
    dependencies,
    dependents,
    entry,
    git,
    index_of,
    librarian_at,
    synced,
    write_index,
)

SCIP_PYTHON: Final = (
    "scip-python index . --project-name {project} --output {output} --quiet"
)
SCIP_TYPESCRIPT: Final = "scip-typescript index --output {output}"
RUST_ANALYZER: Final = "rust-analyzer scip . --output {output}"


def edges(data: bytes, sources: Mapping[str, str]) -> FrozenList[Edge]:
    meta = index_meta(
        None, {path: source.encode() for path, source in sources.items()}
    )
    return scip_edges(decode_index(data), meta)


def users(found: Sequence[Edge], symbol_id: str) -> FrozenOrderedSet[str]:
    return FrozenOrderedSet(edge.src for edge in found if edge.dst == symbol_id)


@pytest.mark.parametrize("typed", [False, True])
def test_decoder_reads_both_range_encodings(*, typed: bool) -> None:
    documents = decode_index(billing_index(typed=typed))
    assert [d.relative_path for d in documents] == ["billing.py", "caller.py"]
    first, *rest = next(iter(documents)).occurrences
    assert (first.symbol, first.is_definition, first.start, first.end) == (
        TOTAL,
        True,
        Position(6, 4),
        Position(6, 9),
    )
    _, _, reference, *_ = rest
    assert not reference.is_definition


@pytest.fixture
def scip_repo(repo: Path) -> Path:
    _ = (repo / "caller.py").write_text(CALLER)
    git(repo, "add", ".")
    git(repo, "commit", "-qm", "caller")
    write_index(repo, billing_index())
    return repo


def test_scip_graph_is_exact(scip_repo: Path) -> None:
    graph = synced(scip_repo)
    assert dependents(graph, "billing.py::total") == FrozenOrderedSet((
        "billing.py::Invoice.amount",
        "caller.py::report",
        "caller.py::<toplevel>",
    ))
    assert dependents(graph, "billing.py::Invoice.amount") == FrozenOrderedSet((
        "billing.py::Invoice.vat",
    ))
    assert dependencies(graph, "caller.py::report") == FrozenOrderedSet((
        "billing.py::total",
    ))


def test_names_miss_aliased_calls(repo: Path) -> None:
    _ = (repo / "caller.py").write_text(CALLER)
    graph = synced(repo)
    assert "caller.py::report" not in dependents(graph, "billing.py::total")


def test_typed_edges(scip_repo: Path) -> None:
    graph = synced(scip_repo)
    found = FrozenOrderedSet(
        (e.src, e.kind) for e in graph.dependents("billing.py::total")
    )
    assert found == FrozenOrderedSet((
        ("billing.py::Invoice.amount", EdgeKind.CALL),
        ("caller.py::report", EdgeKind.CALL),
        ("caller.py::<toplevel>", EdgeKind.IMPORT),
    ))


def test_fully_fresh_index_is_exact_everywhere(scip_repo: Path) -> None:
    stats = synced(scip_repo).stats()
    assert stats.exact_symbols == stats.symbols


LATE: Final = """\
from billing import total


def late(items):
    return total(items)
"""


def test_a_current_index_serves_indexed_files_without_names(
    scip_repo: Path,
) -> None:
    graph = synced(scip_repo)
    assert not graph.dependents("caller.py::total")
    assert not graph.impact(("caller.py::total",)).reach
    assert all(
        edge.evidence is Evidence.SCIP
        for edge in graph.dependents("billing.py::total")
    )
    assert graph.stats().named_files == 0


def test_a_caller_added_after_the_build_is_served_by_names(
    scip_repo: Path,
) -> None:
    _ = (scip_repo / "late.py").write_text(LATE)
    graph = synced(scip_repo)
    found = {e.src: e.evidence for e in graph.dependents("billing.py::total")}
    assert entry(found, "late.py::late") is Evidence.NAME
    assert entry(found, "caller.py::report") is Evidence.SCIP
    assert "late.py::late" in graph.impact(("billing.py::total",)).reach
    assert dependents(graph, "caller.py::total") == FrozenOrderedSet((
        "late.py::late",
    ))
    assert graph.stats().named_files == 1


def test_a_symbol_is_exact_when_the_index_saw_its_hashes() -> None:
    same = SymbolHashes("a.py::f", "h", "b")
    symbols = (
        same,
        SymbolHashes("a.py::g", "h", "new"),
        SymbolHashes("a.py::k", "new", "b"),
        SymbolHashes("b.py::n", "h", "b"),
    )
    indexed = (
        same,
        SymbolHashes("a.py::g", "h", "old"),
        SymbolHashes("a.py::k", "old", "b"),
    )
    assert exact_symbols(symbols, indexed) == FrozenList(("a.py::f",))


def test_an_edited_file_serves_names_only_from_its_changed_symbols(
    scip_repo: Path,
) -> None:
    _ = (scip_repo / "billing.py").write_text(
        BILLING.replace("self.amount() * RATE", "total(self.items) * RATE")
    )
    graph = synced(scip_repo)
    found = {e.src: e.evidence for e in graph.dependents("caller.py::total")}
    assert found == {"billing.py::Invoice.vat": Evidence.NAME}
    assert graph.stats().named_files == 1


def test_edited_file_keeps_exact_edges_for_untouched_symbols(
    scip_repo: Path,
) -> None:
    _ = (scip_repo / "caller.py").write_text(
        "# moved\n\n" + CALLER + "\n\ndef again():\n    return total(1)\n"
    )
    graph = synced(scip_repo)
    assert graph.graph.is_exact("caller.py::report")
    assert not graph.graph.is_exact("caller.py::again")
    found = {e.src: e.evidence for e in graph.dependents("billing.py::total")}
    assert entry(found, "caller.py::report") == "scip"
    assert entry(found, "caller.py::again") == "name"


def test_edited_body_drops_its_scip_edges(scip_repo: Path) -> None:
    _ = (scip_repo / "caller.py").write_text(
        CALLER.replace("return t(inv.items)", "return 0")
    )
    graph = synced(scip_repo)
    assert not graph.graph.is_exact("caller.py::report")
    assert "caller.py::report" not in dependents(graph, "billing.py::total")


def test_edited_definition_file_still_maps_through_snapshot(
    scip_repo: Path,
) -> None:
    _ = (scip_repo / "billing.py").write_text("\n\n" + BILLING)
    graph = synced(scip_repo)
    assert FrozenOrderedSet((
        "billing.py::Invoice.amount",
        "caller.py::report",
    )) <= dependents(graph, "billing.py::total")


def test_no_index_means_names(repo: Path) -> None:
    graph = synced(repo)
    assert graph.stats().scip_edges == 0
    assert FrozenOrderedSet(
        e.evidence for e in graph.dependents("billing.py::total")
    ) == FrozenOrderedSet(("name",))
    assert "billing.py::Invoice.amount" in dependents(
        graph, "billing.py::total"
    )


def test_empty_range_definition_is_the_module() -> None:
    data = index(
        doc(
            "mod.py",
            occ("py . mod/", (0, 0, 0), definition=True),
            occ("py . mod/total().", (0, 4, 9), definition=True),
        ),
        doc("caller.py", occ("py . mod/", (0, 5, 12))),
    )
    found = edges(
        data,
        {
            "mod.py": "def total(items):\n    return items\n",
            "caller.py": CALLER,
        },
    )
    assert not users(found, "mod.py::total")
    assert users(found, "mod.py::<toplevel>") == FrozenOrderedSet((
        "caller.py::<toplevel>",
    ))


def test_is_implementation_relationship_links_impl_to_contract() -> None:
    base, override = "py . impl/Priced#price().", "py . impl/Book#price()."
    occurrences = (
        occ("py . impl/Priced#", (0, 6, 12), definition=True),
        occ(base, (1, 8, 13), definition=True),
        occ("py . impl/Book#", (5, 6, 10), definition=True),
        occ(override, (6, 8, 13), definition=True),
    )
    document = (
        field_bytes(1, b"impl.py")
        + b"".join(field_bytes(2, o) for o in occurrences)
        + field_bytes(3, symbol_info(override, base))
    )
    found = edges(index(field_bytes(2, document)), {"impl.py": IMPL_SRC})
    assert "impl.py::Book.price" in users(found, "impl.py::Priced.price")


def test_rust_trait_impl_derived_from_symbol_names() -> None:
    source = "pub trait Priced {\n    fn price(&self) -> f64;\n}\n\nimpl Priced for Item {\n    fn price(&self) -> f64 {\n        1.0\n    }\n}\n"
    analyzer = "rust-analyzer cargo shop 0.1.0 "
    data = index(
        doc(
            "lib.rs",
            occ(analyzer + "Priced#", (0, 10, 16), definition=True),
            occ(analyzer + "Priced#price().", (1, 7, 12), definition=True),
            occ(
                analyzer + "impl#[Item][Priced]price().",
                (5, 7, 12),
                definition=True,
            ),
        )
    )
    found = edges(data, {"lib.rs": source})
    assert users(found, "lib.rs::Priced.price") == FrozenOrderedSet((
        "lib.rs::Item as Priced.price",
    ))


@pytest.mark.skipif(
    shutil.which("scip-python") is None, reason="scip-python not installed"
)
def test_real_scip_python_end_to_end(scip_repo: Path) -> None:
    index_of(scip_repo).path.unlink()
    _ = librarian_at(scip_repo).build_index((SCIP_PYTHON,))
    graph = synced(scip_repo)
    stats = graph.stats()
    assert stats.exact_symbols == stats.symbols
    users_of_total = dependents(graph, "billing.py::total")
    assert (
        FrozenOrderedSet(("billing.py::Invoice.amount", "caller.py::report"))
        <= users_of_total
    )
    assert "caller.py::total" not in users_of_total


@pytest.mark.skipif(
    shutil.which("scip-typescript") is None,
    reason="scip-typescript not installed",
)
def test_real_scip_typescript_end_to_end(repo: Path) -> None:
    _ = (repo / "tsconfig.json").write_text(
        '{"compilerOptions": {"target": "es2020"}, "include": ["src"]}'
    )
    (repo / "src").mkdir()
    _ = (repo / "src/billing.ts").write_text(
        "export interface Item { price: number }\n\nexport function total(items: Item[]): number {\n  return items.length;\n}\n"
    )
    _ = (repo / "src/report.ts").write_text(
        'import { total as t } from "./billing";\n\nexport const summary = (): number => {\n  return t([]);\n};\n\nexport function total(x: number): number {\n  return x;\n}\n'
    )
    _ = librarian_at(repo).build_index((SCIP_TYPESCRIPT,))
    graph = synced(repo)
    assert not graph.graph.is_exact("billing.py::total")
    assert graph.graph.is_exact("src/billing.ts::total")
    assert "src/report.ts::summary" in dependents(
        graph, "src/billing.ts::total"
    )
    assert "src/report.ts::<toplevel>" not in dependents(
        graph, "src/billing.ts::Item"
    )


@pytest.mark.skipif(
    shutil.which("scip-typescript") is None
    or shutil.which("scip-python") is None,
    reason="needs scip-python and scip-typescript",
)
def test_polyglot_repo_merges_indexes(repo: Path) -> None:
    _ = (repo / "tsconfig.json").write_text(
        '{"compilerOptions": {"target": "es2020"}, "include": ["src"]}'
    )
    (repo / "src").mkdir()
    _ = (repo / "src/billing.ts").write_text(
        "export function total(n: number): number {\n  return n;\n}\n"
    )
    _ = (repo / "src/report.ts").write_text(
        'import { total } from "./billing";\n\nexport function report(): number {\n  return total(1);\n}\n'
    )
    git(repo, "add", ".")
    _ = librarian_at(repo).build_index((SCIP_PYTHON, SCIP_TYPESCRIPT))
    graph = synced(repo)
    stats = graph.stats()
    assert stats.exact_symbols == stats.symbols
    assert dependents(graph, "src/billing.ts::total") == FrozenOrderedSet((
        "src/report.ts::report",
        "src/report.ts::<toplevel>",
    ))
    assert dependents(graph, "billing.py::total") == FrozenOrderedSet((
        "billing.py::Invoice.amount",
    ))


RUST_BILLING: Final = "pub struct Invoice {\n    pub items: Vec<f64>,\n}\n\nimpl Invoice {\n    pub fn amount(&self) -> f64 {\n        total(&self.items)\n    }\n}\n\npub trait Priced {\n    fn price(&self) -> f64;\n}\n\nimpl Priced for Invoice {\n    fn price(&self) -> f64 {\n        self.amount()\n    }\n}\n\npub fn total(items: &[f64]) -> f64 {\n    items.iter().sum()\n}\n"
RUST_REPORT: Final = "use crate::billing::{total as t, Invoice};\n\npub fn summary(inv: &Invoice) -> f64 {\n    inv.amount() + t(&[])\n}\n\npub fn total(x: f64) -> f64 {\n    x\n}\n"


@pytest.mark.skipif(
    shutil.which("rust-analyzer") is None
    or shutil.which("cargo") is None
    or shutil.which("scip-python") is None,
    reason="needs rust-analyzer, cargo and scip-python",
)
def test_real_rust_analyzer_end_to_end(repo: Path) -> None:
    _ = (repo / "Cargo.toml").write_text(
        '[package]\nname = "shop"\nversion = "0.1.0"\nedition = "2021"\n'
    )
    (repo / "src").mkdir()
    _ = (repo / "src/lib.rs").write_text("pub mod billing;\npub mod report;\n")
    _ = (repo / "src/billing.rs").write_text(RUST_BILLING)
    _ = (repo / "src/report.rs").write_text(RUST_REPORT)
    git(repo, "add", ".")
    _ = librarian_at(repo).build_index((SCIP_PYTHON, RUST_ANALYZER))
    graph = synced(repo)
    stats = graph.stats()
    assert stats.exact_symbols == stats.symbols
    billing = "src/billing.rs::"
    assert FrozenOrderedSet((
        billing + "Invoice.amount",
        "src/report.rs::summary",
    )) <= dependents(graph, billing + "total")
    assert not dependents(graph, "src/report.rs::total")
    assert billing + "Invoice as Priced.price" in dependents(
        graph, billing + "Priced.price"
    )
    kinds = FrozenOrderedSet(
        (e.src, e.kind) for e in graph.dependents(billing + "Invoice")
    )
    assert (billing + "Invoice.amount", EdgeKind.MEMBER) in kinds
    assert ("src/report.rs::summary", EdgeKind.TYPE) in kinds
    assert ("src/report.rs::<toplevel>", EdgeKind.IMPORT) in kinds
    assert (
        billing + "Invoice as Priced.price",
        EdgeKind.IMPLEMENTS,
    ) in FrozenOrderedSet(
        (e.src, e.kind) for e in graph.dependents(billing + "Priced.price")
    )
