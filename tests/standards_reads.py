from dataclasses import dataclass, field
from enum import StrEnum, auto
from hashlib import sha256
from pathlib import PurePosixPath
from typing import Final, final
lazy from collections.abc import Callable, Sequence

from ordered.types import FrozenList, FrozenOrderedDict, FrozenOrderedSet

from librarian.core.keys import (
    CheckName,
    Digest,
    InputName,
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
    OfLanguage,
    OfRole,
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
    parse_path,
)
lazy from librarian.core.selection import Selection

WHOLE: Final = "."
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
PYPROJECT: Final = "pyproject.toml"
EXCEPTIONS: Final = "exceptions.toml"
SUITES_FILE: Final = "checks.toml"
LOCK: Final = "uv.lock"
PINS_FILE: Final = "tools.env"
CONFIG: Final = "sgconfig.yml"
GLOSSARY: Final = "GLOSSARY.md"
SCRIPT: Final = "#!"
NOTHING: Final[Selection] = Union(FrozenList())
NO_LINKS: Final = ImportGraph(FrozenOrderedDict(), FrozenOrderedDict())
JAVASCRIPT: Final = FrozenList(
    f"**/*.{extension}" for extension in ("js", "mjs", "cjs", "jsx")
)
UNREAD: Final = FrozenList(("**/LICENSE*", "**/COPYING*"))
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
    globbed: FrozenList[str] = field(default_factory=FrozenList[str])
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
            FrozenList((f"**/{PYPROJECT}",)),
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


def _relative(folder: str, file: File) -> PurePosixPath:
    whole = PurePosixPath(*file.path.parts)
    return whole if folder == WHOLE else whole.relative_to(folder)


def _globbed(
    standing: Standing, folder: str, globs: Sequence[str]
) -> Selection:
    return Union(
        FrozenList(
            Exactly(file)
            for file in _files(standing, _under(standing, folder))
            if any(_relative(folder, file).full_match(glob) for glob in globs)
        )
    )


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


def _named(file: File, name: str) -> bool:
    return next(reversed(file.path.parts), None) == name


def _configs(standing: Standing, folder: str) -> FrozenList[str]:
    return FrozenList(
        str(PurePosixPath(*file.path.parts).parent)
        for file in _files(standing, _owned(standing, folder))
        if _named(file, CONFIG)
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
        _globbed(standing, folder.path, JAVASCRIPT),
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
            _globbed(standing, WHOLE, (f"**/{PYPROJECT}",)),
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
        str(PurePosixPath(*file.path.parts).parent)
        for file in _files(standing, _owned(standing, folder))
        if file != own and _named(file, GLOSSARY)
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
                        _both(owned, _globbed(standing, WHOLE, ("**/*.svg",))),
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
        _globbed(standing, folder.path, UNREAD),
    )
    keyed = Minus(tests, _globbed(standing, folder.path, ("**/conftest.py",)))
    target = _exactly(standing, _inside(folder.path, module))
    return Templated(
        CheckName("mutation"),
        _scoped(folder, module),
        _reads(
            standing,
            folder,
            _union(
                Minus(_whole(standing, folder), _union(sources, keyed, unread)),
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
    rules = FrozenList(
        PurePosixPath(*file.path.parts)
        for file in _files(
            standing, _globbed(standing, config, ("rules/*.yml",))
        )
    )
    named = Union(
        FrozenList(
            found
            for each in rules
            for found in (
                _exactly(standing, str(each)),
                _exactly(standing, _case_of(each)),
            )
        )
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
                        _globbed(standing, WHOLE, suite.globbed),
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
