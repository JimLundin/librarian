from typing import Annotated, cast, get_args

from ordered.types import FrozenList
from pydantic import GetCoreSchemaHandler, GetPydanticSchema
from pydantic_core import core_schema


def _listed_schema(
    listed: object, handler: GetCoreSchemaHandler
) -> core_schema.CoreSchema:
    (item,) = cast("tuple[object]", get_args(listed))
    return core_schema.no_info_after_validator_function(
        FrozenList,
        core_schema.tuple_schema(
            [handler.generate_schema(item)], variadic_item_index=0
        ),
    )


type Listed[T] = Annotated[FrozenList[T], GetPydanticSchema(_listed_schema)]
