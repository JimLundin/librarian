from itertools import chain, groupby
lazy from collections.abc import Iterable, Mapping, Sequence

from std.collections import FrozenList, FrozenOrderedDict, FrozenOrderedSet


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


def regrouped[K, V](
    groups: Mapping[K, FrozenOrderedSet[V]],
    *,
    removed: Iterable[tuple[K, V]],
    added: Iterable[tuple[K, V]],
) -> FrozenOrderedDict[K, FrozenOrderedSet[V]]:
    before, after = FrozenOrderedSet(removed), FrozenOrderedSet(added)
    gone = group(FrozenList(pair for pair in before if pair not in after))
    fresh = group(FrozenList(pair for pair in after if pair not in before))
    changed = FrozenOrderedSet(chain(gone, fresh))
    rebuilt = (
        (
            key,
            FrozenOrderedSet(
                chain(
                    (
                        value
                        for value in groups.get(key, ())
                        if value not in gone.get(key, ())
                    ),
                    fresh.get(key, ()),
                )
            ),
        )
        for key in changed
    )
    return FrozenOrderedDict(
        chain(
            (
                (key, values)
                for key, values in groups.items()
                if key not in changed
            ),
            ((key, values) for key, values in rebuilt if values),
        )
    )
