import os
import sys
from dataclasses import dataclass, field
from enum import StrEnum, auto
from hashlib import sha256
from itertools import accumulate
from os import fspath
from pathlib import Path, PurePosixPath
from shlex import join
from shutil import which
from subprocess import run
from tempfile import TemporaryDirectory
from time import perf_counter
from typing import Final, Literal, TypedDict, final
lazy from collections.abc import Callable, Iterable, Iterator, Sequence

from ordered.types import FrozenList, FrozenOrderedDict, FrozenOrderedSet
from pydantic import JsonValue, TypeAdapter
from pygit2 import (
    Blob,
    IndexEntry,
    Repository,
    Signature,
    Tree,
    discover_repository,
    init_repository,
)
lazy from ordered.types import OrderedSet

from librarian.core.indexers import INDEXERS, command_for
from librarian.core.keys import (
    CheckName,
    Digest,
    InputName,
    Key,
    Part,
    Reads,
    Scope,
    Tool,
    Version,
)
from librarian.core.selection import (
    Exactly,
    ImportedBy,
    ImportGraph,
    Imports,
    Minus,
    Named,
    OfLanguage,
    OfRole,
    Prefix,
    Prefixed,
    Suffix,
    Suffixed,
    Under,
    Union,
    select,
)
from librarian.core.tree import (
    ROOT,
    Directory,
    File,
    FileTree,
    Language,
    RepoPath,
    Role,
    Segment,
    parse_path,
)
from librarian.core.wire import Listed
from librarian.shell.application import INDEXER_ENV, Librarian
from librarian.shell.interfaces.library import Keys
lazy from librarian.core.selection import Selection

SOURCE: Final = Path.home() / "projects" / "standards"
WHOLE: Final = "."
GOLDEN: Final = (
    Path(__file__).resolve().parent.parent / "tests/data/standards_golden.json"
)
SCRATCH: Final = ".scratch"
AUTHOR: Final = Signature("golden", "golden@example.com")
TIMEOUT: Final = 300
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


type Verified = FrozenOrderedDict[Pair, str | None]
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


def _run_python(root: Path, *arguments: str) -> str:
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
    return PART_PATHS.validate_json(
        _run_python(root, "-c", LIST_PARTS, str(root))
    )


def ordered(found: Sequence[str]) -> FrozenList[str]:
    return FrozenList((
        *(part for part in found if part != WHOLE),
        *(part for part in found if part == WHOLE),
    ))


def _ran(record: UnitRecord | RunRecord) -> int:
    match record:
        case {"record": "run"}:
            return 1
        case _:
            return 0


def _records(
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
                part = named.get(min(runs.get(position, 0), last), WHOLE)
                yield Pair(unit, f"{part}:{scope}"), key
            case _:
                pass


def verified(root: Path) -> Verified:
    return FrozenOrderedDict(
        _records(parts(root), _run_python(root, "-m", "checks", "verify"))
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


def rekeyed(before: Verified, after: Verified) -> FrozenList[Pair]:
    pairs = FrozenOrderedSet((*before, *after))
    return FrozenList(
        sorted(pair for pair in pairs if before.get(pair) != after.get(pair))
    )


def measured(root: Path, before: Verified, change: Change) -> Measured:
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


RUNNER: Final = "checks/src/checks/runtime/runner.py"
PACKAGE: Final = "checks/src/checks/runtime/package.py"
SHARED: Final = "checks/src/checks/gates/shared.py"
PYTHON_GATE: Final = "packages/python/src/standards_python/gates/python.py"
SOURCED: Final = "packages/python/src/standards_python/gates/sourced.py"
WORKSPACE: Final = "packages/python/src/standards_python/gates/workspace.py"
IMMUTABILITY: Final = (
    "packages/python/src/standards_python/rules/immutability.py"
)
STRUCTURE: Final = "packages/python/src/standards_python/rules/structure.py"
TYPESCRIPT_GATE: Final = (
    "packages/typescript/src/standards_typescript/gates/typescript.py"
)
CORE: Final = "checks"
ORDERED: Final = "python/ordered"
TESTKIT: Final = "packages/testkit"
PYPROJECT: Final = Segment("pyproject.toml")
EXCEPTIONS: Final = "exceptions.toml"
SUITES_FILE: Final = "checks.toml"
LOCK: Final = "uv.lock"
PINS_FILE: Final = "tools.env"
CONFIG: Final = Segment("sgconfig.yml")
GLOSSARY: Final = Segment("GLOSSARY.md")
SVG: Final = Suffix(".svg")
RULE: Final = Suffix(".yml")
CASE: Final = Suffix("-test.yml")
SCRIPT: Final = "#!"
NOTHING: Final[Selection] = Union(FrozenList())
NO_LINKS: Final = ImportGraph(FrozenOrderedDict(), FrozenOrderedDict())
JAVASCRIPT: Final = FrozenList(
    Suffix(f".{extension}") for extension in ("js", "mjs", "cjs", "jsx")
)
UNREAD: Final = FrozenList((Prefix("LICENSE"), Prefix("COPYING")))
STANDARD_LANGUAGES: Final = FrozenOrderedDict[str, FrozenList[str]]((
    ("python", FrozenList((".py", ".pyw"))),
    ("rust", FrozenList((".rs",))),
    (
        "typescript",
        FrozenList(
            f".{extension}"
            for extension in (
                "js",
                "mjs",
                "cjs",
                "jsx",
                "ts",
                "tsx",
                "mts",
                "cts",
            )
        ),
    ),
))


class Side(StrEnum):
    SOURCES = auto()
    TESTS = auto()


@final
@dataclass(frozen=True, slots=True)
class Folder:
    path: str
    language: Language
    dependencies: FrozenList[str] = field(default_factory=FrozenList[str])
    dependents: FrozenList[tuple[str, Side]] = field(
        default_factory=FrozenList[tuple[str, Side]]
    )


@final
@dataclass(frozen=True, slots=True)
class Standing:
    tree: FileTree
    pins: FrozenOrderedDict[Tool, Version]
    modes: FrozenOrderedDict[RepoPath, str]


@final
@dataclass(frozen=True, slots=True)
class Templated:
    check: CheckName
    scope: Scope
    reads: Reads


@final
@dataclass(frozen=True, slots=True)
class Gate:
    files: Callable[[Standing, Folder], Selection]
    roots: FrozenList[str]
    tools: FrozenList[str] = field(default_factory=FrozenList[str])
    inputs: Callable[
        [Standing, Folder], FrozenOrderedDict[InputName, Digest]
    ] = lambda _standing, _folder: FrozenOrderedDict[InputName, Digest]()


@final
@dataclass(frozen=True, slots=True)
class Suite:
    folder: str
    under: FrozenList[str]
    exactly: FrozenList[str] = field(default_factory=FrozenList[str])
    named: FrozenList[Segment] = field(default_factory=FrozenList[Segment])
    tools: FrozenList[str] = field(default_factory=FrozenList[str])


@final
@dataclass(frozen=True, slots=True)
class Keying:
    tools: Sequence[str]
    inputs: FrozenOrderedDict[InputName, Digest] = field(
        default_factory=FrozenOrderedDict[InputName, Digest]
    )


RUNTIME: Final = FrozenList((CORE, ORDERED, TESTKIT))
PACKAGES: Final = FrozenList((
    "packages/python",
    "packages/rust",
    "packages/typescript",
))
FOLDERS: Final = FrozenOrderedDict[str, Folder]((
    (
        CORE,
        Folder(
            CORE,
            Language.PYTHON,
            FrozenList((ORDERED, TESTKIT)),
            FrozenList((
                *((found, Side.SOURCES) for found in PACKAGES),
                (TESTKIT, Side.SOURCES),
            )),
        ),
    ),
    (
        ORDERED,
        Folder(
            ORDERED,
            Language.PYTHON,
            FrozenList(),
            FrozenList(
                (found, Side.SOURCES) for found in (CORE, *PACKAGES, TESTKIT)
            ),
        ),
    ),
    *((found, Folder(found, Language.PYTHON, RUNTIME)) for found in PACKAGES),
    (
        TESTKIT,
        Folder(
            TESTKIT,
            Language.PYTHON,
            FrozenList((CORE, ORDERED)),
            FrozenList((found, Side.TESTS) for found in (CORE, *PACKAGES)),
        ),
    ),
    (
        "packages/typescript/config",
        Folder("packages/typescript/config", Language.TYPESCRIPT),
    ),
    (WHOLE, Folder(WHOLE, Language.PYTHON)),
))
HOMES: Final = FrozenOrderedDict[Language, FrozenList[str]]((
    (Language.PYTHON, FrozenList((CORE, "packages/python"))),
    (Language.TYPESCRIPT, FrozenList((CORE, "packages/typescript"))),
))
TOOLCHAINS: Final = FrozenOrderedDict[Language, FrozenList[str]]((
    (Language.PYTHON, FrozenList(("UV", "PYTHON"))),
    (Language.TYPESCRIPT, FrozenList(("NODE",))),
))
GATES: Final = FrozenOrderedDict[Language, FrozenList[str]]((
    (Language.PYTHON, FrozenList((PYTHON_GATE, PACKAGE))),
    (Language.TYPESCRIPT, FrozenList((TYPESCRIPT_GATE, PACKAGE))),
))
SUITES: Final = FrozenOrderedDict[str, Suite]((
    (
        "python-rule-cases",
        Suite("packages/python", FrozenList(("packages/python", TESTKIT))),
    ),
    (
        "rust-cases",
        Suite(
            "packages/rust",
            FrozenList(("packages/rust", TESTKIT)),
            tools=FrozenList(("RUST",)),
        ),
    ),
    (
        "typescript-rule-cases",
        Suite(
            "packages/typescript", FrozenList(("packages/typescript", TESTKIT))
        ),
    ),
    (
        "typescript-fixtures",
        Suite(
            WHOLE,
            FrozenList(("packages/typescript", TESTKIT, CORE, ORDERED)),
            FrozenList((PYPROJECT, LOCK, PINS_FILE)),
            tools=FrozenList(("NODE", "AST_GREP")),
        ),
    ),
    (
        "workflow-fixtures",
        Suite(
            WHOLE,
            FrozenList((CORE, TESTKIT, ORDERED)),
            FrozenList((LOCK, PINS_FILE)),
            FrozenList((PYPROJECT,)),
            tools=FrozenList(("ACTIONLINT", "SHELLCHECK")),
        ),
    ),
))


def _inside(folder: str, inner: str) -> str:
    return inner if folder == WHOLE else f"{folder}/{inner}"


def _repo_path(text: str) -> RepoPath | None:
    if text == WHOLE:
        return ROOT
    match parse_path(text):
        case RepoPath() as path:
            return path
        case _:
            return None


def _node(standing: Standing, text: str) -> Directory | File | None:
    match _repo_path(text):
        case RepoPath() as path:
            return standing.tree.nodes.get(path)
        case _:
            return None


def _under(standing: Standing, text: str) -> Selection:
    match _node(standing, text):
        case Directory() as found:
            return Under(found)
        case _:
            return NOTHING


def _exactly(standing: Standing, text: str) -> Selection:
    match _node(standing, text):
        case File() as found:
            return Exactly(found)
        case _:
            return NOTHING


def _union(*parts: Selection) -> Selection:
    return Union(FrozenList(parts))


def _both(base: Selection, other: Selection) -> Selection:
    return Minus(base, Minus(base, other))


def _files(standing: Standing, selection: Selection) -> FrozenOrderedSet[File]:
    return select(selection, standing.tree, NO_LINKS)


def _nested(folder: str) -> FrozenList[str]:
    return FrozenList(
        other
        for other in FOLDERS
        if other not in {folder, WHOLE}
        and (folder == WHOLE or other.startswith(f"{folder}/"))
    )


def _owned(standing: Standing, folder: str) -> Selection:
    return Minus(
        _under(standing, folder),
        Union(FrozenList(_under(standing, found) for found in _nested(folder))),
    )


def _python(standing: Standing, folder: str) -> Selection:
    return OfLanguage(_under(standing, folder), Language.PYTHON)


def _tests(standing: Standing, folder: str) -> Selection:
    return OfRole(_python(standing, folder), Role.TEST)


def _sources(standing: Standing, folder: str) -> Selection:
    return Minus(_python(standing, folder), _tests(standing, folder))


def _sided(standing: Standing, folder: str, side: Side) -> Selection:
    match side:
        case Side.SOURCES:
            return _sources(standing, folder)
        case _:
            return _tests(standing, folder)


def _homes(language: Language) -> FrozenList[str]:
    return HOMES.get(language, FrozenList())


def _standard_files(standing: Standing, language: Language) -> Selection:
    homes = _homes(language)
    return Minus(
        Union(FrozenList(_under(standing, home) for home in homes)),
        Union(
            FrozenList(
                found
                for home in homes
                for found in (
                    _python(standing, f"{home}/src"),
                    _under(standing, f"{home}/tests"),
                )
            )
        ),
    )


def _standard_code(standing: Standing, language: Language) -> Selection:
    return Union(
        FrozenList(
            _python(standing, f"{home}/src") for home in _homes(language)
        )
    )


def _code(
    standing: Standing, folder: Folder, roots: Sequence[str], project: Selection
) -> Selection:
    standards = _standard_code(standing, folder.language)
    seeds = _union(
        *(_exactly(standing, root) for root in (RUNNER, *roots)), project
    )
    reached = _union(seeds, Imports(seeds, within=_union(standards, project)))
    return _both(reached, standards)


def _generated(standing: Standing, folder: Folder) -> Selection:
    own = _node(standing, _inside(folder.path, LOCK))
    match folder.language:
        case Language.PYTHON if folder.path != WHOLE and own is None:
            return _exactly(standing, LOCK)
        case _:
            return NOTHING


def _pins(
    standing: Standing, folder: Folder, tools: Sequence[str]
) -> FrozenOrderedDict[Tool, Version]:
    wanted = (*TOOLCHAINS.get(folder.language, FrozenList()), *tools)
    return FrozenOrderedDict[Tool, Version](
        (Tool(name), version)
        for name in wanted
        if (version := standing.pins.get(Tool(name))) is not None
    )


def _reads(
    standing: Standing,
    folder: Folder,
    files: Selection,
    code: Selection,
    keying: Keying,
) -> Reads:
    return Reads(
        _union(
            files,
            _standard_files(standing, folder.language),
            _generated(standing, folder),
            code,
        ),
        _pins(standing, folder, keying.tools),
        keying.inputs,
    )


def _parent(file: File) -> str:
    return str(PurePosixPath(*file.path.parts).parent)


def _configs(standing: Standing, folder: str) -> FrozenList[str]:
    return FrozenList(
        _parent(file)
        for file in _files(standing, Named(_owned(standing, folder), CONFIG))
    )


def _claimed(standing: Standing, folder: str) -> Selection:
    return Union(
        FrozenList(
            _under(standing, config) for config in _configs(standing, folder)
        )
    )


def _whole(standing: Standing, folder: Folder) -> Selection:
    return Minus(_under(standing, folder.path), _claimed(standing, folder.path))


def _all(standing: Standing, folder: Folder) -> Selection:
    return _under(standing, folder.path)


def _python_inputs(standing: Standing, folder: str) -> Selection:
    return _union(
        _python(standing, folder),
        _exactly(standing, _inside(folder, PYPROJECT)),
        _exactly(standing, _inside(folder, EXCEPTIONS)),
    )


def _python_rules(standing: Standing, folder: Folder) -> Selection:
    return _python_inputs(standing, folder.path)


def _typescript_rules(standing: Standing, folder: Folder) -> Selection:
    return _union(
        OfLanguage(_under(standing, folder.path), Language.TYPESCRIPT),
        *(
            Suffixed(_under(standing, folder.path), suffix)
            for suffix in JAVASCRIPT
        ),
        _exactly(standing, _inside(folder.path, EXCEPTIONS)),
    )


def _purity(standing: Standing, folder: Folder) -> Selection:
    return _union(
        _python_inputs(standing, folder.path),
        *(
            _exactly(standing, f"{found}/{PYPROJECT}")
            for found in folder.dependencies
        ),
    )


def _callers(standing: Standing, folder: Folder, side: Side) -> Selection:
    return _union(
        _sources(standing, folder.path) if side is Side.TESTS else NOTHING,
        *(_sources(standing, found) for found in folder.dependencies),
        *(_sided(standing, found, used) for found, used in folder.dependents),
    )


def _unused(side: Side) -> Callable[[Standing, Folder], Selection]:
    def files(standing: Standing, folder: Folder) -> Selection:
        return _union(
            _python_inputs(standing, folder.path),
            _callers(standing, folder, side),
            Named(_under(standing, WHOLE), PYPROJECT),
        )

    return files


def _markdown(standing: Standing, folder: Folder) -> Selection:
    return OfLanguage(_owned(standing, folder.path), Language.MARKDOWN)


def _glossary_of(standing: Standing, folder: str) -> File | None:
    start = PurePosixPath(folder)
    return next(
        (
            found
            for ancestor in (start, *start.parents)
            if isinstance(
                found := _node(standing, str(ancestor / GLOSSARY)), File
            )
        ),
        None,
    )


def _glossaries(standing: Standing, folder: str, own: File) -> FrozenList[str]:
    return FrozenList(
        _parent(file)
        for file in _files(standing, Named(_owned(standing, folder), GLOSSARY))
        if file != own
    )


def _glossary(standing: Standing, folder: Folder) -> Selection:
    match _glossary_of(standing, folder.path):
        case File() as own:
            owned = _owned(standing, folder.path)
            return _union(
                Exactly(own),
                Minus(
                    _union(
                        OfLanguage(owned, Language.MARKDOWN),
                        Suffixed(owned, SVG),
                    ),
                    Union(
                        FrozenList(
                            _under(standing, found)
                            for found in _glossaries(standing, folder.path, own)
                        )
                    ),
                ),
            )
        case _:
            return NOTHING


def _mode_files(standing: Standing, _folder: Folder) -> Selection:
    return _exactly(standing, EXCEPTIONS)


def _part_files(standing: Standing, folder: Folder) -> Selection:
    return _union(
        _exactly(standing, _inside(folder.path, EXCEPTIONS)),
        _exactly(standing, _inside(folder.path, SUITES_FILE)),
    )


def _workflow_files(standing: Standing, folder: Folder) -> Selection:
    return _union(
        _under(standing, _inside(folder.path, ".github")),
        _exactly(standing, _inside(folder.path, "action.yml")),
        _exactly(standing, _inside(folder.path, "action.yaml")),
        _exactly(standing, _inside(folder.path, EXCEPTIONS)),
    )


def _digest(lines: Sequence[str]) -> Digest:
    return Digest(sha256("\n".join(lines).encode()).hexdigest())


def _modes(
    standing: Standing, folder: Folder
) -> FrozenOrderedDict[InputName, Digest]:
    return FrozenOrderedDict((
        (
            InputName("modes"),
            _digest(
                FrozenList(
                    f"{standing.modes.get(file.path, '')} {file.path}"
                    for file in _files(standing, _owned(standing, folder.path))
                )
            ),
        ),
    ))


def _standard_language(file: File) -> str:
    suffix = PurePosixPath(*file.path.parts).suffix
    return next(
        (
            name
            for name, suffixes in STANDARD_LANGUAGES.items()
            if suffix in suffixes
        ),
        "",
    )


def _holder(file: File) -> str:
    path = PurePosixPath(*file.path.parts)
    return max(
        (
            folder
            for folder in FOLDERS
            if folder == WHOLE or path.is_relative_to(folder)
        ),
        key=len,
    )


def _languages(
    standing: Standing, folder: Folder
) -> FrozenOrderedDict[InputName, Digest]:
    return FrozenOrderedDict((
        (
            InputName("languages"),
            _digest(
                sorted(
                    FrozenOrderedSet(
                        f"{language} {_holder(file)}"
                        for file in _files(
                            standing, _under(standing, folder.path)
                        )
                        if (language := _standard_language(file))
                    )
                )
            ),
        ),
    ))


PYTHON_GATES: Final = FrozenOrderedDict[str, Gate]((
    ("exceptions", Gate(_whole, FrozenList((SHARED,)))),
    (
        "rules",
        Gate(
            _python_rules, FrozenList((PYTHON_GATE,)), FrozenList(("AST_GREP",))
        ),
    ),
    ("format", Gate(_whole, FrozenList((PYTHON_GATE,)), FrozenList(("RUFF",)))),
    ("lint", Gate(_whole, FrozenList((PYTHON_GATE,)), FrozenList(("RUFF",)))),
    (
        "types",
        Gate(_whole, FrozenList((PYTHON_GATE,)), FrozenList(("BASEDPYRIGHT",))),
    ),
    ("test", Gate(_whole, FrozenList((PYTHON_GATE,)))),
    ("immutability", Gate(_whole, FrozenList((SOURCED, IMMUTABILITY)))),
    ("structure", Gate(_whole, FrozenList((SOURCED, STRUCTURE)))),
    ("purity", Gate(_purity, FrozenList((SOURCED, WORKSPACE)))),
    (
        "unused",
        Gate(
            _unused(Side.SOURCES),
            FrozenList((PYTHON_GATE,)),
            FrozenList(("VULTURE",)),
        ),
    ),
    (
        "unused-tests",
        Gate(
            _unused(Side.TESTS),
            FrozenList((PYTHON_GATE,)),
            FrozenList(("VULTURE",)),
        ),
    ),
    (
        "imports",
        Gate(
            _whole,
            GATES.get(Language.PYTHON, FrozenList()),
            FrozenList(("IMPORT_LINTER",)),
        ),
    ),
    (
        "duplication",
        Gate(
            _whole,
            FrozenList((*GATES.get(Language.PYTHON, FrozenList()), SHARED)),
            FrozenList(("JSCPD",)),
        ),
    ),
    (
        "volume",
        Gate(
            _whole,
            GATES.get(Language.PYTHON, FrozenList()),
            FrozenList(("SCC",)),
        ),
    ),
))
TYPESCRIPT_GATES: Final = FrozenOrderedDict[str, Gate]((
    ("exceptions", Gate(_whole, FrozenList((TYPESCRIPT_GATE,)))),
    (
        "rules",
        Gate(
            _typescript_rules,
            FrozenList((SHARED, TYPESCRIPT_GATE)),
            FrozenList(("AST_GREP",)),
        ),
    ),
    (
        "format",
        Gate(_all, FrozenList((TYPESCRIPT_GATE,)), FrozenList(("OXFMT",))),
    ),
    (
        "lint",
        Gate(
            _whole,
            FrozenList((TYPESCRIPT_GATE,)),
            FrozenList((
                "OXLINT",
                "OXLINT_TSGOLINT",
                "CLOUDFLARE_OXLINT_CONFIG",
                "TYPESCRIPT",
                "EFFECT_TSGO",
            )),
        ),
    ),
    (
        "duplication",
        Gate(
            _whole,
            FrozenList((*GATES.get(Language.TYPESCRIPT, FrozenList()), SHARED)),
            FrozenList(("JSCPD",)),
        ),
    ),
    (
        "volume",
        Gate(
            _whole,
            GATES.get(Language.TYPESCRIPT, FrozenList()),
            FrozenList(("SCC",)),
        ),
    ),
))
REPOSITORY_GATES: Final = FrozenOrderedDict[str, Gate]((
    ("doc-links", Gate(_markdown, FrozenList((SHARED,)))),
    ("glossary", Gate(_glossary, FrozenList((SHARED,)))),
    ("markdown", Gate(_markdown, FrozenList((SHARED,)))),
    ("mode", Gate(_mode_files, FrozenList((SHARED,)), inputs=_modes)),
    ("parts", Gate(_part_files, FrozenList((SHARED,)), inputs=_languages)),
    (
        "workflows",
        Gate(
            _workflow_files,
            FrozenList((SHARED,)),
            FrozenList(("ACTIONLINT", "SHELLCHECK")),
        ),
    ),
))
LANGUAGE_GATES: Final = FrozenOrderedDict[
    Language, FrozenOrderedDict[str, Gate]
](((Language.PYTHON, PYTHON_GATES), (Language.TYPESCRIPT, TYPESCRIPT_GATES)))


def _part(folder: Folder) -> Part:
    return Part(_repo_path(folder.path) or ROOT)


def _scoped(folder: Folder, inner: str) -> Scope:
    path = _repo_path(_inside(folder.path, inner)) or ROOT
    return Scope(path, _part(folder))


def _language_gates(language: Language) -> FrozenOrderedDict[str, Gate]:
    return LANGUAGE_GATES.get(language, FrozenOrderedDict[str, Gate]())


def _gate(folder: Folder, check: str) -> Gate | None:
    found = _language_gates(folder.language)
    return REPOSITORY_GATES.get(check) or found.get(check)


def _project(
    standing: Standing, folder: Folder, check: str
) -> Templated | None:
    match _gate(folder, check):
        case Gate() as gate:
            return Templated(
                CheckName(check),
                _scoped(folder, WHOLE),
                _reads(
                    standing,
                    folder,
                    gate.files(standing, folder),
                    _code(
                        standing,
                        folder,
                        gate.roots,
                        _python(standing, folder.path),
                    ),
                    Keying(gate.tools, gate.inputs(standing, folder)),
                ),
            )
        case _:
            return None


def _mutated(standing: Standing, folder: Folder, module: str) -> Templated:
    python = _python(standing, folder.path)
    tests = _tests(standing, folder.path)
    sources = _sources(standing, folder.path)
    unread = _union(
        OfLanguage(_under(standing, folder.path), Language.MARKDOWN),
        _under(standing, _inside(folder.path, "docs")),
        _under(standing, _inside(folder.path, ".github")),
        *(Prefixed(_under(standing, folder.path), prefix) for prefix in UNREAD),
    )
    target = _exactly(standing, _inside(folder.path, module))
    return Templated(
        CheckName("mutation"),
        _scoped(folder, module),
        _reads(
            standing,
            folder,
            _union(
                Minus(_whole(standing, folder), _union(sources, tests, unread)),
                target,
                Imports(target, within=sources),
                OfRole(ImportedBy(target, within=python), Role.TEST),
            ),
            _code(standing, folder, FrozenList((PYTHON_GATE,)), NOTHING),
            Keying(FrozenList()),
        ),
    )


def _case_of(rule: PurePosixPath) -> str:
    return str(rule.parent.parent / "tests" / f"{rule.stem}-test.yml")


def _rule_case(standing: Standing, folder: Folder, rule: str) -> Templated:
    path = PurePosixPath(_inside(folder.path, rule))
    config = str(path.parent.parent)
    named = _union(
        Suffixed(_under(standing, f"{config}/rules"), RULE),
        Suffixed(_under(standing, f"{config}/tests"), CASE),
    )
    return Templated(
        CheckName("rule-cases"),
        _scoped(folder, rule),
        _reads(
            standing,
            folder,
            _union(
                _exactly(standing, str(path)),
                _exactly(standing, _case_of(path)),
                Minus(_under(standing, config), named),
            ),
            _code(
                standing,
                folder,
                FrozenList((SHARED,)),
                _python(standing, folder.path),
            ),
            Keying(FrozenList(("AST_GREP",))),
        ),
    )


def _suite(standing: Standing, name: str, suite: Suite) -> Templated | None:
    match FOLDERS.get(suite.folder):
        case Folder() as folder:
            return Templated(
                CheckName(name),
                _scoped(folder, WHOLE),
                _reads(
                    standing,
                    folder,
                    _union(
                        *(_under(standing, found) for found in suite.under),
                        *(_exactly(standing, found) for found in suite.exactly),
                        *(
                            Named(_under(standing, WHOLE), name)
                            for name in suite.named
                        ),
                    ),
                    _code(
                        standing,
                        folder,
                        FrozenList(),
                        _python(standing, folder.path),
                    ),
                    Keying(suite.tools),
                ),
            )
        case _:
            return None


def template(standing: Standing, check: str, scope: str) -> Templated | None:
    named, _, inner = scope.partition(":")
    match (FOLDERS.get(named), SUITES.get(check)):
        case (Folder() as folder, _) if check == "mutation":
            return _mutated(standing, folder, inner)
        case (Folder() as folder, _) if check == "rule-cases":
            return _rule_case(standing, folder, inner)
        case (Folder(), Suite() as suite):
            return _suite(standing, check, suite)
        case (Folder() as folder, None) if inner == WHOLE:
            return _project(standing, folder, check)
        case _:
            return None


PYTHON_INDEXER: Final = next(
    indexer for indexer in INDEXERS if indexer.language == "python"
)
USAGE: Final = (
    "usage: standards_agreement.py golden [source [commit]] | compare\n"
)


@final
@dataclass(frozen=True, slots=True)
class State:
    head: str
    status: FrozenOrderedDict[str, int]


@final
@dataclass(frozen=True, slots=True)
class Pass:
    keys: FrozenOrderedDict[Pair, Key]
    missing: FrozenList[Pair]
    graph: float
    keying: float


@final
@dataclass(frozen=True, slots=True)
class Timings:
    index: float
    graph: float
    keying: float


@final
class CopyError(Exception):
    def __init__(self, root: Path, missing: str) -> None:
        super().__init__(f"{missing} at {root}")


@final
@dataclass(frozen=True, slots=True)
class Compared:
    differences: FrozenList[str]
    timings: Timings


def recorded() -> Golden:
    return GOLDEN_DATA.validate_json(GOLDEN.read_bytes())


def _state(source: Path) -> State:
    repository = Repository(str(source))
    return State(
        str(repository.head.target),
        FrozenOrderedDict(sorted(repository.status().items())),
    )


def _tool_pins(root: Path) -> FrozenOrderedDict[Tool, Version]:
    text = (root / PINS_FILE).read_text(encoding="utf-8")
    return FrozenOrderedDict[Tool, Version](
        (Tool(name), Version(value))
        for line in text.splitlines()
        for name, _, value in (line.partition("="),)
        if value
    )


def _shebang(root: Path, path: str) -> bool:
    with (root / path).open("rb") as read:
        return read.readline().startswith(SCRIPT.encode())


def _listing(entries: Iterable[object]) -> FrozenOrderedDict[str, int]:
    return FrozenOrderedDict[str, int](
        (fspath(entry.path), int(entry.mode))
        for entry in entries
        if isinstance(entry, IndexEntry)
    )


def _file_modes(root: Path) -> FrozenOrderedDict[RepoPath, str]:
    listing = _listing(Repository(str(root)).index)
    return FrozenOrderedDict[RepoPath, str](
        (path, f"{mode:o} {_shebang(root, text)}")
        for text, mode in listing.items()
        if isinstance(path := parse_path(text), RepoPath)
    )


def _opened(root: Path) -> Keys:
    match Keys.at(root):
        case Keys() as keys:
            return keys
        case found:
            raise CopyError(root, f"no key session ({found})")


def _pass(root: Path, pairs: Sequence[Pair]) -> Pass:
    started = perf_counter()
    keys = _opened(root)
    loaded = perf_counter()
    standing = Standing(keys.tree, _tool_pins(root), _file_modes(root))
    found = FrozenOrderedDict(
        (pair, template(standing, pair.check, pair.scope)) for pair in pairs
    )
    keyed = FrozenOrderedDict(
        (pair, keys.key(made.check, made.scope, made.reads))
        for pair, made in found.items()
        if made is not None
    )
    return Pass(
        keyed,
        FrozenList(pair for pair, made in found.items() if made is None),
        loaded - started,
        perf_counter() - loaded,
    )


def _rekeyed(before: Pass, after: Pass) -> FrozenOrderedSet[Pair]:
    return FrozenOrderedSet(
        pair for pair, key in before.keys.items() if after.keys.get(pair) != key
    )


def _changed(
    root: Path, pairs: Sequence[Pair], change: Change
) -> tuple[Pass, Change]:
    original = apply(root, change)
    after = _pass(root, pairs)
    revert(root, change, original)
    return after, change


def _indexer(root: Path) -> str:
    settings = (
        f"{name}={value}" for name, value in scratch_environment(root).items()
    )
    command = command_for(PYTHON_INDEXER, has_tsconfig=False, has_uv_lock=True)
    return f"{join(('env', *settings))} {command}"


def _indexed(root: Path) -> float:
    started = perf_counter()
    librarian = Librarian.at(root, {INDEXER_ENV: _indexer(root)})
    if librarian is None:
        raise CopyError(root, "no checkout")
    _ = librarian.build_index()
    if librarian.index.built() is None:
        raise CopyError(root, "no SCIP index")
    return perf_counter() - started


def _copy(source: Path, commit: str, work: Path) -> Path:
    bare = Path(init_repository(work / "bare.git", bare=True).path)
    objects = Path(Repository(str(source)).path) / "objects"
    _ = (bare / "objects" / "info" / "alternates").write_text(
        f"{objects}\n", encoding="utf-8"
    )
    return materialise(bare, commit, work / "copy")


def _differences(
    measured_change: Measured, librarian: OrderedSet[Pair]
) -> FrozenList[str]:
    change = measured_change.change
    standards = (
        FrozenOrderedSet(measured_change.rekeyed)
        if change.tracked
        else FrozenOrderedSet[Pair]()
    )
    return FrozenList((
        *(
            f"{change.name}: only the standards re-key {only.check} {only.scope}"
            for only in sorted(standards - librarian)
        ),
        *(
            f"{change.name}: only librarian re-keys {extra.check} {extra.scope}"
            for extra in sorted(librarian - standards)
        ),
    ))


def _compared_at(root: Path, golden: Golden) -> Compared:
    index = _indexed(root)
    before = _pass(root, golden.pairs)
    after = FrozenOrderedDict(
        (change.name, found)
        for found, change in (
            _changed(root, golden.pairs, change) for change in CHANGES
        )
    )
    passes = (before, *after.values())
    differences = FrozenList((
        *(f"no template: {pair.check} {pair.scope}" for pair in before.missing),
        *(
            line
            for measured_change in golden.changes
            if (found := after.get(measured_change.change.name)) is not None
            for line in _differences(measured_change, _rekeyed(before, found))
        ),
    ))
    return Compared(
        differences,
        Timings(
            index,
            sum(found.graph for found in passes),
            sum(found.keying for found in passes),
        ),
    )


def _unavailable(source: Path, commit: str) -> str | None:
    if which("npx") is None:
        return "npx is not on PATH to build the SCIP index"
    if discover_repository(str(source)) is None:
        return f"no standards checkout at {source}"
    if Repository(str(source)).get(commit) is None:
        return f"the standards checkout lacks commit {commit}"
    return None


def compared(source: Path, golden: Golden) -> Compared:
    before = _state(source)
    with TemporaryDirectory() as work:
        root = _copy(source, golden.commit, Path(work))
        found = _compared_at(root, golden)
    unchanged = _state(source) == before
    return Compared(
        FrozenList((
            *found.differences,
            *(() if unchanged else ("the standards checkout changed",)),
        )),
        found.timings,
    )


def _report(found: Compared) -> int:
    timings = found.timings
    lines = (
        *found.differences,
        f"index build: {timings.index:.1f} s",
        f"graph load: {timings.graph:.1f} s",
        f"keying: {timings.keying:.1f} s",
        "differences found" if found.differences else "equal",
    )
    _ = sys.stdout.write("".join(f"{line}\n" for line in lines))
    return 1 if found.differences else 0


def _compare(source: Path) -> int:
    golden = recorded()
    match _unavailable(source, golden.commit):
        case str() as reason:
            _ = sys.stderr.write(f"{reason}\n")
            return 2
        case _:
            return _report(compared(source, golden))


def main(arguments: Sequence[str]) -> int:
    match arguments:
        case ["golden", source, commit]:
            _ = written(Path(source), commit)
        case ["golden", source]:
            _ = written(Path(source), pinned(Path(source)))
        case ["golden"]:
            _ = written(SOURCE, pinned(SOURCE))
        case ["compare"]:
            return _compare(SOURCE)
        case _:
            _ = sys.stderr.write(USAGE)
            return 2
    return 0


if __name__ == "__main__":
    _, *given = sys.argv
    raise SystemExit(main(given))
