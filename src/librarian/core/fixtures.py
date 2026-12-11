from dataclasses import dataclass
from typing import Final, final
lazy from collections.abc import Mapping, Sequence

from standards_runtime.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
)
from tree_sitter import Node

from librarian.core.edges import Edge, EdgeKind, Evidence
from librarian.core.languages import PYTHON, parse, spec_for, text
from librarian.core.selection import conftests
from librarian.core.symbols import (
    Function,
    Position,
    SymbolId,
    WireId,
    extract,
    start_of,
)
from librarian.core.tree import File, FileTree, NotAFile, RepoPath, Untracked
lazy from librarian.core.symbols import Symbol

FIXTURE_DECORATORS: Final = FrozenOrderedSet(("pytest.fixture", "fixture"))
TEST_FUNCTION: Final = "test"
FUNCTION: Final = "function_definition"
DECORATED: Final = "decorated_definition"
NAMED_PARAMETERS: Final = FrozenOrderedSet((
    "default_parameter",
    "typed_default_parameter",
))


@final
@dataclass(frozen=True, slots=True)
class Fixture:
    id: WireId
    name: str


@final
@dataclass(frozen=True, slots=True)
class FixtureRequest:
    requester: WireId
    name: str


@final
@dataclass(frozen=True, slots=True)
class FixtureSites:
    fixtures: FrozenList[Fixture]
    requests: FrozenList[FixtureRequest]


@final
@dataclass(frozen=True, slots=True)
class FunctionSyntax:
    id: SymbolId
    name: str
    node: Node


NO_SITES: Final = FixtureSites(FrozenList(), FrozenList())


def _functions(root: Node) -> FrozenList[Node]:
    found: list[Node] = []
    stack = [root]
    while stack:
        node = stack.pop()
        if node.type == FUNCTION:
            found.append(node)
        stack.extend(node.children)
    return FrozenList(found)


def _decorator_name(decorator: Node) -> str:
    match decorator.named_children:
        case [Node(type="call") as call, *_]:
            callee = call.child_by_field_name("function")
            return text(callee) if callee is not None else ""
        case [expression, *_]:
            return text(expression)
        case _:
            return ""


def _is_fixture(function: Node) -> bool:
    match function.parent:
        case Node(type=kind) as parent if kind == DECORATED:
            return any(
                _decorator_name(child) in FIXTURE_DECORATORS
                for child in parent.named_children
                if child.type == "decorator"
            )
        case _:
            return False


def _parameter_name(parameter: Node) -> str | None:
    match parameter:
        case Node(type="identifier"):
            return text(parameter)
        case Node(type=kind) if kind in NAMED_PARAMETERS:
            name = parameter.child_by_field_name("name")
            return text(name) if name is not None else None
        case Node(type="typed_parameter", named_children=[first, *_]) if (
            first.type == "identifier"
        ):
            return text(first)
        case _:
            return None


def _parameters(function: Node) -> FrozenList[str]:
    parameters = function.child_by_field_name("parameters")
    if parameters is None:
        return FrozenList()
    return FrozenList(
        name
        for parameter in parameters.named_children
        if (name := _parameter_name(parameter)) is not None
    )


def _declared(
    root: Node, named: Mapping[Position, Function]
) -> FrozenList[FunctionSyntax]:
    return FrozenList(
        FunctionSyntax(found.id, found.id.name, node)
        for node in _functions(root)
        if (name := node.child_by_field_name("name")) is not None
        and (found := named.get(start_of(name))) is not None
    )


def _requests_fixtures(function: FunctionSyntax) -> bool:
    return function.name.startswith(TEST_FUNCTION) or _is_fixture(function.node)


def _function(symbol: Symbol) -> Function | None:
    match symbol:
        case Function():
            return symbol
        case _:
            return None


def fixture_sites(path: RepoPath, source: bytes) -> FixtureSites:
    if spec_for(str(path)) is not PYTHON:
        return NO_SITES
    named = FrozenOrderedDict(
        (function.name_at, function)
        for symbol in extract(path, source).values()
        if (function := _function(symbol)) is not None
    )
    functions = _declared(parse(PYTHON, source).root_node, named)
    return FixtureSites(
        FrozenList(
            Fixture(function.id, function.name)
            for function in functions
            if _is_fixture(function.node)
        ),
        FrozenList(
            FixtureRequest(function.id, name)
            for function in functions
            if _requests_fixtures(function)
            for name in _parameters(function.node)
        ),
    )


def _resolution(
    file: File | Untracked | NotAFile, tree: FileTree
) -> FrozenList[RepoPath]:
    match file:
        case File():
            return FrozenList((
                file.path,
                *reversed(conftests(file, tree=tree)),
            ))
        case _:
            return FrozenList((file.path,))


def _resolved(
    request: FixtureRequest,
    defined: Mapping[tuple[RepoPath, str], SymbolId],
    tree: FileTree,
) -> SymbolId | None:
    return next(
        (
            found
            for module in _resolution(tree.file(request.requester.path), tree)
            if (found := defined.get((module, request.name))) is not None
            and found != request.requester
        ),
        None,
    )


def fixture_edges(
    requests: Sequence[FixtureRequest],
    fixtures: Sequence[Fixture],
    tree: FileTree,
) -> FrozenList[Edge]:
    defined = FrozenOrderedDict(
        ((fixture.id.path, fixture.name), fixture.id) for fixture in fixtures
    )
    return FrozenList(
        Edge(
            request.requester,
            fixture,
            EdgeKind.CALL,
            request.requester.path,
            Evidence.FIXTURE,
        )
        for request in requests
        if (fixture := _resolved(request, defined, tree)) is not None
    )
