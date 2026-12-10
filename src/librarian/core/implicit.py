from dataclasses import dataclass
from enum import StrEnum, auto
from typing import Final, assert_never, final

from ordered.types import FrozenList, FrozenOrderedDict, FrozenOrderedSet
from tree_sitter import Node

from librarian.core.languages import PYTHON, parse, spec_for, text
from librarian.core.names import callee
from librarian.core.symbols import Position, Span, end_of, start_of
lazy from librarian.core.tree import RepoPath

SPREAD_ARGUMENTS: Final = FrozenOrderedSet((
    "keyword_argument",
    "list_splat",
    "dictionary_splat",
))


class Dunder(StrEnum):
    INIT = auto()
    POST_INIT = auto()
    STR = auto()
    REPR = auto()

    def method_of(self, cls: str) -> str:
        return f"{cls}__{self.value}__()."


CONSTRUCTION_DUNDERS: Final = FrozenList((Dunder.INIT, Dunder.POST_INIT))


class Rendering(StrEnum):
    STR = auto()
    REPR = auto()

    @property
    def lookup(self) -> FrozenList[Dunder]:
        match self:
            case Rendering.STR:
                return FrozenList((Dunder.STR, Dunder.REPR))
            case Rendering.REPR:
                return FrozenList((Dunder.REPR,))
            case _:
                assert_never(self)


CONVERTERS: Final = FrozenOrderedDict({
    "str": Rendering.STR,
    "repr": Rendering.REPR,
})
FORMAT_CONVERSIONS: Final = FrozenOrderedDict({
    "!s": Rendering.STR,
    "!r": Rendering.REPR,
    "!a": Rendering.REPR,
})
SELF_DOCUMENTING: Final = "="
UNBOUND_DECORATORS: Final = FrozenOrderedSet(("staticmethod", "classmethod"))
PROPERTY_DECORATOR: Final = "property"
CLASS_BOUND_METHODS: Final = FrozenOrderedSet((
    "__new__",
    "__init_subclass__",
    "__class_getitem__",
))


@final
@dataclass(frozen=True, slots=True)
class Construction:
    callee: Span

    @property
    def at(self) -> Position:
        return self.callee.start


@final
@dataclass(frozen=True, slots=True)
class Named:
    name: Span

    @property
    def at(self) -> Position:
        return self.name.start


type Receiver = Named | Construction


@final
@dataclass(frozen=True, slots=True)
class Conversion:
    rendering: Rendering
    receiver: Receiver

    @property
    def at(self) -> Position:
        return self.receiver.at


type ImplicitCall = Construction | Conversion


@final
@dataclass(frozen=True, slots=True)
class TypedName:
    name: Span
    type_name: Span


def span_of(node: Node) -> Span:
    return Span(start_of(node), end_of(node))


def _nodes(root: Node) -> FrozenList[Node]:
    found: list[Node] = []
    stack = [root]
    while stack:
        node = stack.pop()
        found.append(node)
        stack.extend(reversed(node.children))
    return FrozenList(found)


def _name(expression: Node | None) -> Span | None:
    match expression:
        case Node(type="identifier"):
            return span_of(expression)
        case Node(type="attribute"):
            name = expression.child_by_field_name("attribute")
            return span_of(name) if name is not None else None
        case _:
            return None


def _receiver(expression: Node | None) -> Receiver | None:
    match expression:
        case Node(type="identifier" | "attribute"):
            name = _name(expression)
            return Named(name) if name is not None else None
        case Node(type="call"):
            found = callee(expression, PYTHON)
            return Construction(span_of(found)) if found is not None else None
        case _:
            return None


def _only_argument(call: Node) -> Node | None:
    arguments = call.child_by_field_name("arguments")
    match arguments.named_children if arguments is not None else ():
        case [only] if only.type not in SPREAD_ARGUMENTS:
            return only
        case _:
            return None


def _conversion(call: Node, name: Node) -> Conversion | None:
    rendering = CONVERTERS.get(text(name))
    if rendering is None or call.child_by_field_name("function") != name:
        return None
    receiver = _receiver(_only_argument(call))
    return Conversion(rendering, receiver) if receiver is not None else None


def _call(call: Node) -> FrozenList[ImplicitCall]:
    name = callee(call, PYTHON)
    if name is None:
        return FrozenList()
    conversion = _conversion(call, name)
    construction = Construction(span_of(name))
    if conversion is None:
        return FrozenList((construction,))
    return FrozenList((construction, conversion))


def _interpolated(interpolation: Node) -> Rendering | None:
    if interpolation.child_by_field_name("format_specifier") is not None:
        return None
    conversion = interpolation.child_by_field_name("type_conversion")
    if conversion is not None:
        return FORMAT_CONVERSIONS.get(text(conversion))
    if any(child.type == SELF_DOCUMENTING for child in interpolation.children):
        return Rendering.REPR
    return Rendering.STR


def _interpolation(interpolation: Node) -> FrozenList[ImplicitCall]:
    match (
        _interpolated(interpolation),
        _receiver(interpolation.child_by_field_name("expression")),
    ):
        case Rendering() as rendering, Named() | Construction() as receiver:
            return FrozenList((Conversion(rendering, receiver),))
        case _:
            return FrozenList()


def _raised(raise_statement: Node) -> FrozenList[ImplicitCall]:
    return FrozenList(
        Construction(name)
        for expression in raise_statement.named_children
        if (name := _name(expression)) is not None
    )


def _site(node: Node) -> FrozenList[ImplicitCall]:
    match node.type:
        case "call":
            return _call(node)
        case "interpolation":
            return _interpolation(node)
        case "raise_statement":
            return _raised(node)
        case _:
            return FrozenList()


def implicit_calls(path: RepoPath, source: bytes) -> FrozenList[ImplicitCall]:
    if spec_for(str(path)) is not PYTHON:
        return FrozenList()
    return FrozenList(
        call
        for node in _nodes(parse(PYTHON, source).root_node)
        for call in _site(node)
    )


def _type_name(annotation: Node | None) -> Span | None:
    match annotation.named_children if annotation is not None else ():
        case [Node(type="identifier" | "attribute") as name]:
            return _name(name)
        case [
            Node(
                type="string",
                named_children=[_, Node(type="string_content") as quoted, _],
            )
        ]:
            return span_of(quoted)
        case _:
            return None


def _annotated_name(parameter: Node) -> Node | None:
    match parameter:
        case Node(type="typed_parameter", named_children=[first, *_]):
            return first
        case Node(type="typed_default_parameter"):
            return parameter.child_by_field_name("name")
        case _:
            return None


def _annotated(parameter: Node) -> TypedName | None:
    name = _annotated_name(parameter)
    type_name = _type_name(parameter.child_by_field_name("type"))
    match name, type_name:
        case Node(type="identifier"), Span():
            return TypedName(span_of(name), type_name)
        case _:
            return None


def _assigned(assignment: Node) -> TypedName | None:
    match (
        _name(assignment.child_by_field_name("left")),
        _type_name(assignment.child_by_field_name("type")),
    ):
        case Span() as name, Span() as type_name:
            return TypedName(name, type_name)
        case _:
            return None


def _definition(function: Node) -> Node:
    match function.parent:
        case Node(type="decorated_definition") as decorated:
            return decorated
        case _:
            return function


def _decorators(definition: Node) -> FrozenList[str]:
    return FrozenList(
        text(expression)
        for decorator in definition.named_children
        if decorator.type == "decorator"
        for expression in decorator.named_children
    )


def _binds_instance(function: Node) -> bool:
    name = function.child_by_field_name("name")
    return (
        name is not None
        and text(name) not in CLASS_BOUND_METHODS
        and UNBOUND_DECORATORS.isdisjoint(_decorators(_definition(function)))
    )


def _class_name(function: Node) -> Node | None:
    block = _definition(function).parent
    match block.parent if block is not None else None:
        case Node(type="class_definition") as owner:
            return owner.child_by_field_name("name")
        case _:
            return None


def _bound(function: Node) -> TypedName | None:
    parameters = function.child_by_field_name("parameters")
    match (
        parameters.named_children if parameters is not None else (),
        _class_name(function),
    ):
        case [Node(type="identifier") as first, *_], Node() as owner if (
            _binds_instance(function)
        ):
            return TypedName(span_of(first), span_of(owner))
        case _:
            return None


def _property(function: Node) -> TypedName | None:
    if PROPERTY_DECORATOR not in _decorators(_definition(function)):
        return None
    match (
        _name(function.child_by_field_name("name")),
        _type_name(function.child_by_field_name("return_type")),
    ):
        case Span() as name, Span() as type_name:
            return TypedName(name, type_name)
        case _:
            return None


def _typed(node: Node) -> FrozenList[TypedName | None]:
    match node.type:
        case "function_definition":
            return FrozenList((_bound(node), _property(node)))
        case "assignment":
            return FrozenList((_assigned(node),))
        case _:
            return FrozenList((_annotated(node),))


def typed_names(path: RepoPath, source: bytes) -> FrozenList[TypedName]:
    if spec_for(str(path)) is not PYTHON:
        return FrozenList()
    return FrozenList(
        typed
        for node in _nodes(parse(PYTHON, source).root_node)
        for typed in _typed(node)
        if typed is not None
    )
