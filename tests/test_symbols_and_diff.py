from typing import Final

from ordered.types import FrozenOrderedSet

from librarian.core.diff import ChangeKind, diff_source
from librarian.core.symbols import extract
from tests.support import BILLING, entry

P: Final = "billing.py"
SRC: Final = BILLING.encode()


def kinds(new: str) -> dict[str, ChangeKind]:
    return {
        change.symbol_id: change.kind
        for change in diff_source(P, SRC, new.encode())
    }


def test_extracts_functions_classes_and_methods() -> None:
    found = extract(P, SRC)
    assert FrozenOrderedSet(found) == FrozenOrderedSet((
        "billing.py::total",
        "billing.py::Invoice",
        "billing.py::Invoice.amount",
        "billing.py::Invoice.vat",
        "billing.py::<toplevel>",
    ))
    assert (
        entry(found, "billing.py::Invoice.amount").parent
        == "billing.py::Invoice"
    )
    assert entry(found, "billing.py::total").parent == "billing.py::"


def test_body_change_is_not_a_signature_change() -> None:
    new = BILLING.replace(
        "return sum(i.price for i in items)",
        "return math.fsum(i.price for i in items)",
    )
    assert kinds(new) == {"billing.py::total": ChangeKind.BODY}


def test_signature_change() -> None:
    new = BILLING.replace("def total(items):", "def total(items, discount=0):")
    assert kinds(new) == {"billing.py::total": ChangeKind.SIGNATURE}


def test_rewrapping_a_signature_is_not_a_change() -> None:
    new = BILLING.replace("def total(items):", "def total(\n    items\n):")
    assert not kinds(new)


def test_decorator_change_is_a_signature_change() -> None:
    new = BILLING.replace("    @property\n    def vat", "    def vat")
    assert kinds(new) == {"billing.py::Invoice.vat": ChangeKind.SIGNATURE}


def test_method_edit_does_not_touch_its_class() -> None:
    new = BILLING.replace(
        "return total(self.items)", "return total(self.items) or 0"
    )
    assert kinds(new) == {"billing.py::Invoice.amount": ChangeKind.BODY}


def test_class_attribute_is_class_body() -> None:
    new = BILLING.replace('currency = "SEK"', 'currency = "EUR"')
    assert kinds(new) == {"billing.py::Invoice": ChangeKind.BODY}


def test_module_constant_is_toplevel_body() -> None:
    new = BILLING.replace("RATE = 0.25", "RATE = 0.12")
    assert kinds(new) == {"billing.py::<toplevel>": ChangeKind.BODY}


def test_added_and_removed() -> None:
    new = BILLING.replace(
        "class Invoice:", "def refund(x):\n    return -x\n\n\nclass Invoice:"
    ).replace(
        "    @property\n    def vat(self):\n        return self.amount() * RATE\n",
        "",
    )
    changes = {c.symbol_id: c for c in diff_source(P, SRC, new.encode())}
    added = entry(changes, "billing.py::refund")
    assert (added.kind, added.parent) == (ChangeKind.ADDED, "billing.py::")
    assert entry(changes, "billing.py::Invoice.vat").kind is ChangeKind.REMOVED


def test_unknown_language_is_whole_file() -> None:
    changes = diff_source("config.yaml", b"a: 1\n", b"a: 2\n")
    assert [(c.symbol_id, c.kind) for c in changes] == [
        ("config.yaml::*", ChangeKind.BODY)
    ]


def test_new_file() -> None:
    changes = diff_source("new.py", None, b"def f():\n    pass\n")
    assert "new.py::f" in FrozenOrderedSet(
        c.symbol_id for c in changes if c.kind is ChangeKind.ADDED
    )
