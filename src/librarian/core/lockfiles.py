import re
from pathlib import PurePosixPath
from typing import Final, TypeIs, final
lazy from collections.abc import Mapping, Sequence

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
class ThirdPartyGraph:
    imports: FrozenOrderedDict[RepoPath, FrozenOrderedSet[ThirdParty]]
    modules: Modules


NO_THIRD_PARTY: Final = ThirdPartyGraph(imports=NO_IMPORTS, modules=NO_MODULES)


@final
@record
class Configs:
    settings: FrozenOrderedDict[RepoPath, SettingDigests]
    third_party: ThirdPartyGraph

    def digest_of(self, setting: Setting) -> Digest | None:
        found = self.settings.get(setting.file.path)
        return found.get(setting.path) if found is not None else None

    def locked(self, path: RepoPath) -> FrozenList[tuple[RepoPath, KeyPath]]:
        modules = self.third_party.modules
        return FrozenList(
            found
            for party in self.third_party.imports.get(path, ())
            for found in _keys_of(
                party, path=path, settings=self.settings, modules=modules
            )
        )


NO_CONFIGS: Final = Configs(settings=NO_SETTINGS, third_party=NO_THIRD_PARTY)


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
    party: ThirdParty, *, modules: Modules
) -> FrozenList[KeyPath]:
    match party.ecosystem:
        case Ecosystem.PYTHON:
            return FrozenList(
                _entry(PACKAGE, name=name)
                for name in modules.get(party.name, ())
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


def _locks(lockfile: RepoPath, *, party: ThirdParty, path: RepoPath) -> bool:
    directory = lockfile.parts[:-1]
    return (
        LOCKFILES.get(lockfile.name or "") is party.ecosystem
        and path.parts[: len(directory)] == directory
    )


def _keys_of(
    party: ThirdParty,
    *,
    path: RepoPath,
    settings: Mapping[RepoPath, SettingDigests],
    modules: Modules,
) -> FrozenList[tuple[RepoPath, KeyPath]]:
    unders = _locked_under(party, modules=modules)
    return FrozenList(
        (found, key)
        for found, keys in settings.items()
        if _locks(found, party=party, path=path)
        for key in keys
        if any(key.overlaps(under) for under in unders)
    )
