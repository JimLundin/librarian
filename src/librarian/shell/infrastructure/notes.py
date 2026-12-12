from typing import Final, final
lazy from collections.abc import Sequence

from pydantic import TypeAdapter, ValidationError
from pygit2 import Repository, Signature
from std.record import record

from librarian.shell.wire import WireRecording, wire_recording
lazy from librarian.core.digests import Digest
lazy from librarian.core.recordings import Recording

RECORDINGS_REF: Final = "refs/notes/librarian-recordings"
RECORDER: Final = Signature("librarian", "librarian@localhost")
REPLACE: Final = True
SHARED: Final = TypeAdapter(WireRecording)


def _decoded(message: str) -> Recording | None:
    try:
        return SHARED.validate_json(message).recording
    except ValidationError:
        return None


@final
@record
class RecordingNotes:
    repository: Repository

    def share(self, recordings: Sequence[Recording]) -> None:
        for each in recordings:
            _ = self.repository.create_note(
                SHARED.dump_json(wire_recording(each)).decode(),
                RECORDER,
                RECORDER,
                each.content,
                RECORDINGS_REF,
                REPLACE,
            )

    def shared(self, content: Digest) -> Recording | None:
        try:
            note = self.repository.lookup_note(content, RECORDINGS_REF)
        except KeyError:
            return None
        return _decoded(note.message)
