"""Tree-sitter language registry.

A LanguageSpec says, for one grammar, which nodes are declarations and how to
read them. Nothing else in Librarian is language-specific, so adding a
language is adding a spec (and its grammar package).

Declaration kinds:
- function_types:  header = everything before the body field; body = the body.
                   With no body (a signature-only item), the whole node is header.
- class_types:     containers. Header = everything before the body; nested
                   declarations become their own symbols; the rest is the body.
- contract_types:  the whole node is contract (interfaces, type aliases, enums,
                   Rust structs): any edit to them is a signature change.
- declarator_types with a function value: ``const f = () => {}`` and class
  fields holding arrow functions are functions named by the declarator.

leading_types are siblings that belong to the *next* declaration's header,
such as Rust ``#[derive(...)]`` attributes and TypeScript method decorators.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from functools import lru_cache
from pathlib import PurePosixPath
from typing import Callable, Mapping

from tree_sitter import Language, Node, Parser

# (symbol name, prefix for nested symbols), or None to fall back to the name field
Namer = Callable[[Node, bytes], "tuple[str, str] | None"]


@dataclass(frozen=True, eq=False)
class LanguageSpec:
    name: str
    extensions: tuple[str, ...]
    loader: Callable[[], object]
    function_types: frozenset[str]
    class_types: frozenset[str]
    contract_types: frozenset[str] = frozenset()
    # wrapper node type -> field holding the declaration (None: its only named child)
    wrapper_fields: Mapping[str, str | None] = field(default_factory=dict)
    leading_types: frozenset[str] = frozenset()
    var_decl_types: frozenset[str] = frozenset()
    declarator_types: frozenset[str] = frozenset()
    fn_value_types: frozenset[str] = frozenset()
    # call node type -> field naming the callee
    call_fields: Mapping[str, str] = field(default_factory=dict)
    # a.b / Foo::bar / f::<T> node type -> field holding the final name
    member_fields: Mapping[str, str] = field(default_factory=dict)
    identifier_types: frozenset[str] = frozenset({"identifier"})
    import_types: frozenset[str] = frozenset()  # top-level import statements
    body_field: str = "body"
    name_field: str = "name"
    value_field: str = "value"
    namer: Namer | None = None


# ---------------------------------------------------------------------------
# Python
# ---------------------------------------------------------------------------


def _python() -> object:
    import tree_sitter_python

    return tree_sitter_python.language()


PYTHON = LanguageSpec(
    name="python",
    extensions=(".py", ".pyi"),
    loader=_python,
    function_types=frozenset({"function_definition"}),
    class_types=frozenset({"class_definition"}),
    wrapper_fields={"decorated_definition": "definition"},
    call_fields={"call": "function"},
    member_fields={"attribute": "attribute"},
    import_types=frozenset({
        "import_statement",
        "import_from_statement",
        "future_import_statement",
    }),
)

# ---------------------------------------------------------------------------
# TypeScript / TSX / JavaScript
# ---------------------------------------------------------------------------


def _typescript() -> object:
    import tree_sitter_typescript

    return tree_sitter_typescript.language_typescript()


def _tsx() -> object:
    import tree_sitter_typescript

    return tree_sitter_typescript.language_tsx()


TYPESCRIPT = LanguageSpec(
    name="typescript",
    extensions=(".ts", ".mts", ".cts"),
    loader=_typescript,
    function_types=frozenset({
        "function_declaration",
        "generator_function_declaration",
        "function_signature",
        "method_definition",
        "abstract_method_signature",
    }),
    class_types=frozenset({
        "class_declaration",
        "abstract_class_declaration",
        "internal_module",
    }),
    contract_types=frozenset({
        "interface_declaration",
        "type_alias_declaration",
        "enum_declaration",
    }),
    wrapper_fields={
        "export_statement": "declaration",
        "expression_statement": None,
    },
    leading_types=frozenset({"decorator"}),
    var_decl_types=frozenset({"lexical_declaration", "variable_declaration"}),
    declarator_types=frozenset({
        "variable_declarator",
        "public_field_definition",
    }),
    fn_value_types=frozenset({
        "arrow_function",
        "function_expression",
        "function",
        "generator_function",
    }),
    call_fields={
        "call_expression": "function",
        "new_expression": "constructor",
    },
    member_fields={"member_expression": "property"},
    identifier_types=frozenset({
        "identifier",
        "property_identifier",
        "type_identifier",
    }),
    import_types=frozenset({"import_statement"}),
)

# TSX is a superset that also parses plain JavaScript (and JSX) well.
TSX = replace(
    TYPESCRIPT,
    name="tsx",
    extensions=(".tsx", ".js", ".jsx", ".mjs", ".cjs"),
    loader=_tsx,
)

# ---------------------------------------------------------------------------
# Rust
# ---------------------------------------------------------------------------


def _rust() -> object:
    import tree_sitter_rust

    return tree_sitter_rust.language()


def _rust_type_name(node: Node | None) -> str:
    """Base name of a type: Vec<T> -> Vec, fmt::Display -> Display, &Foo -> Foo."""
    while node is not None and node.type in (
        "generic_type",
        "scoped_type_identifier",
        "reference_type",
    ):
        node = node.child_by_field_name(
            "name" if node.type == "scoped_type_identifier" else "type"
        )
    return node.text.decode() if node is not None else "?"


def _rust_namer(node: Node, source: bytes) -> tuple[str, str] | None:
    if node.type != "impl_item":
        return None  # everything else has a name field
    ty = _rust_type_name(node.child_by_field_name("type"))
    trait = node.child_by_field_name("trait")
    if trait is None:
        return f"impl {ty}", ty  # methods: Invoice.new
    tr = _rust_type_name(trait)
    return (
        f"impl {tr} for {ty}",
        f"{ty} as {tr}",
    )  # methods: Invoice as Display.fmt


RUST = LanguageSpec(
    name="rust",
    extensions=(".rs",),
    loader=_rust,
    function_types=frozenset({"function_item", "function_signature_item"}),
    class_types=frozenset({"impl_item", "trait_item", "mod_item"}),
    contract_types=frozenset({
        "struct_item",
        "enum_item",
        "union_item",
        "type_item",
    }),
    leading_types=frozenset({"attribute_item"}),
    call_fields={"call_expression": "function", "struct_expression": "name"},
    member_fields={
        "field_expression": "field",
        "scoped_identifier": "name",
        "generic_function": "function",
    },
    identifier_types=frozenset({
        "identifier",
        "field_identifier",
        "type_identifier",
    }),
    import_types=frozenset({"use_declaration", "extern_crate_declaration"}),
    namer=_rust_namer,
)

REGISTRY: tuple[LanguageSpec, ...] = (PYTHON, TYPESCRIPT, TSX, RUST)


def spec_for(path: str) -> LanguageSpec | None:
    suffix = PurePosixPath(path).suffix
    for spec in REGISTRY:
        if suffix in spec.extensions:
            return spec
    return None


@lru_cache(maxsize=None)
def _parser(name: str) -> Parser:
    spec = next(s for s in REGISTRY if s.name == name)
    return Parser(Language(spec.loader()))


def parser_for(spec: LanguageSpec) -> Parser:
    return _parser(spec.name)
