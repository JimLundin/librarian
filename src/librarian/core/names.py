from standards_runtime.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
)
from tree_sitter import Node

from librarian.core.grouping import group
from librarian.core.languages import (
    LanguageSpec,
    parse,
    preorder,
    spec_for,
    text,
)
from librarian.core.symbols import (
    TOPLEVEL,
    SymbolId,
    declarations,
    extract,
    innermost,
    start_of,
)
lazy from librarian.core.tree import RepoPath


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
    path: RepoPath, *, source: bytes
) -> FrozenOrderedDict[SymbolId, FrozenOrderedSet[str]]:
    spec = spec_for(str(path))
    if spec is None:
        return FrozenOrderedDict()
    symbols = declarations(FrozenList(extract(path, source=source).values()))
    toplevel = SymbolId(path=path, qualname=TOPLEVEL)
    return group(
        FrozenList(
            (owner.id if owner else toplevel, name)
            for call in preorder(parse(spec, source=source).root_node)
            if call.type in spec.call_fields
            and (name := callee_name(call, spec=spec))
            for owner in (innermost(symbols, position=start_of(call)),)
        )
    )
