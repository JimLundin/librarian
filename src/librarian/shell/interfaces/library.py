import os
from dataclasses import replace
from typing import Final, Protocol, final
lazy from collections.abc import Iterable, Mapping, Sequence
lazy from pathlib import Path

from std.collections import FrozenList, FrozenOrderedSet
from std.record import record

import librarian.core.tree
from librarian.core import (
    edges,
    holds,
    keys,
    recordings,
    selection,
    settings,
    symbols,
)
from librarian.core.holds import Claim, Intent, fingerprint
from librarian.core.keys import KeySession
from librarian.core.packages import DuplicatePackage
from librarian.core.recordings import (
    coverage,
    reads_for_coverage,
    reads_for_test,
)
from librarian.core.resync import Since, resync_paths
from librarian.core.tree import FileTree, InvalidPath
from librarian.shell.application import Librarian
lazy from librarian.core.affects import RecordedTest
lazy from librarian.core.recordings import Coverage, Recording
lazy from librarian.core.resync import Synced
lazy from librarian.core.sync import Refresh
lazy from librarian.core.tree import RepoPath


class Recordings(Protocol):
    def recording(self, test: RepoPath) -> Recording | None: ...

    def recorded_tests(
        self, symbol_ids: Iterable[symbols.SymbolId], /
    ) -> FrozenList[RecordedTest]: ...

    def synced(self) -> Synced: ...


class Application(Protocol):
    @property
    def graph(self) -> Recordings: ...

    def refresh(self) -> Refresh: ...

    def keys(
        self, *, since: Since | None = None
    ) -> KeySession | InvalidPath | DuplicatePackage: ...


Read: Final = holds.Read
Aspect: Final = holds.Aspect
One: Final = selection.One
Uses: Final = selection.Uses
EdgeKind: Final = edges.EdgeKind
CheckRun: Final = holds.CheckRun
CheckName: Final = keys.CheckName
Scope: Final = keys.Scope
Part: Final = keys.Part
Settings: Final = selection.Settings
ByPath: Final = selection.ByPath
Locked: Final = selection.Locked
key_path: Final = settings.key_path
KeyPath: Final = settings.KeyPath
InvalidKeyPath: Final = settings.InvalidKeyPath
Symbol: Final = symbols.Symbol
Untracked: Final = librarian.core.tree.Untracked
File: Final = librarian.core.tree.File
Key: Final = keys.Key
Exactly: Final = selection.Exactly
Covered: Final = recordings.Covered
Uncovered: Final = recordings.Uncovered


class Opener(Protocol):
    def __call__(
        self, start: Path, *, environment: Mapping[str, str]
    ) -> Application | None: ...


@final
@record
class Keys:
    session: KeySession
    synced: Synced
    librarian: Application

    @classmethod
    def at(
        cls, repo: Path, *, open_application: Opener = Librarian.at
    ) -> Keys | InvalidPath | DuplicatePackage | None:
        match open_application(repo, environment=os.environ):
            case None:
                return None
            case librarian:
                return cls.opened(librarian)

    @classmethod
    def opened(
        cls, librarian: Application
    ) -> Keys | InvalidPath | DuplicatePackage:
        _ = librarian.refresh()
        synced = librarian.graph.synced()
        match librarian.keys():
            case InvalidPath() | DuplicatePackage() as failed:
                return failed
            case session:
                return cls(session=session, synced=synced, librarian=librarian)

    def refreshed(self) -> Keys | InvalidPath | DuplicatePackage:
        librarian = self.librarian
        _ = librarian.refresh()
        synced = librarian.graph.synced()
        match resync_paths(self.synced, after=synced):
            case FrozenOrderedSet() as changed:
                since = Since(session=self.session, changed=changed)
            case _:
                since = None
        match librarian.keys(since=since):
            case InvalidPath() | DuplicatePackage() as failed:
                return failed
            case session:
                return replace(self, session=session, synced=synced)

    @property
    def tree(self) -> FileTree:
        return self.session.tree

    @property
    def all_symbols(self) -> selection.Defines:
        return selection.all_symbols(self.tree)

    def symbols_in(
        self, file: librarian.core.tree.File
    ) -> FrozenList[symbols.Symbol] | librarian.core.tree.Untracked:
        return self.session.symbols_in(file)

    def owner(
        self, file: librarian.core.tree.File, *, line: int
    ) -> symbols.Symbol | librarian.core.tree.Untracked:
        return self.session.owner(file, line=line)

    def test_key(
        self, run: holds.CheckRun, *, test: librarian.core.tree.File
    ) -> keys.Key:
        recording = self.librarian.graph.recording(test.path)
        return self.key(
            run,
            reads=reads_for_test(
                test, recording=recording, session=self.session
            ),
        )

    def coverage(self, symbol: symbols.Symbol) -> Coverage:
        graph = self.librarian.graph
        found = (
            graph.recording(each.test)
            for each in graph.recorded_tests((symbol.id,))
            if each.ran
        )
        return coverage(
            symbol,
            recordings=FrozenList(each for each in found if each is not None),
            tree=self.tree,
        )

    def covered_key(
        self, run: holds.CheckRun, *, coverage: Coverage
    ) -> keys.Key:
        return self.key(
            run, reads=reads_for_coverage(coverage, session=self.session)
        )

    def key(
        self, run: holds.CheckRun, *, reads: Sequence[holds.Read]
    ) -> keys.Key:
        claim = Claim(
            holder=run,
            writes=FrozenList(),
            reads=FrozenList(reads),
            intent=Intent("check"),
        )
        return fingerprint(claim, session=self.session)
