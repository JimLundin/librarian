from dataclasses import replace
from typing import Final
lazy from collections.abc import Mapping, Sequence

from hypothesis import given
from hypothesis import strategies as st
from standards_runtime.collections import FrozenList, FrozenOrderedDict, FrozenOrderedSet

from librarian.core.digests import Digest
from librarian.core.edges import Edge, EdgeKind
from librarian.core.holds import (
    Agent,
    AgentName,
    Aspect,
    BothWrite,
    Claim,
    Commit,
    Hold,
    HoldId,
    Intent,
    Read,
    Write,
    WriteUnderRead,
    Written,
    agent_claim,
    conflicts,
    drifted,
    fingerprint,
    read_symbols,
    widened,
    written,
)
from librarian.core.keys import Key, KeySession
from librarian.core.selection import (
    Closure,
    Defines,
    Exactly,
    Graph,
    One,
    Under,
    Union,
    Uses,
    import_graph,
)
from librarian.core.symbols import Class, Function, Position, Span, Symbol
from librarian.core.tree import RepoPath, file_tree
from tests.support import repo_path, symbol, tracked_file
lazy from librarian.core.selection import Selection

PATHS: Final = FrozenList(repo_path(text) for text in ("src/a.py", "src/b.py"))
TREE: Final = file_tree(PATHS)
ALICE: Final = Agent(AgentName("alice"))
BOB: Final = Agent(AgentName("bob"))
INTENT: Final = Intent("edit")


def _symbol(text: str) -> Function:
    return Function(
        id=symbol(text),
        parent=None,
        span=Span(
            start=Position(line=1, column=0), end=Position(line=2, column=0)
        ),
        name_at=Position(line=1, column=4),
        signature=Digest("signature"),
        body=Digest("body"),
    )


RUN: Final = _symbol("src/a.py::run")
HELPER: Final = _symbol("src/b.py::helper")
LEAF: Final = _symbol("src/b.py::leaf")
MODEL: Final = Class(
    id=symbol("src/b.py::Model"),
    parent=None,
    span=Span(start=Position(line=1, column=0), end=Position(line=2, column=0)),
    name_at=Position(line=1, column=6),
    signature=Digest("signature"),
    body=Digest("body"),
)
SYMBOLS: Final = FrozenList((RUN, HELPER, LEAF, MODEL))
EDGES: Final = FrozenList((
    Edge(src=RUN.id, dst=HELPER.id, kind=EdgeKind.CALL, path=RUN.id.path),
    Edge(src=HELPER.id, dst=LEAF.id, kind=EdgeKind.CALL, path=HELPER.id.path),
))
DIGESTS: Final = FrozenOrderedDict[RepoPath, Digest](
    (path, Digest("content")) for path in PATHS
)


def _graph(symbols: Sequence[Symbol]) -> Graph:
    return Graph.of(import_graph((), TREE), symbols, EDGES)


def _session(
    symbols: Sequence[Symbol] = SYMBOLS,
    digests: Mapping[RepoPath, Digest] = DIGESTS,
) -> KeySession:
    return KeySession(TREE, _graph(symbols), FrozenOrderedDict(digests))


SESSION: Final = _session()
USES_OF_RUN: Final = Uses(
    Union(FrozenList((One(RUN),))),
    Defines(Under(TREE.root)),
    FrozenOrderedSet(EdgeKind),
)
GRAPH: Final = SESSION.graph


def _claim(agent: Agent, target: Symbol, aspect: Aspect) -> Claim:
    return agent_claim(
        agent, FrozenList((Write(One(target), aspect),)), INTENT, TREE
    )


def _read(selection: Selection) -> Read:
    return Read(selection, Aspect.SIGNATURE)


def _hold(claim: Claim) -> Hold:
    return Hold(HoldId(1), claim, fingerprint(claim, SESSION), Commit("base"))


def _conflicts(
    claim: Claim, held: Claim
) -> FrozenList[BothWrite | WriteUnderRead]:
    return conflicts(claim, FrozenList((_hold(held),)), TREE, GRAPH)


def _changed(target: Symbol, changed: Symbol) -> KeySession:
    return _session(
        FrozenList(changed if found == target else found for found in SYMBOLS)
    )


def test_an_agent_claim_reads_what_its_writes_use() -> None:
    claim = _claim(ALICE, RUN, Aspect.BODY)
    assert claim.reads == FrozenList((Read(USES_OF_RUN, Aspect.SIGNATURE),))
    assert read_symbols(claim, TREE, GRAPH) == FrozenOrderedSet((HELPER.id,))


def test_a_widened_claim_also_reads_the_wider_selection() -> None:
    claim = widened(_claim(ALICE, RUN, Aspect.BODY), _read(One(MODEL)))
    assert read_symbols(claim, TREE, GRAPH) == FrozenOrderedSet((
        HELPER.id,
        MODEL.id,
    ))


@given(st.sampled_from(SYMBOLS), st.sampled_from(SYMBOLS))
def test_body_writes_to_different_symbols_never_conflict(
    mine: Symbol, theirs: Symbol
) -> None:
    if mine != theirs:
        assert not _conflicts(
            _claim(BOB, mine, Aspect.BODY), _claim(ALICE, theirs, Aspect.BODY)
        )


def test_a_body_write_to_a_called_function_does_not_conflict() -> None:
    assert not _conflicts(
        _claim(BOB, HELPER, Aspect.BODY), _claim(ALICE, RUN, Aspect.BODY)
    )


@given(st.sampled_from(Aspect), st.sampled_from(Aspect))
def test_writes_to_one_symbol_conflict_when_their_aspects_clash(
    mine: Aspect, theirs: Aspect
) -> None:
    held = _claim(ALICE, MODEL, theirs)
    clash = Aspect.SIGNATURE in {mine, theirs} or mine is theirs is Aspect.BODY
    expected = FrozenList((BothWrite(_hold(held), MODEL.id, mine, theirs),))
    assert _conflicts(_claim(BOB, MODEL, mine), held) == (
        expected if clash else FrozenList()
    )


def test_writes_to_a_symbol_not_yet_in_the_graph_conflict() -> None:
    new = _symbol("src/a.py::added")
    assert _conflicts(
        _claim(BOB, new, Aspect.SIGNATURE), _claim(ALICE, new, Aspect.SIGNATURE)
    ) == FrozenList((
        BothWrite(
            _hold(_claim(ALICE, new, Aspect.SIGNATURE)),
            new.id,
            Aspect.SIGNATURE,
            Aspect.SIGNATURE,
        ),
    ))


def test_a_write_to_a_file_writes_its_module() -> None:
    module = Write(Exactly(tracked_file(TREE, "src/a.py")), Aspect.MEMBERS)
    claim = agent_claim(ALICE, FrozenList((module,)), INTENT, TREE)
    assert written(claim, TREE, GRAPH) == FrozenOrderedSet((
        Written(symbol("src/a.py::"), Aspect.MEMBERS),
    ))


def test_members_conflict_with_signature() -> None:
    assert _conflicts(
        _claim(BOB, MODEL, Aspect.MEMBERS),
        _claim(ALICE, MODEL, Aspect.SIGNATURE),
    )
    assert not _conflicts(
        _claim(BOB, MODEL, Aspect.MEMBERS), _claim(ALICE, MODEL, Aspect.BODY)
    )


def test_a_signature_write_conflicts_with_a_hold_that_reads_the_symbol() -> (
    None
):
    held = _claim(ALICE, RUN, Aspect.BODY)
    assert _conflicts(_claim(BOB, HELPER, Aspect.SIGNATURE), held) == (
        FrozenList((WriteUnderRead(_hold(held), HELPER.id, BOB),))
    )


def test_a_signature_write_two_steps_down_does_not_conflict() -> None:
    assert not _conflicts(
        _claim(BOB, LEAF, Aspect.SIGNATURE), _claim(ALICE, RUN, Aspect.BODY)
    )


def test_reads_widened_to_the_closure_conflict_two_steps_down() -> None:
    held = widened(_claim(ALICE, RUN, Aspect.BODY), _read(Closure(USES_OF_RUN)))
    assert _conflicts(_claim(BOB, LEAF, Aspect.SIGNATURE), held) == FrozenList((
        WriteUnderRead(_hold(held), LEAF.id, BOB),
    ))


def test_a_held_signature_write_conflicts_with_a_claim_that_reads_it() -> None:
    held = _claim(ALICE, HELPER, Aspect.SIGNATURE)
    assert _conflicts(_claim(BOB, RUN, Aspect.BODY), held) == FrozenList((
        WriteUnderRead(_hold(held), HELPER.id, ALICE),
    ))


def test_a_signature_write_outside_the_reads_does_not_conflict() -> None:
    assert not _conflicts(
        _claim(BOB, MODEL, Aspect.SIGNATURE), _claim(ALICE, RUN, Aspect.BODY)
    )


def test_a_holder_does_not_conflict_with_its_own_holds() -> None:
    assert not _conflicts(
        _claim(ALICE, HELPER, Aspect.SIGNATURE), _claim(ALICE, RUN, Aspect.BODY)
    )


@given(st.text(min_size=1))
def test_a_hold_drifts_when_a_read_symbol_changes_signature(
    digest: str,
) -> None:
    changed = replace(HELPER, signature=Digest(f"{HELPER.signature}{digest}"))
    hold = _hold(_claim(ALICE, RUN, Aspect.BODY))
    assert drifted(hold, _changed(HELPER, changed))


@given(st.text(min_size=1))
def test_a_hold_does_not_drift_when_a_signature_two_steps_down_changes(
    digest: str,
) -> None:
    changed = replace(LEAF, signature=Digest(f"{LEAF.signature}{digest}"))
    hold = _hold(_claim(ALICE, RUN, Aspect.BODY))
    assert not drifted(hold, _changed(LEAF, changed))


@given(st.sampled_from(SYMBOLS), st.text(min_size=1))
def test_a_hold_does_not_drift_when_only_a_body_changes(
    target: Function | Class, digest: str
) -> None:
    changed = replace(target, body=Digest(f"{target.body}{digest}"))
    hold = _hold(widened(_claim(ALICE, RUN, Aspect.BODY), _read(One(target))))
    assert not drifted(hold, _changed(target, changed))


def test_a_hold_drifts_when_a_read_file_changes() -> None:
    file = tracked_file(TREE, "src/b.py")
    hold = _hold(widened(_claim(ALICE, RUN, Aspect.BODY), _read(Exactly(file))))
    edited = FrozenOrderedDict[RepoPath, Digest]((
        *DIGESTS.items(),
        (file.path, Digest("edited")),
    ))
    assert not drifted(hold, SESSION)
    assert drifted(hold, _session(digests=edited))


def test_a_hold_does_not_drift_when_an_unread_symbol_changes_signature() -> (
    None
):
    changed = replace(MODEL, signature=Digest("changed"))
    hold = _hold(_claim(ALICE, RUN, Aspect.BODY))
    assert not drifted(hold, _changed(MODEL, changed))


def _keyed(aspect: Aspect, target: Symbol, session: KeySession) -> Key:
    claim = Claim(
        ALICE, FrozenList(), FrozenList((Read(One(target), aspect),)), INTENT
    )
    return fingerprint(claim, session)


def test_a_body_change_changes_a_body_read_and_not_a_signature_read() -> None:
    changed = _changed(HELPER, replace(HELPER, body=Digest("edited")))
    assert _keyed(Aspect.BODY, HELPER, changed) != _keyed(
        Aspect.BODY, HELPER, SESSION
    )
    assert _keyed(Aspect.SIGNATURE, HELPER, changed) == _keyed(
        Aspect.SIGNATURE, HELPER, SESSION
    )


def test_adding_a_method_changes_a_members_read() -> None:
    method = replace(_symbol("src/b.py::Model.save"), parent=MODEL.id)
    added = _session(FrozenList((*SYMBOLS, method)))
    assert _keyed(Aspect.MEMBERS, MODEL, added) != _keyed(
        Aspect.MEMBERS, MODEL, SESSION
    )
