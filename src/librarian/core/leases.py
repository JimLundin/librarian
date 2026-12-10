from dataclasses import dataclass
from enum import StrEnum, auto
from typing import Final, assert_never, final, override
lazy from collections.abc import Sequence

from ordered.types import FrozenList, FrozenOrderedSet

from librarian.core.symbols import SymbolId, WireId

AGENT_ENV: Final = "LIBRARIAN_AGENT"
DEFAULT_TTL: Final = 15 * 60
DEFAULT_MAX_PER_AGENT: Final = 200


class Mode(StrEnum):
    READ = auto()
    BODY = auto()
    SIGNATURE = auto()
    ADD = auto()

    @property
    def satisfied_by(self) -> FrozenOrderedSet[Mode]:
        match self:
            case Mode.READ:
                return FrozenOrderedSet((Mode.READ, Mode.BODY, Mode.SIGNATURE))
            case Mode.BODY:
                return FrozenOrderedSet((Mode.BODY, Mode.SIGNATURE))
            case Mode.SIGNATURE:
                return FrozenOrderedSet((Mode.SIGNATURE,))
            case Mode.ADD:
                return FrozenOrderedSet((Mode.ADD, Mode.SIGNATURE))
            case _:
                assert_never(self)


CONFLICTS: Final = FrozenOrderedSet((
    (Mode.READ, Mode.SIGNATURE),
    (Mode.BODY, Mode.BODY),
    (Mode.BODY, Mode.SIGNATURE),
    (Mode.SIGNATURE, Mode.READ),
    (Mode.SIGNATURE, Mode.BODY),
    (Mode.SIGNATURE, Mode.SIGNATURE),
))


@final
@dataclass(frozen=True, slots=True)
class Request:
    symbol_id: SymbolId
    mode: Mode


@final
@dataclass(frozen=True, slots=True)
class Lease:
    id: int
    agent: str
    symbol_id: WireId
    mode: Mode
    intent: str
    base_commit: str | None
    expires_at: float


@final
@dataclass(frozen=True, slots=True)
class Conflict:
    symbol_id: SymbolId
    requested: Mode
    holder: str
    held_mode: Mode
    intent: str

    @override
    def __str__(self) -> str:
        why = f" (intent: {self.intent!r})" if self.intent else ""
        return f"{self.symbol_id}: you need {self.requested.value}, {self.holder} holds {self.held_mode.value}{why}"


@final
@dataclass(frozen=True, slots=True)
class ClaimPlan:
    inserts: FrozenList[Request]
    conflicts: FrozenList[Conflict]
    error: str | None


@final
@dataclass(frozen=True, slots=True)
class ClaimResult:
    granted: FrozenList[Lease]
    conflicts: FrozenList[Conflict]
    error: str | None

    @property
    def ok(self) -> bool:
        return not self.conflicts and self.error is None


@final
@dataclass(frozen=True, slots=True)
class Notice:
    id: int
    agent: str
    symbol_id: WireId
    message: str


def agent_name(explicit: str | None, environment: str | None) -> str | None:
    return explicit or environment or None


def compatible(held: Mode, requested: Mode) -> bool:
    return (held, requested) not in CONFLICTS


def covered(agent: str, request: Request, leases: Sequence[Lease]) -> bool:
    return any(
        lease.agent == agent
        and lease.symbol_id == request.symbol_id
        and lease.mode in request.mode.satisfied_by
        for lease in leases
    )


def conflicts(
    agent: str, request: Request, leases: Sequence[Lease]
) -> FrozenList[Conflict]:
    return FrozenList(
        Conflict(
            request.symbol_id,
            request.mode,
            lease.agent,
            lease.mode,
            lease.intent,
        )
        for lease in leases
        if lease.symbol_id == request.symbol_id
        and lease.agent != agent
        and not compatible(lease.mode, request.mode)
    )


def plan_claim(
    agent: str,
    requests: Sequence[Request],
    leases: Sequence[Lease],
    held: int,
    cap: int,
) -> ClaimPlan:
    uncovered = FrozenList(
        request
        for request in FrozenOrderedSet(requests)
        if not covered(agent, request, leases)
    )
    if found := FrozenList(
        conflict
        for request in uncovered
        for conflict in conflicts(agent, request, leases)
    ):
        return ClaimPlan(FrozenList(), found, None)
    if held + len(uncovered) > cap:
        error = f"lease cap reached: {held} held + {len(uncovered)} requested > {cap}"
        return ClaimPlan(FrozenList(), FrozenList(), error)
    return ClaimPlan(uncovered, FrozenList(), None)
