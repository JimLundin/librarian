from dataclasses import dataclass
from typing import Final, final
lazy from pathlib import Path

import pytest
from ordered.types import FrozenList

from librarian.core.selection import (
    Exactly,
    ImportedBy,
    Imports,
    OfRole,
    Under,
    Union,
    import_graph,
    select,
)
from librarian.core.tree import File, FileTree, Role
from tests.scip_fixtures import doc, index, occ
from tests.support import init, librarian_at, stage, tracked_file, write_index
lazy from librarian.core.selection import Selection
lazy from librarian.shell.application import Librarian


@final
@dataclass(frozen=True, slots=True)
class Language:
    suffix: str
    imports: str
    signature: str
    body: str
    end: str


@final
@dataclass(frozen=True, slots=True)
class Module:
    name: str
    imported: str | None


LANGUAGES: Final = (
    Language(
        ".py", "from {0} import {0}_fn", "def {0}_fn():", "    return {0}", ""
    ),
    Language(
        ".ts",
        'import {{ {0}_fn }} from "{1}{0}";',
        "export function {0}_fn(): number {{",
        "  return {0};",
        "}",
    ),
    Language(
        ".rs",
        "use crate::{0}::{0}_fn;",
        "pub fn {0}_fn() -> i32 {{",
        "    {0}",
        "}",
    ),
)
MODULES: Final = (
    Module("a", "b"),
    Module("b", "c"),
    Module("c", None),
    Module("tests/reach", "c"),
    Module("tests/other", None),
)


def _short(module: Module) -> str:
    _, _, name = module.name.rpartition("/")
    return name


def _relative(module: Module) -> str:
    return "../" * module.name.count("/") or "./"


def _lines(language: Language, module: Module) -> tuple[str, str, str]:
    match module.imported:
        case None:
            head, value = "", "1"
        case imported:
            head = language.imports.format(imported, _relative(module))
            value = f"{imported}_fn()"
    return (
        head,
        language.signature.format(_short(module)),
        language.body.format(value),
    )


def _source(language: Language, module: Module) -> str:
    head, signature, body = _lines(language, module)
    return f"{head}\n\n{signature}\n{body}\n{language.end}\n"


def _occurrence(text: str, line: int, name: str, *, definition: bool) -> bytes:
    column = text.index(name)
    return occ(
        f"scip . pkg {name}().",
        (line, column, column + len(name)),
        definition=definition,
    )


def _uses(language: Language, module: Module) -> FrozenList[bytes]:
    head, _, body = _lines(language, module)
    match module.imported:
        case None:
            return FrozenList()
        case imported:
            name = f"{imported}_fn"
            return FrozenList((
                _occurrence(head, 0, name, definition=False),
                _occurrence(body, 3, name, definition=False),
            ))


def _document(language: Language, module: Module) -> bytes:
    _, signature, _ = _lines(language, module)
    defined = _occurrence(signature, 2, f"{_short(module)}_fn", definition=True)
    return doc(
        f"{module.name}{language.suffix}", defined, *_uses(language, module)
    )


def _repo(root: Path, language: Language, *, indexed: bool) -> Path:
    root.mkdir()
    init(root)
    (root / "tests").mkdir()
    for module in MODULES:
        _ = (root / f"{module.name}{language.suffix}").write_text(
            _source(language, module), encoding="utf-8"
        )
    stage(root)
    if indexed:
        write_index(
            root, index(*(_document(language, module) for module in MODULES))
        )
    return root


def _files(tree: FileTree, language: Language, *names: str) -> FrozenList[File]:
    return FrozenList(
        tracked_file(tree, f"{name}{language.suffix}") for name in names
    )


def _selected(found: Librarian, selection: Selection) -> FrozenList[File]:
    tree = found.checkout.tree()
    assert isinstance(tree, FileTree)
    _ = found.refresh()
    return FrozenList(
        select(selection, tree, import_graph(found.graph.file_imports(), tree))
    )


@pytest.mark.parametrize("language", LANGUAGES)
@pytest.mark.parametrize("indexed", [True, False])
def test_imports_follow_imports_in_every_language(
    tmp_path: Path, language: Language, *, indexed: bool
) -> None:
    found = librarian_at(_repo(tmp_path / "repo", language, indexed=indexed))
    tree = found.checkout.tree()
    assert isinstance(tree, FileTree)
    first = Exactly(tracked_file(tree, f"a{language.suffix}"))
    everything = Under(tree.root)
    closure = Union(FrozenList((first, Imports(first, everything))))
    assert _selected(found, closure) == _files(tree, language, "a", "b", "c")
    assert _selected(
        found, OfRole(ImportedBy(closure, everything), Role.TEST)
    ) == _files(tree, language, "tests/reach")


def test_a_name_links_only_to_files_the_caller_imports(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    root.mkdir()
    init(root)
    sources = (
        (
            "a.py",
            "from b import run\n\n\ndef main():\n    return run(shared())\n",
        ),
        ("b.py", "def run(x):\n    return x\n"),
        ("c.py", "def shared():\n    return 1\n"),
    )
    for name, source in sources:
        _ = (root / name).write_text(source, encoding="utf-8")
    stage(root)
    found = librarian_at(root)
    tree = found.checkout.tree()
    assert isinstance(tree, FileTree)
    assert _selected(
        found, Imports(Exactly(tracked_file(tree, "a.py")), Under(tree.root))
    ) == FrozenList((tracked_file(tree, "b.py"),))
