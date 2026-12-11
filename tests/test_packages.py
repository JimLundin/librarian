from typing import Final
lazy from collections.abc import Mapping

from std.collections import FrozenList, FrozenOrderedDict, FrozenOrderedSet

from librarian.core.packages import PackageGraph, PackageName, package_graph
from librarian.core.selection import (
    Closure,
    Dependencies,
    Dependents,
    Exactly,
    Graph,
    Selection,
    files_of,
    import_graph,
    select,
)
from librarian.core.tree import FileTree, file_tree
from librarian.shell.manifests import read_manifest
from tests.support import repo_path, tracked_file

CARGO: Final = FrozenOrderedDict({
    "Cargo.toml": """
[workspace]
members = ["crates/*"]
[workspace.dependencies]
core = { path = "crates/core" }
serde = "1"
""",
    "crates/app/Cargo.toml": """
[package]
name = "app"
[dependencies]
core.workspace = true
serde.workspace = true
[dev-dependencies]
testing = { path = "../testing" }
""",
    "crates/app/src/main.rs": "",
    "crates/core/Cargo.toml": """
[package]
name = "core"
[target.'cfg(unix)'.build-dependencies]
base = { path = "../base", version = "1" }
""",
    "crates/core/src/lib.rs": "",
    "crates/base/Cargo.toml": '[package]\nname = "base"\n',
    "crates/base/src/lib.rs": "",
    "crates/testing/Cargo.toml": '[package]\nname = "testing"\n',
    "crates/testing/src/lib.rs": "",
    "crates/testing/fixture/Cargo.toml": '[package]\nname = "fixture"\n',
    "crates/testing/fixture/src/lib.rs": "",
})
UV: Final = FrozenOrderedDict({
    "pyproject.toml": """
[tool.uv.workspace]
members = ["packages/*"]
[tool.uv.sources]
kit = { workspace = true }
""",
    "packages/app/pyproject.toml": """
[project]
name = "app"
dependencies = ["Lib_Core>=1", "pydantic", "vendored"]
[dependency-groups]
dev = ["kit", {include-group = "other"}]
[tool.uv.sources]
lib-core = { workspace = true }
vendored = { path = "../../vendor/vendored" }
""",
    "packages/app/src/app/__init__.py": "",
    "packages/lib-core/pyproject.toml": '[project]\nname = "lib-core"\n',
    "packages/lib-core/src/lib_core/__init__.py": "",
    "packages/kit/pyproject.toml": '[project]\nname = "kit"\ndependencies = ["lib-core"]\n',
    "packages/kit/src/kit/__init__.py": "",
    "vendor/vendored/pyproject.toml": '[project]\nname = "vendored"\n',
    "vendor/vendored/vendored.py": "",
})
NPM: Final = FrozenOrderedDict({
    "package.json": '{"name": "root", "workspaces": ["packages/*"]}',
    "packages/ui/package.json": '{"name": "@w/ui", "dependencies": {"@w/core": "*", "react": "19"}, "devDependencies": {"@w/test": "*"}}',
    "packages/ui/src/index.ts": "",
    "packages/core/package.json": '{"name": "@w/core", "scripts": {"build": "tsc"}}',
    "packages/core/src/index.ts": "",
    "packages/test/package.json": '{"name": "@w/test"}',
})


def _tree(sources: Mapping[str, str]) -> FileTree:
    return file_tree(FrozenList(repo_path(path) for path in sources))


def _packages(sources: Mapping[str, str]) -> PackageGraph:
    return package_graph(
        FrozenList(
            manifest
            for path, text in sources.items()
            if (manifest := read_manifest(repo_path(path), text=text))
            is not None
        ),
        tree=_tree(sources),
    )


def _depends(sources: Mapping[str, str]) -> FrozenList[str]:
    return FrozenList(
        sorted(
            " ".join((name, "->", *sorted(targets)))
            for name, targets in _packages(sources).depends.items()
        )
    )


def _selected(
    sources: Mapping[str, str], selection: Selection
) -> FrozenList[str]:
    tree = _tree(sources)
    graph = Graph.of(
        import_graph((), tree=tree),
        symbols=(),
        edges=(),
        packages=_packages(sources),
    )
    return FrozenList(
        sorted(
            str(file.path)
            for file in files_of(select(selection, tree=tree, graph=graph))
        )
    )


def _manifest(sources: Mapping[str, str], path: str) -> Exactly:
    return Exactly(file=tracked_file(_tree(sources), path))


def test_cargo_depends_on_path_and_workspace_crates_in_every_table() -> None:
    assert _depends(CARGO) == FrozenList((
        "app -> core testing",
        "base ->",
        "core -> base",
        "fixture ->",
        "testing ->",
    ))


def test_uv_depends_on_members_its_own_or_the_root_sources_name() -> None:
    assert _depends(UV) == FrozenList((
        "app -> kit lib-core vendored",
        "kit ->",
        "lib-core ->",
        "vendored ->",
    ))


def test_npm_depends_on_workspace_packages_it_names() -> None:
    assert _depends(NPM) == FrozenList((
        "@w/core ->",
        "@w/test ->",
        "@w/ui -> @w/core @w/test",
        "root ->",
    ))


def test_a_package_keeps_its_root_and_manifest() -> None:
    package = _packages(CARGO).packages[PackageName("core")]
    assert (str(package.root.path), str(package.manifest.path)) == (
        "crates/core",
        "crates/core/Cargo.toml",
    )


def test_closure_of_dependencies_gives_every_package_it_reaches() -> None:
    assert _selected(
        CARGO,
        Closure(
            step=Dependencies(of=_manifest(CARGO, "crates/app/Cargo.toml"))
        ),
    ) == FrozenList((
        "crates/base/Cargo.toml",
        "crates/base/src/lib.rs",
        "crates/core/Cargo.toml",
        "crates/core/src/lib.rs",
        "crates/testing/Cargo.toml",
        "crates/testing/src/lib.rs",
    ))


def test_dependencies_take_one_step() -> None:
    assert _selected(
        CARGO, Dependencies(of=_manifest(CARGO, "crates/app/src/main.rs"))
    ) == FrozenList((
        "crates/core/Cargo.toml",
        "crates/core/src/lib.rs",
        "crates/testing/Cargo.toml",
        "crates/testing/src/lib.rs",
    ))


def test_dependents_select_the_packages_that_depend_on_one() -> None:
    assert _selected(
        UV, Dependents(of=_manifest(UV, "packages/lib-core/pyproject.toml"))
    ) == FrozenList((
        "packages/app/pyproject.toml",
        "packages/app/src/app/__init__.py",
    ))


def test_files_outside_every_package_seed_nothing() -> None:
    assert not _selected(
        UV, Closure(step=Dependencies(of=_manifest(UV, "pyproject.toml")))
    )


def test_the_nearest_package_keeps_a_shared_name() -> None:
    sources = FrozenOrderedDict({
        **CARGO,
        "fixtures/deep/core/Cargo.toml": '[package]\nname = "core"\n',
    })
    graph = _packages(sources)
    assert (
        str(graph.packages[PackageName("core")].root.path),
        graph.depends[PackageName("app")],
    ) == (
        "crates/core",
        FrozenOrderedSet(map(PackageName, ("core", "testing"))),
    )


def test_a_malformed_manifest_declares_no_package() -> None:
    assert read_manifest(repo_path("Cargo.toml"), text="[package") is None
