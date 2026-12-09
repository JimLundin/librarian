from typing import Final

from ordered.types import FrozenList, FrozenOrderedDict, FrozenOrderedSet
from tree_sitter import Node

from librarian.core.grouping import group
from librarian.core.languages import LanguageSpec, parse, spec_for, text
from librarian.core.symbols import (
    TOPLEVEL,
    declarations,
    extract,
    innermost,
    start_of,
    symbol_id,
)

UNWRAP_DEPTH: Final = 8


def _calls(root: Node, spec: LanguageSpec) -> FrozenList[Node]:
    found: list[Node] = []
    stack = [root]
    while stack:
        node = stack.pop()
        if node.type in spec.call_fields:
            found.append(node)
        stack.extend(node.children)
    return FrozenList(found)


def _final(node: Node | None, spec: LanguageSpec, depth: int) -> Node | None:
    match node:
        case Node(type=kind) if depth and kind in spec.member_fields:
            field = spec.member_fields.get(kind, "")
            return _final(node.child_by_field_name(field), spec, depth - 1)
        case _:
            return node


def callee_name(call: Node, spec: LanguageSpec) -> str | None:
    field = spec.call_fields.get(call.type, "")
    callee = _final(call.child_by_field_name(field), spec, UNWRAP_DEPTH)
    if callee is None or callee.type not in spec.identifier_types:
        return None
    return text(callee)


def references(
    path: str, source: bytes
) -> FrozenOrderedDict[str, FrozenOrderedSet[str]]:
    spec = spec_for(path)
    if spec is None:
        return FrozenOrderedDict()
    symbols = declarations(FrozenList(extract(path, source).values()))
    toplevel = symbol_id(path, TOPLEVEL)
    return group(
        FrozenList(
            (owner.id if owner else toplevel, name)
            for call in _calls(parse(spec, source).root_node, spec)
            if (name := callee_name(call, spec))
            for owner in (innermost(symbols, start_of(call)),)
        )
    )
