from typing import Annotated, Final, get_args
lazy from collections.abc import Mapping

from standards_runtime.collections import FrozenList
from pydantic import (
    GetCoreSchemaHandler,
    GetPydanticSchema,
    JsonValue,
    SerializerFunctionWrapHandler,
    TypeAdapter,
)
from pydantic_core import core_schema

from librarian.core.symbols import (
    Alias,
    Class,
    Constant,
    Contract,
    File,
    Function,
    SymbolKind,
    TopLevel,
    kind_of,
)
lazy from librarian.core.symbols import Symbol

NOT_LISTED: Final = "Listed takes exactly one item type"
SERIALIZED: Final = TypeAdapter(dict[str, JsonValue])


def _item(listed: object) -> object:
    match get_args(listed):
        case (object() as item,):
            return item
        case _:
            raise TypeError(NOT_LISTED)


def _listed_schema(
    listed: object, handler: GetCoreSchemaHandler
) -> core_schema.CoreSchema:
    item = _item(listed)
    return core_schema.no_info_after_validator_function(
        FrozenList,
        core_schema.tuple_schema(
            [handler.generate_schema(item)], variadic_item_index=0
        ),
    )


type Listed[T] = Annotated[FrozenList[T], GetPydanticSchema(_listed_schema)]


def _tag(value: object) -> str | None:
    match value:
        case {"kind": str() as kind}:
            return kind
        case (
            Function()
            | Class()
            | Contract()
            | Constant()
            | Alias()
            | TopLevel()
            | File()
        ):
            return kind_of(value).value
        case _:
            return None


def _tagged(
    value: Symbol, handler: SerializerFunctionWrapHandler
) -> Mapping[str, JsonValue]:
    fields = SERIALIZED.validate_python(handler(value))
    return {"kind": kind_of(value).value, **fields}


def _symbol_schema(
    _source: object, handler: GetCoreSchemaHandler
) -> core_schema.CoreSchema:
    return core_schema.tagged_union_schema(
        {
            SymbolKind.FUNCTION.value: handler.generate_schema(Function),
            SymbolKind.CLASS.value: handler.generate_schema(Class),
            SymbolKind.CONTRACT.value: handler.generate_schema(Contract),
            SymbolKind.CONSTANT.value: handler.generate_schema(Constant),
            SymbolKind.ALIAS.value: handler.generate_schema(Alias),
            SymbolKind.TOPLEVEL.value: handler.generate_schema(TopLevel),
            SymbolKind.FILE.value: handler.generate_schema(File),
        },
        _tag,
        serialization=core_schema.wrap_serializer_function_ser_schema(_tagged),
    )


type WireSymbol = Annotated[Symbol, GetPydanticSchema(_symbol_schema)]
