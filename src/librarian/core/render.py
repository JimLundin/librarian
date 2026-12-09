import operator
from typing import TYPE_CHECKING
lazy from collections.abc import Sequence

from ordered.types import FrozenList

from librarian.core.edges import Edge, Evidence
lazy from librarian.core.graph import GraphStats, Impact
lazy from librarian.core.scip import IndexMeta
lazy from librarian.core.symbols import Symbol

if TYPE_CHECKING:
    from librarian.core.leases import ClaimResult, Lease


def lines(found: Sequence[str]) -> str:
    return "".join(f"{line}\n" for line in found)


def symbol(found: Symbol) -> str:
    return f"{found.kind:<9} {found.start.line:>5}-{found.end.line:<5} {found.id}  hdr={found.header_hash} body={found.body_hash}"


def claim(result: ClaimResult) -> str:
    return lines((
        *(
            f"granted  {lease.mode.value:<9} {lease.symbol_id}  (lease {lease.id})"
            for lease in result.granted
        ),
        *(f"conflict {conflict}" for conflict in result.conflicts),
        *((f"error    {result.error}",) if result.error is not None else ()),
    ))


def status(leases: Sequence[Lease]) -> str:
    if not leases:
        return lines(("no active leases",))
    return lines(
        FrozenList(
            f"{lease.agent:<16} {lease.mode.value:<9} {lease.symbol_id}  {lease.intent}"
            for lease in leases
        )
    )


def graph_header(stats: GraphStats) -> str:
    mode = (
        f"SCIP, {stats.exact_symbols}/{stats.symbols} symbols exact, {stats.named_files} files by name"
        if stats.scip_edges
        else "names only (run `librarian index` for exact edges)"
    )
    return f"# graph: {stats.files} files, {mode}\n"


def edge(subject: str, found: Edge, *, dependencies: bool) -> str:
    other, arrow = (found.dst, "->") if dependencies else (found.src, "<-")
    exact = "" if found.evidence is Evidence.SCIP else "  ~name"
    return f"{subject} {arrow} {other}  [{found.kind}]{exact}"


def impact(found: Impact) -> str:
    return lines((
        *(
            f"{hops}  {sid}"
            for sid, hops in sorted(
                found.reach.items(), key=operator.itemgetter(1, 0)
            )
        ),
        f"# {len(found.reach)} affected, {len(found.tests)} tests",
        *(f"test  {test}" for test in found.tests),
    ))


def indexed(meta: IndexMeta, stats: GraphStats, path: str) -> str:
    return f"indexed {len(meta.files)} files at {(meta.commit or 'no commit')[:12]}: {stats.symbols} symbols, {stats.scip_edges} edges -> {path}\n"
