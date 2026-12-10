from dataclasses import dataclass
from enum import StrEnum, auto
from typing import Final, assert_never, final

from ordered.types import FrozenList, FrozenOrderedDict, FrozenOrderedSet
from tree_sitter import Node

from librarian.core.languages import PYTHON, parse, spec_for, text
from librarian.core.names import callee
from librarian.core.symbols import Position, end_of, start_of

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


@final
@dataclass(frozen=True, slots=True)
class Span:
    start: Position
    end: Position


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


def _receiver(expression: Node | None) -> Receiver | None:
    match expression:
        case Node(type="identifier"):
            return Named(span_of(expression))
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


def _site(node: Node) -> FrozenList[ImplicitCall]:
    match node.type:
        case "call":
            return _call(node)
        case "interpolation":
            return _interpolation(node)
        case _:
            return FrozenList()


def implicit_calls(path: str, source: bytes) -> FrozenList[ImplicitCall]:
    if spec_for(path) is not PYTHON:
        return FrozenList()
    return FrozenList(
        call
        for node in _nodes(parse(PYTHON, source).root_node)
        for call in _site(node)
    )
