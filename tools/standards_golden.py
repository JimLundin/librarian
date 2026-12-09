import os
import sys
from dataclasses import dataclass
from itertools import accumulate
from pathlib import Path
from subprocess import run
from tempfile import TemporaryDirectory
from typing import Final, Literal, TypedDict, final
lazy from collections.abc import Iterator, Sequence

from ordered.types import FrozenList, FrozenOrderedDict, FrozenOrderedSet
from pydantic import JsonValue, TypeAdapter
from pygit2 import Blob, Repository, Signature, Tree, init_repository

from librarian.core.wire import Listed

SOURCE: Final = Path.home() / "projects" / "standards"
GOLDEN: Final = (
    Path(__file__).resolve().parent.parent / "tests/data/standards_golden.json"
)
SCRATCH: Final = ".scratch"
AUTHOR: Final = Signature("golden", "golden@example.com")
TIMEOUT: Final = 300
ROOT: Final = "."
LIST_PARTS: Final = (
    "import json, sys\n"
    "from checks.gates.shared import parts_of\n"
    "print(json.dumps(list(parts_of(sys.argv[1]))))\n"
)


@final
@dataclass(frozen=True, slots=True, order=True)
class Pair:
    check: str
    scope: str


@final
@dataclass(frozen=True, slots=True)
class Change:
    name: str
    path: str
    tracked: bool
    line: str


@final
@dataclass(frozen=True, slots=True)
class Measured:
    change: Change
    rekeyed: Listed[Pair]


@final
@dataclass(frozen=True, slots=True)
class Golden:
    commit: str
    pairs: Listed[Pair]
    changes: Listed[Measured]


class UnitRecord(TypedDict, extra_items=JsonValue):
    record: Literal["unit"]
    unit: str
    scope: str
    key: str | None


class RunRecord(TypedDict, extra_items=JsonValue):
    record: Literal["run"]


type Keyed = FrozenOrderedDict[Pair, str | None]
type PartPaths = Listed[str]

CHANGES: Final = FrozenList((
    Change("cli", "checks/src/checks/cli.py", tracked=True, line="# re-key\n"),
    Change(
        "rust-tests",
        "packages/rust/tests/test_cargo.py",
        tracked=True,
        line="# re-key\n",
    ),
    Change(
        "untracked",
        "checks/src/checks/untracked.py",
        tracked=False,
        line="UNTRACKED = 1\n",
    ),
))
RECORD: Final = TypeAdapter[UnitRecord | RunRecord](UnitRecord | RunRecord)
PART_PATHS: Final = TypeAdapter[PartPaths](PartPaths)
GOLDEN_DATA: Final = TypeAdapter[Golden](Golden)


def _write_tree(repository: Repository, tree: Tree, into: Path) -> None:
    into.mkdir(parents=True, exist_ok=True)
    for item in tree:
        name = item.name or ""
        match repository.get(item.id):
            case Tree() as sub:
                _write_tree(repository, sub, into / name)
            case Blob() as blob:
                _ = (into / name).write_bytes(blob.data)
            case _:
                raise ValueError(name)


def pinned(source: Path) -> str:
    return str(Repository(str(source)).head.target)


def materialise(source: Path, commit: str, into: Path) -> Path:
    repository = Repository(str(source))
    _write_tree(repository, repository.revparse_single(commit).peel(Tree), into)
    copy = init_repository(into)
    copy.index.add_all()
    copy.index.write()
    _ = copy.create_commit(
        "HEAD", AUTHOR, AUTHOR, commit, copy.index.write_tree(), []
    )
    return into


def scratch_environment(root: Path) -> FrozenOrderedDict[str, str]:
    scratch = root / SCRATCH
    temporary = scratch / "tmp"
    temporary.mkdir(parents=True, exist_ok=True)
    return FrozenOrderedDict({
        "XDG_CACHE_HOME": str(scratch / "cache"),
        "TMPDIR": str(temporary),
        "TEMP": str(temporary),
        "TMP": str(temporary),
    })


def _environment(root: Path) -> FrozenOrderedDict[str, str]:
    return FrozenOrderedDict({**os.environ, **scratch_environment(root)})


def _python(root: Path, *arguments: str) -> str:
    argv = (
        "timeout",
        str(TIMEOUT),
        "uv",
        "run",
        "--frozen",
        "-q",
        "--all-packages",
        "--project",
        str(root / "checks"),
        "python",
        "-I",
        *arguments,
    )
    done = run(
        argv,
        cwd=root,
        env=_environment(root),
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    return done.stdout


def parts(root: Path) -> FrozenList[str]:
    return PART_PATHS.validate_json(_python(root, "-c", LIST_PARTS, str(root)))


def ordered(found: Sequence[str]) -> FrozenList[str]:
    return FrozenList((
        *(part for part in found if part != ROOT),
        *(part for part in found if part == ROOT),
    ))


def _ran(record: UnitRecord | RunRecord) -> int:
    match record:
        case {"record": "run"}:
            return 1
        case _:
            return 0


def _scoped(
    found: Sequence[str], output: str
) -> Iterator[tuple[Pair, str | None]]:
    named = FrozenOrderedDict(enumerate(ordered(found)))
    last = max(len(named) - 1, 0)
    records = FrozenList(
        RECORD.validate_json(line) for line in output.splitlines()
    )
    runs = FrozenOrderedDict(
        enumerate(accumulate((_ran(record) for record in records), initial=0))
    )
    for position, record in enumerate(records):
        match record:
            case {"record": "unit", "unit": unit, "scope": scope, "key": key}:
                part = named.get(min(runs.get(position, 0), last), ROOT)
                yield Pair(unit, f"{part}:{scope}"), key
            case _:
                pass


def verified(root: Path) -> Keyed:
    return FrozenOrderedDict(
        _scoped(parts(root), _python(root, "-m", "checks", "verify"))
    )


def apply(root: Path, change: Change) -> bytes | None:
    target = root / change.path
    original = target.read_bytes() if change.tracked else None
    with target.open("a", encoding="utf-8") as written:
        _ = written.write(change.line)
    return original


def revert(root: Path, change: Change, original: bytes | None) -> None:
    target = root / change.path
    match original:
        case None:
            target.unlink()
        case _:
            _ = target.write_bytes(original)


def rekeyed(before: Keyed, after: Keyed) -> FrozenList[Pair]:
    pairs = FrozenOrderedSet((*before, *after))
    return FrozenList(
        sorted(pair for pair in pairs if before.get(pair) != after.get(pair))
    )


def measured(root: Path, before: Keyed, change: Change) -> Measured:
    original = apply(root, change)
    after = verified(root)
    revert(root, change, original)
    return Measured(change, rekeyed(before, after))


def golden(root: Path, commit: str) -> Golden:
    before = verified(root)
    return Golden(
        commit,
        FrozenList(
            sorted(pair for pair, key in before.items() if key is not None)
        ),
        FrozenList(measured(root, before, change) for change in CHANGES),
    )


def written(source: Path, commit: str) -> Golden:
    with TemporaryDirectory() as work:
        root = materialise(source, commit, Path(work) / "copy")
        data = golden(root, commit)
    _ = GOLDEN.write_bytes(GOLDEN_DATA.dump_json(data, indent=2) + b"\n")
    return data


def main(arguments: Sequence[str]) -> int:
    match arguments:
        case [source, commit]:
            _ = written(Path(source), commit)
        case [source]:
            _ = written(Path(source), pinned(Path(source)))
        case _:
            _ = written(SOURCE, pinned(SOURCE))
    return 0


if __name__ == "__main__":
    _, *given = sys.argv
    raise SystemExit(main(given))
