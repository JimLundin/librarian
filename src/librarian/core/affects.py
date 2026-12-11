from fnmatch import fnmatchcase
from typing import Final, final
lazy from collections.abc import Mapping, Sequence

from pydantic import Json
from standards_runtime.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
)
from standards_runtime.records import record
lazy from standards_runtime.collections import OrderedSet

from librarian.core.claims import hold_of
from librarian.core.digests import Digest
from librarian.core.holds import written
from librarian.core.recordings import reads_for_test
from librarian.core.selection import select, symbols_of
from librarian.core.symbols import WireId
from librarian.core.tree import File, Language, WirePath
from librarian.core.wire import Listed
lazy from librarian.core.claims import Held
lazy from librarian.core.keys import KeySession
lazy from librarian.core.symbols import SymbolId
lazy from librarian.core.tree import Directory, RepoPath

PYTEST_NAMES: Final = FrozenList(("test_*.py", "*_test.py"))


@final
@record
class RecordedTest:
    test: WirePath
    content: Digest
    ran: Json[Listed[WireId]]


def granted_writes(
    granted: Sequence[Held], *, session: KeySession
) -> FrozenOrderedSet[SymbolId]:
    tree, graph = session.tree, session.graph
    return FrozenOrderedSet(
        write.symbol
        for held in granted
        for write in written(
            hold_of(held, tree=tree).claim, tree=tree, graph=graph
        )
    )


def _pytest_file(file: File) -> bool:
    match file.path.parts:
        case [*_, name] if file.language is Language.PYTHON:
            return any(fnmatchcase(name, pattern) for pattern in PYTEST_NAMES)
        case _:
            return False


def _static_test(
    node: File | Directory,
    *,
    recorded: Mapping[RepoPath, RecordedTest],
    writes: OrderedSet[SymbolId],
    session: KeySession,
) -> bool:
    match node:
        case File(path=path) if path not in recorded and _pytest_file(node):
            return _reaches(node, writes=writes, session=session)
        case _:
            return False


def _reaches(
    test: File, *, writes: OrderedSet[SymbolId], session: KeySession
) -> bool:
    tree, graph = session.tree, session.graph
    return any(
        symbol.id in writes
        for read in reads_for_test(test, recording=None, session=session)
        for symbol in symbols_of(select(read.selection, tree=tree, graph=graph))
    )


def hold_tests(
    writes: OrderedSet[SymbolId],
    *,
    recorded: Sequence[RecordedTest],
    session: KeySession,
) -> FrozenList[RepoPath]:
    current = FrozenOrderedDict(
        (each.test, each)
        for each in recorded
        if session.digests.get(each.test) == each.content
    )
    ran = (each.test for each in current.values() if each.ran)
    static = (
        node.path
        for node in session.tree.nodes.values()
        if _static_test(node, recorded=current, writes=writes, session=session)
    )
    return FrozenList(sorted(FrozenOrderedSet((*ran, *static))))
