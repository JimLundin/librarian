import re
from itertools import chain
from pathlib import PurePosixPath
from typing import Final, TypeIs, final
lazy from collections.abc import Iterable, Mapping, Sequence

from std.collections import FrozenList, FrozenOrderedDict, FrozenOrderedSet
from std.record import record

from librarian.core.grouping import group
from librarian.core.imports import Ecosystem, ThirdParty
from librarian.core.packages import PackageName
from librarian.core.settings import (
    LOCKFILES,
    NO_SETTINGS,
    ConfigKey,
    Item,
    KeyPath,
    Named,
)
from librarian.core.tree import RepoPath, parse_path
lazy from librarian.core.digests import Digest
lazy from librarian.core.settings import Setting, SettingDigests

SEPARATORS: Final = re.compile(r"[-_.]+")
MODULE_SUFFIXES: Final = FrozenOrderedSet((".py", ".so"))
BYTECODE: Final = "__pycache__"
PACKAGE: Final = Named(name=ConfigKey("package"))
NPM_PACKAGES: Final = Named(name=ConfigKey("packages"))
ENTRY_DEPTH: Final = 2

type Modules = FrozenOrderedDict[str, FrozenOrderedSet[PackageName]]

NO_MODULES: Final = FrozenOrderedDict[str, FrozenOrderedSet[PackageName]]()
NO_IMPORTS: Final = FrozenOrderedDict[RepoPath, FrozenOrderedSet[ThirdParty]]()


@final
@record
class Distribution:
    name: str
    top_level: FrozenList[str] | None
    files: FrozenList[str]


@final
@record
class Environment:
    listing: FrozenList[str]
    modules: Modules


NO_ENVIRONMENT: Final = Environment(listing=FrozenList(), modules=NO_MODULES)


type LockedKey = tuple[RepoPath, KeyPath]


@final
@record
class Configs:
    settings: FrozenOrderedDict[RepoPath, SettingDigests]
    imports: FrozenOrderedDict[RepoPath, FrozenOrderedSet[ThirdParty]]
    environment: Environment
    locked: FrozenOrderedDict[RepoPath, FrozenOrderedSet[LockedKey]]

    @classmethod
    def of(
        cls,
        settings: Mapping[RepoPath, SettingDigests],
        *,
        imports: Mapping[RepoPath, FrozenOrderedSet[ThirdParty]] = NO_IMPORTS,
        environment: Environment = NO_ENVIRONMENT,
    ) -> Configs:
        locks = FrozenList(
            _lock(path, ecosystem=ecosystem, keys=keys)
            for path, keys in settings.items()
            if (ecosystem := LOCKFILES.get(path.name or "")) is not None
        )
        return cls(
            settings=FrozenOrderedDict(settings),
            imports=FrozenOrderedDict(imports),
            environment=environment,
            locked=FrozenOrderedDict(
                (
                    path,
                    _locked(
                        path,
                        parties=parties,
                        locks=locks,
                        environment=environment,
                    ),
                )
                for path, parties in imports.items()
            ),
        )

    def digest_of(self, setting: Setting) -> Digest | None:
        found = self.settings.get(setting.file.path)
        return found.get(setting.path) if found is not None else None


NO_CONFIGS: Final = Configs.of(NO_SETTINGS)


def third_party_paths(
    found: Mapping[str, FrozenOrderedSet[ThirdParty]],
) -> FrozenOrderedDict[RepoPath, FrozenOrderedSet[ThirdParty]]:
    return FrozenOrderedDict(
        (path, parties)
        for text, parties in found.items()
        if isinstance(path := parse_path(text), RepoPath)
    )


def distribution_name(text: str) -> PackageName:
    return PackageName(SEPARATORS.sub("-", text).lower())


def _recorded(path: str) -> str | None:
    match PurePosixPath(path).parts:
        case [name] if PurePosixPath(name).suffix in MODULE_SUFFIXES:
            module, _, _ = name.partition(".")
            return module
        case [directory, _, *_]:
            return directory
        case _:
            return None


def _module(name: str | None) -> TypeIs[str]:
    return name is not None and name.isidentifier() and name != BYTECODE


def _provided(distribution: Distribution) -> FrozenOrderedSet[str]:
    match distribution.top_level:
        case None:
            found = (_recorded(path) for path in distribution.files)
        case names:
            found = (name.strip() for name in names)
    return FrozenOrderedSet(name for name in found if _module(name))


def module_distributions(distributions: Sequence[Distribution]) -> Modules:
    return group(
        FrozenList(
            (module, distribution_name(distribution.name))
            for distribution in distributions
            for module in _provided(distribution)
        )
    )


def _entry(parent: Named, *, name: str) -> KeyPath:
    return KeyPath(parts=FrozenList((parent, Item(name=ConfigKey(name)))))


def _locked_under(
    party: ThirdParty, *, environment: Environment
) -> FrozenList[KeyPath]:
    match party.ecosystem:
        case Ecosystem.PYTHON if not environment.listing:
            return FrozenList((KeyPath(parts=FrozenList((PACKAGE,))),))
        case Ecosystem.PYTHON:
            return FrozenList(
                _entry(PACKAGE, name=name)
                for name in environment.modules.get(party.name, ())
            )
        case Ecosystem.CARGO:
            return FrozenList(
                _entry(PACKAGE, name=name)
                for name in FrozenOrderedSet((
                    party.name,
                    party.name.replace("_", "-"),
                ))
            )
        case _:
            return FrozenList((
                KeyPath(
                    parts=FrozenList((
                        NPM_PACKAGES,
                        Named(name=ConfigKey(f"node_modules/{party.name}")),
                    ))
                ),
            ))


@final
@record
class _Lock:
    path: RepoPath
    ecosystem: Ecosystem
    keys: SettingDigests
    below: FrozenOrderedDict[KeyPath, FrozenOrderedSet[KeyPath]]

    def governs(self, path: RepoPath, *, party: ThirdParty) -> bool:
        directory = self.path.parts[:-1]
        return (
            self.ecosystem is party.ecosystem
            and path.parts[: len(directory)] == directory
        )

    def entries(
        self, party: ThirdParty, *, environment: Environment
    ) -> FrozenList[KeyPath]:
        return FrozenList(
            key
            for under in _locked_under(party, environment=environment)
            for key in self._overlapping(under)
        )

    def _overlapping(self, under: KeyPath) -> FrozenList[KeyPath]:
        above = (
            KeyPath(parts=FrozenList(under.parts[:depth]))
            for depth in range(len(under.parts))
        )
        return FrozenList(
            chain(
                (key for key in above if key in self.keys),
                self.below.get(under, ()),
            )
        )


def _lock(
    path: RepoPath, *, ecosystem: Ecosystem, keys: SettingDigests
) -> _Lock:
    return _Lock(
        path=path,
        ecosystem=ecosystem,
        keys=keys,
        below=group(
            FrozenList(
                (KeyPath(parts=FrozenList(key.parts[:depth])), key)
                for key in keys
                for depth in range(min(len(key.parts), ENTRY_DEPTH) + 1)
            )
        ),
    )


def _locked(
    path: RepoPath,
    *,
    parties: Iterable[ThirdParty],
    locks: Sequence[_Lock],
    environment: Environment,
) -> FrozenOrderedSet[LockedKey]:
    governing = FrozenList(
        (lock, party)
        for party in parties
        for lock in locks
        if lock.governs(path, party=party)
    )
    return FrozenOrderedSet(
        (lock.path, key)
        for lock, party in governing
        for key in lock.entries(party, environment=environment)
    )
