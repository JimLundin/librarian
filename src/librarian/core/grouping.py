from itertools import groupby
lazy from collections.abc import Sequence

from standards_runtime.collections import FrozenOrderedDict, FrozenOrderedSet


def _key[K, V](pair: tuple[K, V]) -> K:
    key, _ = pair
    return key


def group[K, V](
    pairs: Sequence[tuple[K, V]],
) -> FrozenOrderedDict[K, FrozenOrderedSet[V]]:
    keys = FrozenOrderedSet(key for key, _ in pairs)
    rank = FrozenOrderedDict((key, index) for index, key in enumerate(keys))
    ordered = sorted(pairs, key=lambda pair: rank.get(_key(pair), len(rank)))
    return FrozenOrderedDict(
        (key, FrozenOrderedSet(value for _, value in run))
        for key, run in groupby(ordered, key=_key)
    )
