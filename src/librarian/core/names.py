from standards_runtime.collections import FrozenList, FrozenOrderedDict, FrozenOrderedSet
from tree_sitter import Node

from librarian.core.grouping import group
from librarian.core.languages import LanguageSpec, parse, spec_for, text
from librarian.core.symbols import (
    TOPLEVEL,
    SymbolId,
    declarations,
    extract,
    innermost,
    start_of,
)
lazy from librarian.core.tree import RepoPath


def _calls(root: Node, spec: LanguageSpec) -> FrozenList[Node]:
    found: list[Node] = []
    stack = [root]
    while stack:
        node = stack.pop()
        if node.type in spec.call_fields:
            found.append(node)
        stack.extend(node.children)
    return FrozenList(found)


def _final(node: Node | None, spec: LanguageSpec) -> Node | None:
    match node:
        case Node(type=kind) if kind in spec.member_fields:
            field = spec.member_fields.get(kind, "")
            return _final(node.child_by_field_name(field), spec)
        case _:
            return node


def callee(call: Node, spec: LanguageSpec) -> Node | None:
    field = spec.call_fields.get(call.type, "")
    found = _final(call.child_by_field_name(field), spec)
    if found is None or found.type not in spec.identifier_types:
        return None
    return found


def callee_name(call: Node, spec: LanguageSpec) -> str | None:
    found = callee(call, spec)
    return text(found) if found is not None else None


def references(
    path: RepoPath, source: bytes
) -> FrozenOrderedDict[SymbolId, FrozenOrderedSet[str]]:
    spec = spec_for(str(path))
    if spec is None:
        return FrozenOrderedDict()
    symbols = declarations(FrozenList(extract(path, source).values()))
    toplevel = SymbolId(path, TOPLEVEL)
    return group(
        FrozenList(
            (owner.id if owner else toplevel, name)
            for call in _calls(parse(spec, source).root_node, spec)
            if (name := callee_name(call, spec))
            for owner in (innermost(symbols, start_of(call)),)
        )
    )
