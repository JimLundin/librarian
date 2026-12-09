from typing import Annotated, Final, get_args

from ordered.types import FrozenList
from pydantic import GetCoreSchemaHandler, GetPydanticSchema
from pydantic_core import core_schema

NOT_LISTED: Final = "Listed takes exactly one item type"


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
