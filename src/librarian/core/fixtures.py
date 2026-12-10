from dataclasses import dataclass
from typing import Final, final
lazy from collections.abc import Mapping, Sequence

from ordered.types import FrozenList, FrozenOrderedDict, FrozenOrderedSet
from tree_sitter import Node

from librarian.core.edges import Edge, EdgeKind, Evidence
from librarian.core.languages import PYTHON, parse, spec_for, text
from librarian.core.selection import conftests
from librarian.core.symbols import (
    Position,
    Symbol,
    SymbolKind,
    extract,
    path_of,
    start_of,
)
from librarian.core.tree import File, FileTree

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
    id: str
    name: str


@final
@dataclass(frozen=True, slots=True)
class FixtureRequest:
    requester: str
    name: str


@final
@dataclass(frozen=True, slots=True)
class FixtureSites:
    fixtures: FrozenList[Fixture]
    requests: FrozenList[FixtureRequest]


@final
@dataclass(frozen=True, slots=True)
class Function:
    id: str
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
    root: Node, named: Mapping[Position, Symbol]
) -> FrozenList[Function]:
    return FrozenList(
        Function(found.id, found.name, node)
        for node in _functions(root)
        if (name := node.child_by_field_name("name")) is not None
        and (found := named.get(start_of(name))) is not None
    )


def _requests_fixtures(function: Function) -> bool:
    return function.name.startswith(TEST_FUNCTION) or _is_fixture(function.node)


def fixture_sites(path: str, source: bytes) -> FixtureSites:
    if spec_for(path) is not PYTHON:
        return NO_SITES
    named = FrozenOrderedDict(
        (symbol.name_at, symbol)
        for symbol in extract(path, source).values()
        if symbol.kind is SymbolKind.FUNCTION and symbol.name_at is not None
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
    file: File | None, path: str, tree: FileTree
) -> FrozenList[str]:
    match file:
        case File():
            nearest = reversed(conftests(file, tree))
            return FrozenList((path, *(str(conftest) for conftest in nearest)))
        case _:
            return FrozenList((path,))


def _resolved(
    request: FixtureRequest,
    defined: Mapping[tuple[str, str], str],
    files: Mapping[str, File],
    tree: FileTree,
) -> str | None:
    path = path_of(request.requester)
    return next(
        (
            found
            for module in _resolution(files.get(path), path, tree)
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
        ((path_of(fixture.id), fixture.name), fixture.id)
        for fixture in fixtures
    )
    files = FrozenOrderedDict(
        (str(node.path), node)
        for node in tree.nodes.values()
        if isinstance(node, File)
    )
    return FrozenList(
        Edge(
            request.requester,
            fixture,
            EdgeKind.CALL,
            path_of(request.requester),
            Evidence.FIXTURE,
        )
        for request in requests
        if (fixture := _resolved(request, defined, files, tree)) is not None
    )
