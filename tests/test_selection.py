from itertools import islice
from typing import Final
lazy from collections.abc import Sequence

from hypothesis import given
from hypothesis import strategies as st
from standards_runtime.collections import FrozenList, FrozenOrderedSet

from librarian.core.selection import (
    Closure,
    Exactly,
    FileImport,
    Graph,
    ImportedBy,
    ImportGraph,
    Imports,
    Minus,
    Named,
    OfLanguage,
    OfRole,
    Prefix,
    Prefixed,
    Selection,
    Suffix,
    Suffixed,
    Under,
    Union,
    files_of,
    import_graph,
    package_inits,
    select,
)
from librarian.core.tree import (
    Directory,
    File,
    FileTree,
    Language,
    Role,
    Segment,
    file_tree,
)
from tests.support import repo_path, tracked_directory, tracked_file

TRACKED: Final = FrozenList((
    "README.md",
    "lib/d.py",
    "src/a.py",
    "src/b.py",
    "src/c.py",
    "src/e.py",
    "src/x.rs",
    "tests/helpers.py",
    "tests/test_a.py",
    "tests/test_helpers.py",
    "tests/test_other.py",
))
IMPORTS: Final = FrozenList((
    FileImport("src/a.py", "src/b.py"),
    FileImport("src/b.py", "src/c.py"),
    FileImport("src/c.py", "lib/d.py"),
    FileImport("lib/d.py", "src/e.py"),
    FileImport("tests/test_a.py", "src/a.py"),
    FileImport("tests/helpers.py", "src/b.py"),
    FileImport("tests/test_helpers.py", "tests/helpers.py"),
    FileImport("tests/test_other.py", "lib/d.py"),
))
TREE: Final = file_tree(FrozenList(repo_path(text) for text in TRACKED))
GRAPH: Final = import_graph(IMPORTS, TREE)
ROOT_DIRECTORY: Final = TREE.root
SOURCE: Final = tracked_directory(TREE, "src")


def _file(text: str) -> File:
    return tracked_file(TREE, text)


def _exactly(text: str) -> Exactly:
    return Exactly(_file(text))


def _files(*texts: str) -> FrozenList[File]:
    return FrozenList(_file(text) for text in texts)


def _selected(
    selection: Selection, tree: FileTree = TREE, graph: ImportGraph = GRAPH
) -> FrozenList[File]:
    return FrozenList(
        files_of(select(selection, tree, Graph.of(graph, (), ())))
    )


def test_under_selects_every_file_below_the_directory() -> None:
    assert _selected(Under(SOURCE)) == _files(
        "src/a.py", "src/b.py", "src/c.py", "src/e.py", "src/x.rs"
    )


def test_exactly_selects_the_one_file() -> None:
    assert _selected(_exactly("src/b.py")) == _files("src/b.py")


def test_of_language_keeps_the_files_in_that_language() -> None:
    assert _selected(
        OfLanguage(Under(ROOT_DIRECTORY), Language.RUST)
    ) == _files("src/x.rs")


def test_of_role_keeps_the_files_in_that_role() -> None:
    assert _selected(OfRole(Under(ROOT_DIRECTORY), Role.DOC)) == _files(
        "README.md"
    )


def test_imports_takes_one_step() -> None:
    assert _selected(
        Imports(_exactly("src/a.py"), Under(ROOT_DIRECTORY))
    ) == _files("src/b.py")


def test_a_closure_of_imports_follows_imports_transitively() -> None:
    assert _selected(
        Closure(Imports(_exactly("src/a.py"), Under(ROOT_DIRECTORY)))
    ) == _files("lib/d.py", "src/b.py", "src/c.py", "src/e.py")


def test_a_closure_stays_inside_within() -> None:
    assert _selected(
        Closure(Imports(_exactly("src/a.py"), Under(SOURCE)))
    ) == _files("src/b.py", "src/c.py")


def test_imported_by_takes_one_step() -> None:
    assert _selected(
        ImportedBy(_exactly("src/b.py"), Under(ROOT_DIRECTORY))
    ) == _files("src/a.py", "tests/helpers.py")


def test_a_closure_of_imported_by_follows_importers_transitively() -> None:
    assert _selected(
        Closure(ImportedBy(_exactly("src/b.py"), Under(ROOT_DIRECTORY)))
    ) == _files(
        "src/a.py",
        "tests/helpers.py",
        "tests/test_a.py",
        "tests/test_helpers.py",
    )


def test_tests_that_reach_a_file_are_its_test_importers() -> None:
    assert _selected(
        OfRole(
            Closure(ImportedBy(_exactly("src/c.py"), Under(ROOT_DIRECTORY))),
            Role.TEST,
        )
    ) == _files("tests/helpers.py", "tests/test_a.py", "tests/test_helpers.py")


def test_union_selects_the_files_of_every_part() -> None:
    assert _selected(
        Union(FrozenList((_exactly("src/b.py"), _exactly("README.md"))))
    ) == _files("README.md", "src/b.py")


def test_minus_drops_the_files_of_without() -> None:
    assert _selected(
        Minus(Under(SOURCE), OfLanguage(Under(SOURCE), Language.PYTHON))
    ) == _files("src/x.rs")


def test_an_import_cycle_ends_the_walk() -> None:
    graph = import_graph(
        (
            FileImport("src/a.py", "src/b.py"),
            FileImport("src/b.py", "src/a.py"),
        ),
        TREE,
    )
    assert _selected(
        Closure(Imports(_exactly("src/a.py"), Under(ROOT_DIRECTORY))),
        graph=graph,
    ) == _files("src/a.py", "src/b.py")


def test_the_graph_skips_imports_of_paths_that_do_not_parse() -> None:
    kept = FileImport("src/a.py", "src/b.py")
    assert import_graph(
        (
            FileImport("src/a.py", "../outside.py"),
            FileImport("src//b.py", "src/c.py"),
            kept,
        ),
        TREE,
    ) == import_graph((kept,), TREE)


def test_a_file_outside_the_tree_is_not_selected() -> None:
    tree = file_tree(FrozenList((repo_path("src/b.py"),)))
    assert _selected(_exactly("src/a.py"), tree=tree) == FrozenList()


NAME_TREE: Final = file_tree(
    FrozenList(
        repo_path(text)
        for text in (
            "LICENSE",
            "LICENSE.md",
            "conftest.py",
            "icons.svg/readme.md",
            "icons/logo.svg",
            "LICENSES/mit.txt",
            "docs/conftest.py/notes.txt",
            "pkg/conftest.py",
        )
    )
)


def _named_files(selection: Selection) -> FrozenList[str]:
    return FrozenList(
        str(file.path)
        for file in _selected(selection, NAME_TREE, import_graph((), NAME_TREE))
    )


def test_named_keeps_files_with_exactly_that_name() -> None:
    assert _named_files(
        Named(Under(NAME_TREE.root), Segment("conftest.py"))
    ) == FrozenList(("conftest.py", "pkg/conftest.py"))


def test_suffixed_keeps_files_whose_name_ends_in_the_suffix() -> None:
    assert _named_files(
        Suffixed(Under(NAME_TREE.root), Suffix(".svg"))
    ) == FrozenList(("icons/logo.svg",))


def test_prefixed_keeps_files_whose_name_starts_with_the_prefix() -> None:
    assert _named_files(
        Prefixed(Under(NAME_TREE.root), Prefix("LICENSE"))
    ) == FrozenList(("LICENSE", "LICENSE.md"))


def test_name_filters_stay_inside_their_selection() -> None:
    assert _named_files(
        Named(
            Under(tracked_directory(NAME_TREE, "pkg")), Segment("conftest.py")
        )
    ) == FrozenList(("pkg/conftest.py",))


def _nodes(tree: FileTree) -> tuple[Sequence[Directory], Sequence[File]]:
    nodes = FrozenList(tree.nodes.values())
    return (
        FrozenList(node for node in nodes if isinstance(node, Directory)),
        FrozenList(node for node in nodes if isinstance(node, File)),
    )


SUFFIXES: Final = FrozenList((Suffix(".py"), Suffix(".rs"), Suffix(".md")))
PREFIXES: Final = FrozenList((Prefix("test_"), Prefix("README"), Prefix("a")))


def _names() -> FrozenList[Segment]:
    _, files = _nodes(TREE)
    return FrozenList(
        name for file in files for name in islice(reversed(file.path.parts), 1)
    )


def _leaves() -> st.SearchStrategy[Selection]:
    directories, files = _nodes(TREE)
    return st.one_of(
        st.builds(Under, st.sampled_from(directories)),
        st.builds(Exactly, st.sampled_from(files)),
    )


def _branches(
    parts: st.SearchStrategy[Selection],
) -> st.SearchStrategy[Selection]:
    return st.one_of(
        st.builds(OfLanguage, parts, st.sampled_from(Language)),
        st.builds(OfRole, parts, st.sampled_from(Role)),
        st.builds(Named, parts, st.sampled_from(_names())),
        st.builds(Suffixed, parts, st.sampled_from(SUFFIXES)),
        st.builds(Prefixed, parts, st.sampled_from(PREFIXES)),
        st.builds(Imports, parts, parts),
        st.builds(ImportedBy, parts, parts),
        st.builds(Closure, st.builds(Imports, parts, parts)),
        st.builds(Closure, st.builds(ImportedBy, parts, parts)),
        st.builds(Union, st.lists(parts, max_size=3).map(FrozenList)),
        st.builds(Minus, parts, parts),
    )


SELECTIONS: Final = st.recursive(_leaves(), _branches, max_leaves=6)


@given(SELECTIONS)
def test_a_selection_minus_itself_is_empty(selection: Selection) -> None:
    assert _selected(Minus(selection, selection)) == FrozenList()


@given(SELECTIONS, st.sampled_from(_names()))
def test_named_is_a_subset_of_what_it_filters(
    selection: Selection, name: Segment
) -> None:
    assert FrozenOrderedSet(
        _selected(Named(selection, name))
    ) <= FrozenOrderedSet(_selected(selection))


@given(SELECTIONS, SELECTIONS)
def test_union_does_not_depend_on_the_order_of_its_parts(
    first: Selection, second: Selection
) -> None:
    assert _selected(Union(FrozenList((first, second)))) == _selected(
        Union(FrozenList((second, first)))
    )


IMPORTABLE: Final = FrozenList(text for text in TRACKED if text.endswith(".py"))
RANDOM_IMPORTS: Final = st.lists(
    st.builds(
        FileImport, st.sampled_from(IMPORTABLE), st.sampled_from(IMPORTABLE)
    )
).map(lambda imports: import_graph(imports, TREE))
type FileStep = Imports | ImportedBy
STEPS: Final[Sequence[type[FileStep]]] = (Imports, ImportedBy)


def _of_files(files: Sequence[File]) -> Selection:
    return Union(FrozenList(Exactly(file) for file in files))


def _repeated(
    reached: Sequence[File], step: type[FileStep], graph: ImportGraph
) -> FrozenList[File]:
    grown = _selected(
        Union(
            FrozenList((
                _of_files(reached),
                step(_of_files(reached), Under(ROOT_DIRECTORY)),
            ))
        ),
        graph=graph,
    )
    if grown == FrozenList(reached):
        return grown
    return _repeated(grown, step, graph)


@given(
    RANDOM_IMPORTS,
    st.lists(st.sampled_from(IMPORTABLE), min_size=1),
    st.sampled_from(STEPS),
)
def test_a_closure_repeats_its_step_to_a_fixed_point(
    graph: ImportGraph, seeds: Sequence[str], step: type[FileStep]
) -> None:
    once = step(_of_files(_files(*seeds)), Under(ROOT_DIRECTORY))
    assert _selected(Closure(once), graph=graph) == _repeated(
        _selected(once, graph=graph), step, graph
    )


PACKAGE_TREE: Final = file_tree(
    FrozenList(
        repo_path(text)
        for text in (
            "src/pkg/__init__.py",
            "src/pkg/sub/__init__.py",
            "src/pkg/sub/mod.py",
            "src/pkg/plain/mod.py",
            "src/pkg/plain/inner/__init__.py",
            "src/pkg/plain/inner/mod.py",
            "src/pkg/sub/mod.rs",
            "tests/t.py",
        )
    )
)


def _inits(text: str) -> FrozenList[str]:
    return FrozenList(
        str(path) for path in package_inits(repo_path(text), PACKAGE_TREE)
    )


def test_a_python_module_brings_its_enclosing_package_inits() -> None:
    assert _inits("src/pkg/sub/mod.py") == FrozenList((
        "src/pkg/sub/__init__.py",
        "src/pkg/__init__.py",
    ))


def test_the_package_inits_stop_at_the_first_directory_without_one() -> None:
    assert _inits("src/pkg/plain/inner/mod.py") == FrozenList((
        "src/pkg/plain/inner/__init__.py",
    ))
    assert _inits("src/pkg/plain/mod.py") == FrozenList()


def test_only_python_modules_bring_package_inits() -> None:
    assert _inits("src/pkg/sub/mod.rs") == FrozenList()
    assert _inits("top.py") == FrozenList()


def test_an_import_links_the_imported_module_and_its_packages() -> None:
    graph = import_graph(
        (FileImport("tests/t.py", "src/pkg/sub/mod.py"),), PACKAGE_TREE
    )
    assert _selected(
        Imports(
            Exactly(tracked_file(PACKAGE_TREE, "tests/t.py")),
            Under(PACKAGE_TREE.root),
        ),
        tree=PACKAGE_TREE,
        graph=graph,
    ) == FrozenList(
        tracked_file(PACKAGE_TREE, text)
        for text in (
            "src/pkg/__init__.py",
            "src/pkg/sub/__init__.py",
            "src/pkg/sub/mod.py",
        )
    )


def test_a_package_init_does_not_import_itself() -> None:
    graph = import_graph(
        (FileImport("src/pkg/sub/__init__.py", "src/pkg/sub/mod.py"),),
        PACKAGE_TREE,
    )
    assert FrozenList(
        str(path)
        for path in graph.imports.get(
            repo_path("src/pkg/sub/__init__.py"), FrozenList()
        )
    ) == FrozenList(("src/pkg/sub/mod.py", "src/pkg/__init__.py"))


OWN_PACKAGE_TREE: Final = file_tree(
    FrozenList(
        repo_path(text)
        for text in (
            "tests/__init__.py",
            "tests/test_x.py",
            "tests/unit/__init__.py",
            "tests/unit/test_y.py",
        )
    )
)


def _own_packages(text: str) -> FrozenList[str]:
    return FrozenList(
        str(file.path)
        for file in _selected(
            Imports(
                Exactly(tracked_file(OWN_PACKAGE_TREE, text)),
                Under(OWN_PACKAGE_TREE.root),
            ),
            tree=OWN_PACKAGE_TREE,
            graph=import_graph((), OWN_PACKAGE_TREE),
        )
    )


def test_a_module_imports_its_own_package_init() -> None:
    assert _own_packages("tests/test_x.py") == FrozenList((
        "tests/__init__.py",
    ))


def test_a_nested_module_imports_every_enclosing_package_init() -> None:
    assert _own_packages("tests/unit/test_y.py") == FrozenList((
        "tests/__init__.py",
        "tests/unit/__init__.py",
    ))


def test_a_package_init_imports_only_the_packages_above_it() -> None:
    assert _own_packages("tests/unit/__init__.py") == FrozenList((
        "tests/__init__.py",
    ))
    assert _own_packages("tests/__init__.py") == FrozenList()


CONFTEST_TREE: Final = file_tree(
    FrozenList(
        repo_path(text)
        for text in (
            "src/m.py",
            "tests/conftest.py",
            "tests/a/conftest.py",
            "tests/a/test_x.py",
            "tests/b/conftest.py",
        )
    )
)


def _linked(graph: ImportGraph, text: str) -> FrozenList[str]:
    return FrozenList(
        str(path) for path in graph.imports.get(repo_path(text), FrozenList())
    )


def test_a_test_imports_the_conftests_above_it() -> None:
    graph = import_graph((), CONFTEST_TREE)
    assert _linked(graph, "tests/a/test_x.py") == FrozenList((
        "tests/conftest.py",
        "tests/a/conftest.py",
    ))


def test_a_conftest_imports_the_conftests_above_but_not_itself() -> None:
    graph = import_graph((), CONFTEST_TREE)
    assert _linked(graph, "tests/a/conftest.py") == FrozenList((
        "tests/conftest.py",
    ))
    assert _linked(graph, "tests/conftest.py") == FrozenList()


def test_a_source_file_imports_no_conftest() -> None:
    graph = import_graph((), CONFTEST_TREE)
    assert _linked(graph, "src/m.py") == FrozenList()


def test_a_test_reaches_what_its_conftest_imports() -> None:
    graph = import_graph(
        (FileImport("tests/conftest.py", "src/m.py"),), CONFTEST_TREE
    )
    assert tracked_file(CONFTEST_TREE, "tests/a/test_x.py") in _selected(
        OfRole(
            Closure(
                ImportedBy(
                    Exactly(tracked_file(CONFTEST_TREE, "src/m.py")),
                    within=Under(CONFTEST_TREE.root),
                )
            ),
            Role.TEST,
        ),
        CONFTEST_TREE,
        graph,
    )
