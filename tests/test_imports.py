from typing import Final

from std.collections import FrozenList, FrozenOrderedDict, FrozenOrderedSet

from librarian.core.graph import SymbolImport, file_imports
from librarian.core.imports import (
    Anchor,
    ImportedPath,
    importable,
    imported_paths,
)
from librarian.core.packages import NO_PACKAGES, PackageGraph, package_graph
from librarian.core.selection import FileImport
from librarian.core.tree import file_tree
from librarian.shell.manifests import read_manifest
from tests.support import repo_path, symbol

FILES: Final = (
    "pkg/src/pkg/__init__.py",
    "pkg/src/pkg/a.py",
    "pkg/src/pkg/b.py",
    "pkg/src/pkg/sub/__init__.py",
    "pkg/src/pkg/sub/c.py",
    "pkg/tests/test_a.py",
    "pkg/tests/support.py",
    "other/types.py",
)
SCRIPT: Final = """\
import { f } from "./b.js";
import g from "./lib";
import "../c";
import h from "c";
"""
RUST: Final = """\
use crate::c::{f, g as h};
use super::d::*;
use self::x;
use util::e::k;
extern crate std;
"""
APP: Final = "packages/app/a.ts"
APP_SOURCE: Final = """\
import { f } from "@w/core";
import "@w/shell";
import "@w/ui";
import "@w/ui/widgets";
import "kit/sub";
import "effect";
"""
WORKSPACE: Final = FrozenOrderedDict({
    "package.json": '{"name": "root", "workspaces": ["packages/*"]}',
    "packages/core/package.json": '{"name": "@w/core", "exports": "./src/index.ts"}',
    "packages/core/src/index.ts": "",
    "packages/shell/package.json": '{"name": "@w/shell", "main": "./main.ts"}',
    "packages/shell/main.ts": "",
    "packages/ui/package.json": '{"name": "@w/ui", "types": "./dist/ui.d.ts"}',
    "packages/ui/src/index.ts": "",
    "packages/ui/widgets/index.tsx": "",
    "packages/kit/package.json": '{"name": "kit", "exports": {"./sub": {"import": "./lib/sub.js"}}}',
    "packages/kit/lib/sub.js": "",
    APP: APP_SOURCE,
})


def _reach(path: str, source: str) -> FrozenOrderedSet[str]:
    found = importable(
        imported_paths(path, source=source.encode()),
        files=FILES,
        packages=NO_PACKAGES,
    )
    return found.get(path, FrozenOrderedSet[str]())


def test_absolute_python_imports_resolve_within_source_roots() -> None:
    assert _reach(
        "pkg/tests/test_a.py",
        "import types\nfrom pkg.sub import c\nfrom tests.support import x\n",
    ) == FrozenOrderedSet((
        "pkg/src/pkg/__init__.py",
        "pkg/src/pkg/sub/__init__.py",
        "pkg/src/pkg/sub/c.py",
        "pkg/tests/support.py",
    ))


def test_relative_python_imports_resolve_from_the_package() -> None:
    assert _reach(
        "pkg/src/pkg/sub/c.py", "from ..b import f\nfrom . import g\n"
    ) == FrozenOrderedSet((
        "pkg/src/pkg/__init__.py",
        "pkg/src/pkg/b.py",
        "pkg/src/pkg/sub/__init__.py",
    ))


def test_a_package_directory_is_not_a_source_root() -> None:
    assert _reach("pkg/src/pkg/a.py", "import b\n") == FrozenOrderedSet()


def test_relative_script_imports_resolve_with_or_without_an_extension() -> None:
    files = ("web/a.ts", "web/b.ts", "web/lib/index.tsx", "c.ts")
    found = importable(
        imported_paths("web/a.ts", source=SCRIPT.encode()),
        files=files,
        packages=NO_PACKAGES,
    )
    assert found == FrozenOrderedDict({
        "web/a.ts": FrozenOrderedSet(("web/b.ts", "web/lib/index.tsx", "c.ts"))
    })


def test_rust_uses_resolve_against_the_crate_and_its_modules() -> None:
    files = (
        "core/src/lib.rs",
        "core/src/a/mod.rs",
        "core/src/a/b.rs",
        "core/src/c.rs",
        "core/src/a/d.rs",
        "util/src/lib.rs",
        "util/src/e.rs",
    )
    found = importable(
        imported_paths("core/src/a/b.rs", source=RUST.encode()),
        files=files,
        packages=NO_PACKAGES,
    )
    assert found == FrozenOrderedDict({
        "core/src/a/b.rs": FrozenOrderedSet((
            "core/src/lib.rs",
            "core/src/c.rs",
            "core/src/a/d.rs",
            "core/src/a/mod.rs",
            "core/src/a/b.rs",
            "util/src/lib.rs",
            "util/src/e.rs",
        ))
    })


def _workspace() -> PackageGraph:
    found = (
        read_manifest(repo_path(path), text=text)
        for path, text in WORKSPACE.items()
    )
    match package_graph(
        FrozenList(manifest for manifest in found if manifest is not None),
        tree=file_tree(FrozenList(map(repo_path, WORKSPACE))),
    ):
        case PackageGraph() as packages:
            return packages
        case _:
            return NO_PACKAGES


def test_workspace_package_imports_resolve_to_their_entry_files() -> None:
    found = importable(
        imported_paths(APP, source=APP_SOURCE.encode()),
        files=FrozenList(WORKSPACE),
        packages=_workspace(),
    )
    assert found == FrozenOrderedDict({
        APP: FrozenOrderedSet((
            "packages/core/src/index.ts",
            "packages/shell/main.ts",
            "packages/ui/src/index.ts",
            "packages/ui/widgets/index.tsx",
            "packages/kit/lib/sub.js",
        ))
    })


def test_a_file_without_a_grammar_imports_nothing() -> None:
    assert imported_paths("notes.txt", source=b"import a\n") == FrozenList()


def test_a_name_links_only_to_its_own_file_or_what_it_can_import() -> None:
    a, d = repo_path("a.py"), repo_path("d.py")
    run = symbol("b.py::run")
    names = (
        SymbolImport(path=a, target=symbol("a.py::own")),
        SymbolImport(path=a, target=run),
        SymbolImport(path=a, target=symbol("c.py::run")),
        SymbolImport(path=d, target=run),
    )
    reach = FrozenOrderedDict({"a.py": FrozenOrderedSet(("b.py",))})
    assert file_imports(names, reach=reach) == FrozenList((
        FileImport(path="a.py", target="a.py"),
        FileImport(path="a.py", target="b.py"),
    ))


ALIASED: Final = """\
from pkg import a as alias
from pkg.sub.c import run


def test_alias() -> None:
    from pkg import b as other
"""


def test_aliased_module_imports_link_their_module_files() -> None:
    path = "pkg/tests/test_a.py"
    reach = importable(
        imported_paths(path, source=ALIASED.encode()),
        files=FILES,
        packages=NO_PACKAGES,
    )
    assert file_imports((), reach=reach) == FrozenList((
        FileImport(path=path, target="pkg/src/pkg/__init__.py"),
        FileImport(path=path, target="pkg/src/pkg/a.py"),
        FileImport(path=path, target="pkg/src/pkg/b.py"),
        FileImport(path=path, target="pkg/src/pkg/sub/__init__.py"),
        FileImport(path=path, target="pkg/src/pkg/sub/c.py"),
    ))


def test_imported_paths_name_each_candidate_once() -> None:
    found = imported_paths("a.py", source=b"import b\nimport b\n")
    assert found == FrozenList((
        ImportedPath(path="a.py", target="b.py", anchor=Anchor.SOURCES),
        ImportedPath(
            path="a.py", target="b/__init__.py", anchor=Anchor.SOURCES
        ),
    ))
