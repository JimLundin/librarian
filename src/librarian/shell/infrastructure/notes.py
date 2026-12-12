from typing import Final, Protocol, final
lazy from collections.abc import Iterator, Sequence

from pydantic import TypeAdapter, ValidationError
from pygit2 import Blob, Commit, GitError, Oid, Repository, Signature, Tree
from pygit2.enums import FileMode
from std.collections import FrozenList, FrozenOrderedDict, FrozenOrderedSet
from std.record import record
lazy from pygit2.remotes import Remote

from librarian.core.observations import Kind, Refused, Replace, Synced, merged
from librarian.shell.wire import WireRecording
lazy from librarian.core.digests import Digest

RECORDER: Final = Signature("librarian", "librarian@localhost")
REPLACE: Final = True
ATTEMPTS: Final = 3
MERGED: Final = "Merge notes"
RECORDINGS: Final = Kind(name="recordings", merge=Replace())
KINDS: Final = (RECORDINGS,)
RECORDING_WIRE: Final = TypeAdapter(WireRecording)


def _ref(kind: Kind) -> str:
    return f"refs/notes/librarian-{kind.name}"


def _incoming(kind: Kind) -> str:
    return f"{_ref(kind)}-incoming"


def _message(repository: Repository, *, about: Digest, kind: Kind) -> str:
    try:
        return repository.lookup_note(about, _ref(kind)).message
    except KeyError:
        return ""


def _decoded[T](wire: TypeAdapter[T], *, text: str) -> T | None:
    try:
        return wire.validate_json(text)
    except ValidationError:
        return None


@final
@record
class Single[T]:
    repository: Repository
    kind: Kind
    wire: TypeAdapter[T]

    def put(self, about: Digest, *, value: T) -> None:
        _ = self.repository.create_note(
            self.wire.dump_json(value).decode(),
            RECORDER,
            RECORDER,
            about,
            _ref(self.kind),
            REPLACE,
        )

    def get(self, about: Digest) -> T | None:
        found = _message(self.repository, about=about, kind=self.kind)
        return _decoded(self.wire, text=found) if found else None


@final
@record
class Log[T]:
    repository: Repository
    kind: Kind
    wire: TypeAdapter[T]

    def add(self, about: Digest, *, value: T) -> None:
        noted = _message(self.repository, about=about, kind=self.kind)
        line = self.wire.dump_json(value).decode()
        _ = self.repository.create_note(
            f"{noted}{line}\n",
            RECORDER,
            RECORDER,
            about,
            _ref(self.kind),
            REPLACE,
        )

    def get(self, about: Digest) -> FrozenList[T]:
        found = _message(self.repository, about=about, kind=self.kind)
        decoded = (
            _decoded(self.wire, text=line) for line in found.splitlines()
        )
        return FrozenList(each for each in decoded if each is not None)


@final
@record
class Rejected:
    reason: str


class Push(Protocol):
    def __call__(
        self, remote: Remote, *, ref: str, tip: Oid
    ) -> Rejected | None: ...


def _tip(repository: Repository, *, ref: str) -> Oid | None:
    found = repository.references.get(ref)
    return found.peel(Commit).id if found is not None else None


def _advertised(remote: Remote, *, ref: str) -> Oid | None:
    return next(
        (head.oid for head in remote.list_heads() if head.name == ref), None
    )


def pushed(remote: Remote, *, ref: str, tip: Oid) -> Rejected | None:
    try:
        remote.push(list[str]((f"{ref}:{ref}",)))
        kept = _advertised(remote, ref=ref)
    except GitError as failed:
        return Rejected(reason=str(failed))
    if kept == tip:
        return None
    return Rejected(reason=f"the remote kept {kept} for {ref}")


def _entries(tree: Tree, *, prefix: str) -> Iterator[tuple[str, str]]:
    for entry in tree:
        path = f"{prefix}{entry.name}"
        match entry:
            case Tree():
                yield from _entries(entry, prefix=path)
            case _:
                yield path, entry.peel(Blob).data.decode()


def _notes(
    repository: Repository, *, at: Oid | None
) -> FrozenOrderedDict[str, str]:
    found = repository.get(at) if at is not None else None
    if found is None:
        return FrozenOrderedDict()
    return FrozenOrderedDict(_entries(found.peel(Tree), prefix=""))


def _merge(repository: Repository, *, kind: Kind, incoming: Oid) -> None:
    ref = _ref(kind)
    ours = _tip(repository, ref=ref)
    if ours is None or repository.descendant_of(incoming, ours):
        _ = repository.references.create(ref, incoming, force=True)
        return
    if ours == incoming or repository.descendant_of(ours, incoming):
        return
    base = _notes(repository, at=repository.merge_base(ours, incoming))
    mine = _notes(repository, at=ours)
    theirs = _notes(repository, at=incoming)
    tree = repository.TreeBuilder()
    for about in FrozenOrderedSet((*mine, *theirs)):
        note = merged(
            kind.merge,
            base=base.get(about),
            ours=mine.get(about),
            theirs=theirs.get(about),
        )
        if note is not None:
            tree.insert(about, repository.create_blob(note), FileMode.BLOB)
    _ = repository.create_commit(
        ref,
        RECORDER,
        RECORDER,
        MERGED,
        tree.write(),
        list[Oid]((ours, incoming)),
    )


def _fetched(repository: Repository, *, remote: Remote, kind: Kind) -> None:
    incoming = _incoming(kind)
    _ = remote.fetch(list[str]((f"{_ref(kind)}:{incoming}",)))
    found = _tip(repository, ref=incoming)
    if found is None:
        return
    _merge(repository, kind=kind, incoming=found)
    repository.references.delete(incoming)


def _shared(
    repository: Repository,
    *,
    remote: Remote,
    kind: Kind,
    push: Push,
    attempts: int,
) -> Refused | None:
    try:
        _fetched(repository, remote=remote, kind=kind)
    except GitError as failed:
        return Refused(kind=kind, reason=str(failed))
    tip = _tip(repository, ref=_ref(kind))
    if tip is None:
        return None
    match push(remote, ref=_ref(kind), tip=tip):
        case None:
            return None
        case Rejected(reason=reason) if attempts <= 1:
            return Refused(kind=kind, reason=reason)
        case _:
            return _shared(
                repository,
                remote=remote,
                kind=kind,
                push=push,
                attempts=attempts - 1,
            )


def synced_through(
    repository: Repository, *, kinds: Sequence[Kind], remote: Remote, push: Push
) -> Synced | Refused:
    refusals = (
        refused
        for kind in kinds
        if (
            refused := _shared(
                repository,
                remote=remote,
                kind=kind,
                push=push,
                attempts=ATTEMPTS,
            )
        )
        is not None
    )
    return next(refusals, Synced(kinds=FrozenList(kinds)))


def _remote(repository: Repository, *, name: str) -> Remote:
    named = (each for each in repository.remotes if each.name == name)
    return next(named, None) or repository.remotes.create_anonymous(name)


def sync(
    repository: Repository, *, kinds: Sequence[Kind], remote: str
) -> Synced | Refused:
    return synced_through(
        repository,
        kinds=kinds,
        remote=_remote(repository, name=remote),
        push=pushed,
    )
