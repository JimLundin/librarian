from std.collections import FrozenList, FrozenOrderedDict, FrozenOrderedSet
from tree_sitter import Node

from librarian.core.grouping import group
from librarian.core.languages import LanguageSpec, preorder, text
from librarian.core.symbols import (
    TOPLEVEL,
    SymbolId,
    declarations,
    innermost,
    start_of,
)
lazy from librarian.core.symbols import ParsedSource


def _final(node: Node | None, *, spec: LanguageSpec) -> Node | None:
    match node:
        case Node(type=kind) if kind in spec.member_fields:
            field = spec.member_fields.get(kind, "")
            return _final(node.child_by_field_name(field), spec=spec)
        case _:
            return node


def callee(call: Node, *, spec: LanguageSpec) -> Node | None:
    field = spec.call_fields.get(call.type, "")
    found = _final(call.child_by_field_name(field), spec=spec)
    if found is None or found.type not in spec.identifier_types:
        return None
    return found


def callee_name(call: Node, *, spec: LanguageSpec) -> str | None:
    found = callee(call, spec=spec)
    return text(found) if found is not None else None


def references(
    parsed: ParsedSource,
) -> FrozenOrderedDict[SymbolId, FrozenOrderedSet[str]]:
    spec = parsed.spec
    symbols = declarations(FrozenList(parsed.symbols.values()))
    toplevel = SymbolId(path=parsed.path, qualname=TOPLEVEL)
    return group(
        FrozenList(
            (owner.id if owner else toplevel, name)
            for call in preorder(parsed.root)
            if call.type in spec.call_fields
            and (name := callee_name(call, spec=spec))
            for owner in (innermost(symbols, position=start_of(call)),)
        )
    )
