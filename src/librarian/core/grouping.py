lazy from collections.abc import Sequence

from ordered.types import FrozenOrderedDict, FrozenOrderedSet


def group[K, V](
    pairs: Sequence[tuple[K, V]],
) -> FrozenOrderedDict[K, FrozenOrderedSet[V]]:
    groups: dict[K, list[V]] = {}
    for key, value in pairs:
        groups.setdefault(key, []).append(value)
    return FrozenOrderedDict(
        (key, FrozenOrderedSet(values)) for key, values in groups.items()
    )
