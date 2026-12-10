from collections.abc import Sequence
from dataclasses import dataclass
from typing import Annotated, Final, Optional, Union


class Plain:
    def __init__(self, n: int) -> None:
        self.n = n

    def __str__(self) -> str:
        return "p"

    def __repr__(self) -> str:
        return "r"

    @property
    def size(self) -> int:
        return self.n

    def describe(self) -> str:
        return str(self)


@dataclass
class Data:
    n: int

    def __post_init__(self) -> None:
        self.n += 0


class Child(Plain):
    pass


class Shown:
    def __repr__(self) -> str:
        return "s"


def build() -> Plain:
    return Plain(1)


def make() -> Data:
    return Data(2)


def inherited() -> Child:
    return Child(3)


def show() -> str:
    found = build()
    return str(found)


def rep() -> str:
    found = build()
    return repr(found)


def fmt() -> str:
    found = build()
    return f"{found}"


def fmt_repr() -> str:
    found = build()
    return f"{found!r}"


def fallback() -> str:
    found = Shown()
    return str(found)


def echo[T](value: T) -> T:
    return value


def opaque_value() -> str:
    found = echo(Plain(7))
    return str(found)


TYPED: Plain = build()
QUALIFIED: Final[Plain] = build()
RETURNED: Final = build()
CONSTRUCTED: Final = Shown()


def typed_constant() -> str:
    return str(TYPED) + repr(TYPED)


def qualified_constant() -> str:
    return f"{QUALIFIED}" + repr(QUALIFIED)


def returned_constant() -> str:
    return str(RETURNED) + f"{RETURNED!r}"


def constructed_constant() -> str:
    return f"{CONSTRUCTED}"


def either_str(found: Plain | Shown) -> str:
    return str(found)


def constructed() -> str:
    return str(Plain(4))


def measure(p: Plain) -> int:
    return p.size


def param_str(c: Plain) -> str:
    return str(c)


def param_repr(c: Plain) -> str:
    return repr(c)


def param_fmt(c: Plain) -> str:
    return f"{c}"


@dataclass
class Holder:
    item: Plain

    def __post_init__(self) -> None:
        self.typed: Plain = Plain(5)

    @property
    def kept(self) -> Plain:
        return self.item

    def field_fmt(self) -> str:
        return f"{self.item}"

    def assigned_str(self) -> str:
        return str(self.typed)

    def property_repr(self) -> str:
        return repr(self.kept)


def attribute_str(holder: Holder) -> str:
    return str(holder.item)


def comprehension_str(items: Sequence[Plain]) -> list[str]:
    return [str(each) for each in items]


def comprehension_fmt(items: list[Plain]) -> list[str]:
    return [f"{each}" for each in items]


type Plains = tuple[Plain, ...]


def aliased_each(items: Plains) -> list[str]:
    return [str(each) for each in items]


def loop_each(items: Sequence[Plain]) -> str:
    for each in items:
        return repr(each)
    return ""


@dataclass
class Shelf:
    items: Sequence[Plain]

    @property
    def stacked(self) -> list[Plain]:
        return list(self.items)

    def field_each(self) -> list[str]:
        return [str(each) for each in self.items]

    def property_each(self) -> list[str]:
        return [f"{each}" for each in self.stacked]


class Failed(Exception):
    def __init__(self) -> None:
        super().__init__("failed")


def fail() -> None:
    raise Failed


class Hook:
    def run(self) -> int:
        return 1

    @property
    def at(self) -> int:
        return 1


class Gate:
    def run(self) -> int:
        return 2

    @property
    def at(self) -> int:
        return 2


class Quiet:
    pass


type Command = Annotated[Hook | Gate | Quiet, "command"]
type Site = Hook | Gate


class Adapter[T]:
    def __init__(self, shape: object) -> None:
        self.shape = shape

    def validate(self, value: T) -> T:
        return value


COMMANDS = Adapter[Command](Command)


def run_command() -> int:
    command: Command = COMMANDS.validate(Hook())
    return command.run()


def opaque_each(items: Adapter[Plain]) -> list[str]:
    return [str(each) for each in items]


def site_at(sites: list[Site]) -> list[int]:
    return [site.at for site in sites]


def run_either(found: Hook | Gate) -> int:
    return found.run()


def run_optional(found: Optional[Gate]) -> int:
    return found.run() if found else 0


def run_maybe(found: Gate | None) -> int:
    return found.run() if found else 0


def run_union(found: Union[Hook, Gate]) -> int:
    return found.run()


def run_site(found: Site) -> int:
    return found.at


@dataclass
class Station:
    site: Hook | Gate

    def run(self) -> int:
        return self.site.run()
