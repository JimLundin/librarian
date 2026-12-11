from typing import Final

from std.collections import FrozenOrderedDict, FrozenOrderedSet

from librarian.core.check import proposed
from librarian.core.diff import (
    BodyChanged,
    Change,
    SignatureChanged,
    SymbolAdded,
    SymbolRemoved,
)
from librarian.core.symbols import Function, SymbolId, extract, scope_of
from tests.support import BILLING, entry, repo_path, symbol, symbols

P: Final = repo_path("billing.py")
SRC: Final = BILLING.encode()


def kinds(new: str) -> FrozenOrderedDict[SymbolId, type[Change]]:
    return FrozenOrderedDict(
        (change.symbol_id, type(change))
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
        symbol("billing.py::total"): BodyChanged
    })


def test_signature_change() -> None:
    new = BILLING.replace("def total(items):", "def total(items, discount=0):")
    assert kinds(new) == FrozenOrderedDict({
        symbol("billing.py::total"): SignatureChanged
    })


def test_rewrapping_a_signature_is_not_a_change() -> None:
    new = BILLING.replace("def total(items):", "def total(\n    items\n):")
    assert not kinds(new)


def test_decorator_change_is_a_signature_change() -> None:
    new = BILLING.replace("    @property\n    def vat", "    def vat")
    assert kinds(new) == FrozenOrderedDict({
        symbol("billing.py::Invoice.vat"): SignatureChanged
    })


def test_method_edit_does_not_touch_its_class() -> None:
    new = BILLING.replace(
        "return total(self.items)", "return total(self.items) or 0"
    )
    assert kinds(new) == FrozenOrderedDict({
        symbol("billing.py::Invoice.amount"): BodyChanged
    })


def test_class_attribute_is_class_body() -> None:
    new = BILLING.replace('currency = "SEK"', 'currency = "EUR"')
    assert kinds(new) == FrozenOrderedDict({
        symbol("billing.py::Invoice"): BodyChanged
    })


def test_a_module_constant_value_is_its_body() -> None:
    new = BILLING.replace("RATE = 0.25", "RATE = 0.12")
    assert kinds(new) == FrozenOrderedDict({
        symbol("billing.py::RATE"): BodyChanged
    })


def test_a_module_constant_type_is_its_signature() -> None:
    new = BILLING.replace("RATE = 0.25", "RATE: float = 0.25")
    assert kinds(new) == FrozenOrderedDict({
        symbol("billing.py::RATE"): SignatureChanged
    })


def test_an_import_is_toplevel_body() -> None:
    new = BILLING.replace("import math", "import cmath")
    assert kinds(new) == FrozenOrderedDict({
        symbol("billing.py::<toplevel>"): BodyChanged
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
    refund, vat = (
        symbol("billing.py::refund"),
        symbol("billing.py::Invoice.vat"),
    )
    assert entry(changes, refund) == SymbolAdded(
        symbol_id=refund, parent=symbol("billing.py::")
    )
    assert entry(changes, vat) == SymbolRemoved(
        symbol_id=vat, parent=symbol("billing.py::Invoice")
    )


def test_unknown_language_is_whole_file() -> None:
    changes = proposed(
        repo_path("config.yaml"), old=b"a: 1\n", new=b"a: 2\n"
    ).changes
    assert [(c.symbol_id, type(c)) for c in changes] == [
        (symbol("config.yaml::*"), BodyChanged)
    ]


def test_new_file() -> None:
    changes = proposed(
        repo_path("new.py"), old=None, new=b"def f():\n    pass\n"
    ).changes
    assert (symbol("new.py::f"), SymbolAdded) in FrozenOrderedSet(
        (c.symbol_id, type(c)) for c in changes
    )
