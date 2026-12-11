from typing import Final

from standards_runtime.collections import FrozenOrderedDict, FrozenOrderedSet

from librarian.core.check import proposed
from librarian.core.diff import ChangeKind
from librarian.core.symbols import Function, SymbolId, extract, scope_of
from tests.support import BILLING, entry, repo_path, symbol, symbols

P: Final = repo_path("billing.py")
SRC: Final = BILLING.encode()


def kinds(new: str) -> FrozenOrderedDict[SymbolId, ChangeKind]:
    return FrozenOrderedDict(
        (change.symbol_id, change.kind)
        for change in proposed(P, old=SRC, new=new.encode()).changes
    )


def test_extracts_functions_classes_and_methods() -> None:
    found = extract(P, source=SRC)
    assert FrozenOrderedSet(found) == FrozenOrderedSet(
        symbols(
            "billing.py::RATE",
            "billing.py::total",
            "billing.py::Invoice",
            "billing.py::Invoice.amount",
            "billing.py::Invoice.vat",
            "billing.py::<toplevel>",
        )
    )
    assert scope_of(
        entry(found, symbol("billing.py::Invoice.amount"))
    ) == symbol("billing.py::Invoice")
    total = entry(found, symbol("billing.py::total"))
    assert isinstance(total, Function)
    assert total.parent is None
    assert scope_of(total) == symbol("billing.py::")


def test_body_change_is_not_a_signature_change() -> None:
    new = BILLING.replace(
        "return sum(i.price for i in items)",
        "return math.fsum(i.price for i in items)",
    )
    assert kinds(new) == FrozenOrderedDict({
        symbol("billing.py::total"): ChangeKind.BODY
    })


def test_signature_change() -> None:
    new = BILLING.replace("def total(items):", "def total(items, discount=0):")
    assert kinds(new) == FrozenOrderedDict({
        symbol("billing.py::total"): ChangeKind.SIGNATURE
    })


def test_rewrapping_a_signature_is_not_a_change() -> None:
    new = BILLING.replace("def total(items):", "def total(\n    items\n):")
    assert not kinds(new)


def test_decorator_change_is_a_signature_change() -> None:
    new = BILLING.replace("    @property\n    def vat", "    def vat")
    assert kinds(new) == FrozenOrderedDict({
        symbol("billing.py::Invoice.vat"): ChangeKind.SIGNATURE
    })


def test_method_edit_does_not_touch_its_class() -> None:
    new = BILLING.replace(
        "return total(self.items)", "return total(self.items) or 0"
    )
    assert kinds(new) == FrozenOrderedDict({
        symbol("billing.py::Invoice.amount"): ChangeKind.BODY
    })


def test_class_attribute_is_class_body() -> None:
    new = BILLING.replace('currency = "SEK"', 'currency = "EUR"')
    assert kinds(new) == FrozenOrderedDict({
        symbol("billing.py::Invoice"): ChangeKind.BODY
    })


def test_a_module_constant_value_is_its_body() -> None:
    new = BILLING.replace("RATE = 0.25", "RATE = 0.12")
    assert kinds(new) == FrozenOrderedDict({
        symbol("billing.py::RATE"): ChangeKind.BODY
    })


def test_a_module_constant_type_is_its_signature() -> None:
    new = BILLING.replace("RATE = 0.25", "RATE: float = 0.25")
    assert kinds(new) == FrozenOrderedDict({
        symbol("billing.py::RATE"): ChangeKind.SIGNATURE
    })


def test_an_import_is_toplevel_body() -> None:
    new = BILLING.replace("import math", "import cmath")
    assert kinds(new) == FrozenOrderedDict({
        symbol("billing.py::<toplevel>"): ChangeKind.BODY
    })


def test_added_and_removed() -> None:
    new = BILLING.replace(
        "class Invoice:", "def refund(x):\n    return -x\n\n\nclass Invoice:"
    ).replace(
        "    @property\n    def vat(self):\n        return self.amount() * RATE\n",
        "",
    )
    changes = FrozenOrderedDict(
        (c.symbol_id, c) for c in proposed(P, old=SRC, new=new.encode()).changes
    )
    added = entry(changes, symbol("billing.py::refund"))
    assert (added.kind, added.parent) == (
        ChangeKind.ADDED,
        symbol("billing.py::"),
    )
    removed = entry(changes, symbol("billing.py::Invoice.vat"))
    assert (removed.kind, removed.parent) == (
        ChangeKind.REMOVED,
        symbol("billing.py::Invoice"),
    )


def test_unknown_language_is_whole_file() -> None:
    changes = proposed(
        repo_path("config.yaml"), old=b"a: 1\n", new=b"a: 2\n"
    ).changes
    assert [(c.symbol_id, c.kind) for c in changes] == [
        (symbol("config.yaml::*"), ChangeKind.BODY)
    ]


def test_new_file() -> None:
    changes = proposed(
        repo_path("new.py"), old=None, new=b"def f():\n    pass\n"
    ).changes
    assert (symbol("new.py::f"), ChangeKind.ADDED) in FrozenOrderedSet(
        (c.symbol_id, c.kind) for c in changes
    )
