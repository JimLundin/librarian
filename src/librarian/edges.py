"""Typed edges of the reference graph."""

from __future__ import annotations

from dataclasses import dataclass

# What a dependency edge means. ``src`` uses ``dst`` by...
CALL = "call"  # calling it (or passing it as a value)
TYPE = (
    "type"  # naming a type: annotations, construction, struct literals, extends
)
MEMBER = "member"  # touching something it owns: a field, a class attribute, a module variable
IMPORT = "import"  # importing it
IMPLEMENTS = "implements"  # implementing / overriding it: trait impls, `implements`, overrides
REF = "ref"  # any other reference (module-level code)

KINDS = (CALL, TYPE, MEMBER, IMPORT, IMPLEMENTS, REF)

# Edges that matter when ``dst`` changes its contract. Imports alone don't
# (the import breaks only if the symbol disappears, and then a real use breaks too).
CONTRACT_KINDS = frozenset({CALL, TYPE, MEMBER, IMPLEMENTS, REF})

PHRASES = {
    CALL: "calls it",
    TYPE: "uses its type",
    MEMBER: "uses its fields",
    IMPORT: "imports it",
    IMPLEMENTS: "implements it",
    REF: "refers to it",
}


@dataclass(frozen=True)
class Edge:
    src: str  # the symbol that depends
    dst: str  # the symbol depended on
    kind: str  # one of KINDS
    path: str  # file the reference is in (owner of the edge: re-parsing it replaces it)
    source: str = "scip"  # "scip" (exact) or "name" (heuristic)


def kind_for_target(target_kind: str | None) -> str:
    """Best guess at an edge kind from what it points at (for name-based edges)."""
    if target_kind == "function":
        return CALL
    if target_kind in ("class", "contract"):
        return TYPE
    return REF
