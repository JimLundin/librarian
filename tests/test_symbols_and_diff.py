from librarian.diff import ChangeKind, diff_source
from librarian.symbols import extract

from conftest import BILLING

P = "billing.py"
SRC = BILLING.encode()


def kinds(new: str) -> dict[str, ChangeKind]:
    return {c.symbol_id: c.kind for c in diff_source(P, SRC, new.encode())}


def test_extracts_functions_classes_and_methods():
    syms = extract(P, SRC)
    assert {
        "billing.py::total",
        "billing.py::Invoice",
        "billing.py::Invoice.amount",
        "billing.py::Invoice.vat",
        "billing.py::<toplevel>",
    } == set(syms)
    assert syms["billing.py::Invoice.amount"].parent == "billing.py::Invoice"
    assert syms["billing.py::total"].parent == "billing.py::"


def test_body_change_is_not_a_signature_change():
    new = BILLING.replace(
        "return sum(i.price for i in items)",
        "return math.fsum(i.price for i in items)",
    )
    assert kinds(new) == {"billing.py::total": ChangeKind.BODY}


def test_signature_change():
    new = BILLING.replace("def total(items):", "def total(items, discount=0):")
    assert kinds(new) == {"billing.py::total": ChangeKind.SIGNATURE}


def test_rewrapping_a_signature_is_not_a_change():
    new = BILLING.replace("def total(items):", "def total(\n    items,\n):")
    # header hash normalizes whitespace; the trailing comma is a real token change
    assert kinds(new.replace("items,\n", "items\n")) == {}


def test_decorator_change_is_a_signature_change():
    new = BILLING.replace("    @property\n    def vat", "    def vat")
    assert kinds(new) == {"billing.py::Invoice.vat": ChangeKind.SIGNATURE}


def test_method_edit_does_not_touch_its_class():
    new = BILLING.replace(
        "return total(self.items)", "return total(self.items) or 0"
    )
    assert kinds(new) == {"billing.py::Invoice.amount": ChangeKind.BODY}


def test_class_attribute_is_class_body():
    new = BILLING.replace('currency = "SEK"', 'currency = "EUR"')
    assert kinds(new) == {"billing.py::Invoice": ChangeKind.BODY}


def test_module_constant_is_toplevel_body():
    new = BILLING.replace("RATE = 0.25", "RATE = 0.12")
    assert kinds(new) == {"billing.py::<toplevel>": ChangeKind.BODY}


def test_added_and_removed():
    new = BILLING.replace(
        "class Invoice:", "def refund(x):\n    return -x\n\n\nclass Invoice:"
    )
    new = new.replace(
        "    @property\n    def vat(self):\n        return self.amount() * RATE\n",
        "",
    )
    changes = {c.symbol_id: c for c in diff_source(P, SRC, new.encode())}
    assert changes["billing.py::refund"].kind is ChangeKind.ADDED
    assert changes["billing.py::refund"].parent == "billing.py::"
    assert changes["billing.py::Invoice.vat"].kind is ChangeKind.REMOVED


def test_unknown_language_is_whole_file():
    changes = diff_source("config.yaml", b"a: 1\n", b"a: 2\n")
    assert [(c.symbol_id, c.kind) for c in changes] == [
        ("config.yaml::*", ChangeKind.BODY)
    ]


def test_new_file():
    changes = diff_source("new.py", None, b"def f():\n    pass\n")
    assert {c.symbol_id for c in changes if c.kind is ChangeKind.ADDED} >= {
        "new.py::f"
    }
