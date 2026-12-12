import re
from ast import AST, Import, ImportFrom, parse, walk
from collections.abc import Callable, Container, Mapping, Sequence
from dataclasses import replace
from functools import partial, reduce
from itertools import islice, takewhile
from os import environ
from pathlib import Path
from re import MULTILINE, escape
from shutil import which
from subprocess import run
from sys import argv, stderr, stdout
from tempfile import TemporaryDirectory
from time import monotonic
from typing import Final, final

from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
    OrderedCollection,
    OrderedSet,
)
from std.record import record

from librarian.core.digests import Digest
from librarian.core.settings import config_settings
from librarian.core.symbols import Function
from librarian.core.tree import Language, Role
from librarian.shell.interfaces import library
from librarian.shell.interfaces.library import Keys
from librarian.shell.manifests import read_config
lazy from librarian.core.holds import CheckRun, Read
lazy from librarian.core.keys import Key
lazy from librarian.core.selection import Defines, Selection
lazy from librarian.core.settings import InvalidKeyPath, KeyPath
lazy from librarian.core.symbols import Symbol
lazy from librarian.core.tree import File

RUFF: Final = "ruff"
TYPES: Final = "types"
PYPROJECT: Final = "pyproject.toml"
LOCKFILE: Final = "uv.lock"
PACKAGE: Final = "pytest"
RUFF_TABLE: Final = "[tool.ruff]"
NO_OP: Final = "_ = None"
BODY_EXPECTATION: Final = "only the edited function's ruff and type keys change; its callers' type keys stay put."
RUFF_EXPECTATION: Final = "every ruff key changes; no type key does."
NO_RUFF_VALUE: Final = "no `[tool.ruff]` integer value"
SHOWN: Final = 10
SCRATCH: Final = Path(".librarian/scratch")
USAGE: Final = "usage: uv run python -m tools.pilot <checkout>\n"
NUMBER: Final = re.compile(r"^([\w-]+) = (\d+)$")
NO_SUBJECTS: Final = FrozenOrderedSet[str]()

type CheckKeys = FrozenOrderedDict[str, Key]
type Keyed = FrozenOrderedDict[str, CheckKeys]
type Changes = FrozenOrderedDict[str, FrozenOrderedSet[str]]
type Reads = Callable[[Subject], FrozenList[Read]]


@final
@record
class Subject:
    file: File
    symbol: Symbol

    @property
    def id(self) -> str:
        return str(self.symbol.id)


@final
@record
class RuffConfig:
    pyproject: File
    ignores: bool


@final
@record
class Paths:
    ruff: KeyPath
    ignores: KeyPath


@final
@record
class Outcome:
    check: str
    changed: FrozenOrderedSet[str]
    expected: FrozenOrderedSet[str]

    @property
    def held(self) -> bool:
        return self.changed == self.expected

    @property
    def unexpected(self) -> FrozenOrderedSet[str]:
        return FrozenOrderedSet(
            found for found in self.changed if found not in self.expected
        )

    @property
    def missed(self) -> FrozenOrderedSet[str]:
        return FrozenOrderedSet(
            found for found in self.expected if found not in self.changed
        )


@final
@record
class Step:
    title: str
    expectation: str
    outcomes: FrozenList[Outcome]
    refresh: float
    rekey: float


@final
@record
class Skipped:
    title: str
    reason: str


@final
@record
class Report:
    checkout: str
    revision: str
    files: int
    subjects: int
    opened: float
    keying: FrozenOrderedDict[str, float]
    steps: FrozenList[Step | Skipped]


@final
@record
class Failed:
    reason: str


@final
@record
class Keying:
    keyed: Keyed
    seconds: FrozenOrderedDict[str, float]


@final
@record
class Edit:
    title: str
    expectation: str
    path: str
    text: str
    expected: Changes


@final
@record
class Session:
    root: Path
    keys: Keys
    keying: Keying
    configs: FrozenOrderedDict[str, RuffConfig]
    paths: Paths


@final
@record
class Progress:
    session: Session
    steps: FrozenList[Step | Skipped]


def key_paths() -> Paths | InvalidKeyPath:
    ruff = library.key_path("tool.ruff")
    if isinstance(ruff, library.InvalidKeyPath):
        return ruff
    ignores = library.key_path("tool.ruff.lint.per-file-ignores")
    if isinstance(ignores, library.InvalidKeyPath):
        return ignores
    return Paths(ruff=ruff, ignores=ignores)


def governing[T](path: str, *, configs: Mapping[str, T]) -> T | None:
    *directories, _ = path.split("/")
    candidates = (
        "/".join((*directories[:depth], PYPROJECT))
        for depth in range(len(directories), -1, -1)
    )
    return next(
        (
            found
            for candidate in candidates
            if (found := configs.get(candidate)) is not None
        ),
        None,
    )


def _differing(was: CheckKeys, *, now: CheckKeys) -> FrozenOrderedSet[str]:
    return FrozenOrderedSet(
        subject
        for subject in (*was, *now)
        if was.get(subject) != now.get(subject)
    )


def changed(before: Keyed, *, after: Keyed) -> Changes:
    return FrozenOrderedDict(
        (check, _differing(was, now=after.get(check, FrozenOrderedDict())))
        for check, was in before.items()
    )


def outcomes(found: Changes, *, expected: Changes) -> FrozenList[Outcome]:
    return FrozenList(
        Outcome(
            check=check,
            changed=subjects,
            expected=expected.get(check, NO_SUBJECTS),
        )
        for check, subjects in found.items()
    )


def in_files(
    subjects: Sequence[Subject], *, files: Container[str]
) -> FrozenOrderedSet[str]:
    return FrozenOrderedSet(
        subject.id for subject in subjects if str(subject.file.path) in files
    )


def _imported(node: AST) -> FrozenList[str]:
    match node:
        case Import(names=names):
            return FrozenList(alias.name for alias in names)
        case ImportFrom(module=str() as name, level=0):
            return FrozenList((name,))
        case _:
            return FrozenList()


def _package(name: str) -> str:
    package, _, _ = name.partition(".")
    return package


def imports_module(text: str, *, module: str) -> bool:
    return any(
        _package(name) == module
        for node in walk(parse(text))
        for name in _imported(node)
    )


def _called(name: str, *, texts: Mapping[str, str], outside: str) -> bool:
    pattern = re.compile(rf"\b{escape(name)}\(")
    return any(
        pattern.search(text) is not None
        for path, text in texts.items()
        if path != outside
    )


def _editable(subject: Subject, *, texts: Mapping[str, str]) -> Function | None:
    name = str(subject.symbol.id.qualname)
    outside = str(subject.file.path)
    match subject.symbol:
        case Function(parent=None) as found if (
            subject.file.role == Role.SOURCE
            and _called(name, texts=texts, outside=outside)
        ):
            return found
        case _:
            return None


def called_function(
    subjects: Sequence[Subject], *, texts: Mapping[str, str]
) -> Function | None:
    return next(
        (
            found
            for subject in subjects
            if (found := _editable(subject, texts=texts)) is not None
        ),
        None,
    )


def with_no_op(text: str, *, after: int) -> str:
    lines = text.splitlines(keepends=True)
    *head, last = lines[:after]
    indent = last[: len(last) - len(last.lstrip())]
    ended = last.rstrip("\n")
    return "".join((*head, ended, "\n", indent, NO_OP, "\n", *lines[after:]))


def _bumped_line(line: str) -> str | None:
    match NUMBER.match(line):
        case None:
            return None
        case found:
            key, value = found.groups()
            return f"{key} = {int(value) + 1}"


def _in_table(line: str) -> bool:
    return not line.startswith("[")


def _bumped_in(lines: Sequence[str], *, start: int) -> tuple[int, str] | None:
    table = takewhile(_in_table, islice(lines, start, None))
    return next(
        (
            (index, bumped)
            for index, line in enumerate(table, start=start)
            if (bumped := _bumped_line(line)) is not None
        ),
        None,
    )


def ruff_value_changed(text: str) -> str | None:
    lines = FrozenList(text.split("\n"))
    if RUFF_TABLE not in lines:
        return None
    found = _bumped_in(lines, start=lines.index(RUFF_TABLE) + 1)
    if found is None:
        return None
    index, bumped = found
    return "\n".join((*lines[:index], bumped, *lines[index + 1 :]))


def version_bumped(text: str, *, package: str) -> str | None:
    pattern = re.compile(
        rf'^(name = "{escape(package)}"\nversion = "[^"]+)"', MULTILINE
    )
    bumped, count = pattern.subn(r'\g<1>.post1"', text, count=1)
    return bumped if count else None


def _body(selection: Selection) -> Read:
    return library.Read(selection=selection, aspect=library.Aspect.BODY)


def ruff_reads(
    subject: Subject, *, config: RuffConfig | None, paths: Paths
) -> FrozenList[Read]:
    own = _body(library.One(symbol=subject.symbol))
    match config:
        case None:
            return FrozenList((own,))
        case _:
            governed = library.Exactly(file=config.pyproject)
            settings = _body(library.Settings(of=governed, under=paths.ruff))
            by_path = _body(
                library.ByPath(
                    of=library.Settings(of=governed, under=paths.ignores),
                    files=library.Exactly(file=subject.file),
                )
            )
            return FrozenList(
                (own, settings, by_path) if config.ignores else (own, settings)
            )


def types_reads(subject: Subject, *, within: Defines) -> FrozenList[Read]:
    own = library.One(symbol=subject.symbol)
    return FrozenList((
        _body(own),
        library.Read(
            selection=library.Uses(of=own, within=within),
            aspect=library.Aspect.SIGNATURE,
        ),
        _body(library.Locked(of=own)),
    ))


def run_of(check: str, *, keys: Keys) -> CheckRun:
    return library.CheckRun(
        check=library.CheckName(check),
        scope=library.Scope(path=keys.tree.root.path, part=None),
        pins=FrozenOrderedDict(),
    )


def _tree_files(keys: Keys) -> FrozenList[File]:
    return FrozenList(
        node
        for node in keys.tree.nodes.values()
        if isinstance(node, library.File)
    )


def python_files(keys: Keys) -> FrozenList[File]:
    return FrozenList(
        file for file in _tree_files(keys) if file.language == Language.PYTHON
    )


def subjects_of(keys: Keys) -> FrozenList[Subject]:
    return FrozenList(
        Subject(file=file, symbol=symbol)
        for file in python_files(keys)
        if not isinstance(found := keys.symbols_in(file), library.Untracked)
        for symbol in found
    )


def check_reads(
    keys: Keys, *, configs: Mapping[str, RuffConfig], paths: Paths
) -> FrozenOrderedDict[str, Reads]:
    within = keys.all_symbols

    def ruff(subject: Subject) -> FrozenList[Read]:
        config = governing(str(subject.file.path), configs=configs)
        return ruff_reads(subject, config=config, paths=paths)

    def types(subject: Subject) -> FrozenList[Read]:
        return types_reads(subject, within=within)

    return FrozenOrderedDict(((RUFF, ruff), (TYPES, types)))


def _timed[T](call: Callable[[], T]) -> tuple[T, float]:
    started = monotonic()
    result = call()
    return result, monotonic() - started


def _check_keys(
    keys: Keys, *, check: str, subjects: Sequence[Subject], reads: Reads
) -> CheckKeys:
    checked = run_of(check, keys=keys)
    return FrozenOrderedDict(
        (subject.id, keys.key(checked, reads=reads(subject)))
        for subject in subjects
    )


def keyed(
    keys: Keys, *, configs: Mapping[str, RuffConfig], paths: Paths
) -> Keying:
    subjects = subjects_of(keys)
    checks = check_reads(keys, configs=configs, paths=paths)
    timed = FrozenList(
        (
            check,
            _timed(
                partial(
                    _check_keys,
                    keys,
                    check=check,
                    subjects=subjects,
                    reads=reads,
                )
            ),
        )
        for check, reads in checks.items()
    )
    return Keying(
        keyed=FrozenOrderedDict((check, found) for check, (found, _) in timed),
        seconds=FrozenOrderedDict(
            (check, seconds) for check, (_, seconds) in timed
        ),
    )


def _seconds(value: float) -> str:
    return f"{value:.1f} s"


def _listed(subjects: OrderedSet[str]) -> str:
    shown = ", ".join(f"`{subject}`" for subject in islice(subjects, SHOWN))
    rest = len(subjects) - SHOWN
    return f"{shown} and {rest} more" if rest > 0 else shown


def _detail(label: str, *, subjects: OrderedSet[str]) -> FrozenList[str]:
    return (
        FrozenList((f"  - {label}: {_listed(subjects)}",))
        if subjects
        else FrozenList()
    )


def _outcome_lines(outcome: Outcome) -> FrozenList[str]:
    verdict = "held" if outcome.held else "**failed**"
    shown = outcome.changed if len(outcome.changed) <= SHOWN else NO_SUBJECTS
    counts = f"{len(outcome.changed)} changed, {len(outcome.expected)} expected"
    return FrozenList((
        f"- {outcome.check}: {counts}: {verdict}",
        *_detail("changed", subjects=shown),
        *_detail("unexpected", subjects=outcome.unexpected),
        *_detail("missed", subjects=outcome.missed),
    ))


def _step_lines(index: int, *, step: Step | Skipped) -> FrozenList[str]:
    match step:
        case Skipped(title=title, reason=reason):
            return FrozenList((
                f"### {index}. {title}",
                "",
                f"Skipped: {reason}.",
                "",
            ))
        case _:
            timing = f"Refresh {_seconds(step.refresh)}, keying again {_seconds(step.rekey)}."
            return FrozenList((
                f"### {index}. {step.title}",
                "",
                f"Expectation: {step.expectation}",
                "",
                *(
                    line
                    for outcome in step.outcomes
                    for line in _outcome_lines(outcome)
                ),
                "",
                timing,
                "",
            ))


def _verdict(step: Step | Skipped) -> str:
    match step:
        case Skipped():
            return "skipped"
        case _:
            held = all(outcome.held for outcome in step.outcomes)
            return "held" if held else "**failed**"


def render(report: Report) -> str:
    keying = ", ".join(
        f"{check} {_seconds(seconds)}"
        for check, seconds in report.keying.items()
    )
    summary = f"{report.files} Python files, {report.subjects} subjects. Open {_seconds(report.opened)}; full keying: {keying}."
    return "\n".join((
        f"## Key pilot on `{report.checkout}` at {report.revision}",
        "",
        summary,
        "",
        "| Edit | Expectation |",
        "|---|---|",
        *(
            f"| {index}. {step.title} | {_verdict(step)} |"
            for index, step in enumerate(report.steps, start=1)
        ),
        "",
        *(
            line
            for index, step in enumerate(report.steps, start=1)
            for line in _step_lines(index, step=step)
        ),
    ))


def _ruff_config(
    pyproject: File, *, root: Path, paths: Paths
) -> RuffConfig | None:
    text = (root / str(pyproject.path)).read_text()
    match read_config(pyproject.path, text=text):
        case None:
            return None
        case value:
            settings = config_settings(value, content=Digest(""))
            ignores = any(found.overlaps(paths.ignores) for found in settings)
            return RuffConfig(pyproject=pyproject, ignores=ignores)


def _ruff_configs(
    keys: Keys, *, root: Path, paths: Paths
) -> FrozenOrderedDict[str, RuffConfig]:
    return FrozenOrderedDict(
        (str(file.path), config)
        for file in _tree_files(keys)
        if file.path.name == PYPROJECT
        and (config := _ruff_config(file, root=root, paths=paths)) is not None
    )


def _texts(root: Path, *, files: Sequence[File]) -> FrozenOrderedDict[str, str]:
    return FrozenOrderedDict(
        (str(file.path), (root / str(file.path)).read_text()) for file in files
    )


def _body_edit(
    root: Path, *, subjects: Sequence[Subject], texts: Mapping[str, str]
) -> Edit | Skipped:
    title = "Body edit"
    match called_function(subjects, texts=texts):
        case None:
            return Skipped(title=title, reason="no called top-level function")
        case target:
            path = str(target.id.path)
            own = FrozenOrderedSet((str(target.id),))
            text = (root / path).read_text()
            return Edit(
                title=f"{title} of `{target.id}`",
                expectation=BODY_EXPECTATION,
                path=path,
                text=with_no_op(text, after=target.span.end.line),
                expected=FrozenOrderedDict(((RUFF, own), (TYPES, own))),
            )


def _ruff_edited(
    root: Path, *, configs: OrderedCollection[str]
) -> tuple[str, str] | None:
    return next(
        (
            (path, text)
            for path in configs
            if (text := ruff_value_changed((root / path).read_text()))
            is not None
        ),
        None,
    )


def _ruff_edit(
    root: Path, *, configs: OrderedCollection[str], subjects: Sequence[Subject]
) -> Edit | Skipped:
    title = "`tool.ruff` value"
    match _ruff_edited(root, configs=configs):
        case (path, text):
            every = FrozenOrderedSet(subject.id for subject in subjects)
            return Edit(
                title=f"{title} in `{path}`",
                expectation=RUFF_EXPECTATION,
                path=path,
                text=text,
                expected=FrozenOrderedDict((
                    (RUFF, every),
                    (TYPES, NO_SUBJECTS),
                )),
            )
        case _:
            return Skipped(title=title, reason=NO_RUFF_VALUE)


def _lock_edit(
    root: Path, *, subjects: Sequence[Subject], texts: Mapping[str, str]
) -> Edit | Skipped:
    title = f"`{PACKAGE}` version in `{LOCKFILE}`"
    match version_bumped((root / LOCKFILE).read_text(), package=PACKAGE):
        case None:
            return Skipped(title=title, reason=f"no `{PACKAGE}` entry")
        case text:
            importers = FrozenOrderedSet(
                path
                for path, found in texts.items()
                if imports_module(found, module=PACKAGE)
            )
            expectation = f"only the type keys of subjects in the {len(importers)} files importing `{PACKAGE}` change."
            return Edit(
                title=title,
                expectation=expectation,
                path=LOCKFILE,
                text=text,
                expected=FrozenOrderedDict((
                    (RUFF, NO_SUBJECTS),
                    (TYPES, in_files(subjects, files=importers)),
                )),
            )


def _applied(progress: Progress, *, edit: Edit) -> Progress | Failed:
    session = progress.session
    _ = (session.root / edit.path).write_text(edit.text)
    refreshed, refresh = _timed(session.keys.refreshed)
    match refreshed:
        case Keys():
            keying, rekey = _timed(
                partial(
                    keyed,
                    refreshed,
                    configs=session.configs,
                    paths=session.paths,
                )
            )
            found = changed(session.keying.keyed, after=keying.keyed)
            step = Step(
                title=edit.title,
                expectation=edit.expectation,
                outcomes=outcomes(found, expected=edit.expected),
                refresh=refresh,
                rekey=rekey,
            )
            return Progress(
                session=replace(session, keys=refreshed, keying=keying),
                steps=FrozenList((*progress.steps, step)),
            )
        case _:
            return Failed(reason=f"refresh failed: {refreshed}")


def _advanced(
    progress: Progress | Failed, edit: Edit | Skipped
) -> Progress | Failed:
    match (progress, edit):
        case (Progress() as current, Skipped() as skipped):
            return Progress(
                session=current.session,
                steps=FrozenList((*current.steps, skipped)),
            )
        case (Progress() as current, Edit() as applied):
            return _applied(current, edit=applied)
        case _:
            return progress


def _command(*arguments: str, cwd: Path) -> str:
    program, *rest = arguments
    environment = FrozenOrderedDict(
        (name, value)
        for name, value in environ.items()
        if name != "VIRTUAL_ENV"
    )
    return run(
        (which(program) or program, *rest),
        cwd=cwd,
        env=environment,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


def _edits(
    root: Path, *, keys: Keys, configs: OrderedCollection[str]
) -> FrozenList[Edit | Skipped]:
    subjects = subjects_of(keys)
    texts = _texts(root, files=python_files(keys))
    return FrozenList((
        _body_edit(root, subjects=subjects, texts=texts),
        _ruff_edit(root, configs=configs, subjects=subjects),
        _lock_edit(root, subjects=subjects, texts=texts),
    ))


def _piloted(
    session: Session, *, checkout: str, opened: float
) -> Report | Failed:
    edits = _edits(session.root, keys=session.keys, configs=session.configs)
    start: Progress | Failed = Progress(session=session, steps=FrozenList())
    match reduce(_advanced, edits, start):
        case Progress(steps=steps):
            revision = _command(
                "git", "rev-parse", "--short", "HEAD", cwd=session.root
            )
            return Report(
                checkout=checkout,
                revision=revision,
                files=len(python_files(session.keys)),
                subjects=len(subjects_of(session.keys)),
                opened=opened,
                keying=session.keying.seconds,
                steps=steps,
            )
        case failed:
            return failed


def pilot(root: Path, *, checkout: str) -> Report | Failed:
    _ = _command("uv", "sync", "--frozen", "--all-packages", "-q", cwd=root)
    found = key_paths()
    opened, seconds = _timed(partial(Keys.at, root))
    match (found, opened):
        case (Paths() as paths, Keys() as keys):
            configs = _ruff_configs(keys, root=root, paths=paths)
            session = Session(
                root=root,
                keys=keys,
                keying=keyed(keys, configs=configs, paths=paths),
                configs=configs,
                paths=paths,
            )
            return _piloted(session, checkout=checkout, opened=seconds)
        case _:
            return Failed(reason=f"cannot key {root}: {found}, {opened}")


def _cloned(source: Path) -> Report | Failed:
    SCRATCH.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=SCRATCH) as scratch:
        root = Path(scratch).resolve() / source.name
        clone = ("git", "clone", "-q", "--local", str(source), str(root))
        _ = _command(*clone, cwd=Path(scratch))
        return pilot(root, checkout=source.name)


def main(arguments: Sequence[str]) -> int:
    match arguments:
        case [checkout]:
            result = _cloned(Path(checkout).resolve())
            match result:
                case Report():
                    _ = stdout.write(render(result))
                    return 0
                case _:
                    _ = stderr.write(f"{result.reason}\n")
                    return 1
        case _:
            _ = stderr.write(USAGE)
            return 2


if __name__ == "__main__":
    raise SystemExit(main(argv[1:]))
