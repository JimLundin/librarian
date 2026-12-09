from typing import Final

import pytest
from ordered.types import FrozenOrderedSet

from librarian.core.diff import ChangeKind, diff_source
from librarian.core.languages import spec_for
from librarian.core.names import references
from librarian.core.symbols import SymbolKind, extract
from tests.support import edit, entry
lazy from librarian.shell.application import Librarian

TS: Final = """\
import { sum } from "./math";

export const add = (a: number): number => {
  return a + 1;
};

export function total(items: Item[]): number {
  return sum(items.map((i) => i.price));
}

@Component({ selector: "invoice" })
export class Invoice extends Base {
  currency = "SEK";

  @memo
  amount(): number {
    return total(this.items);
  }

  onClick = (e: Event) => {
    this.save();
  };

  static of(items: Item[]): Invoice {
    return new Invoice(items);
  }
}

export interface Item {
  price: number;
}

export type Id = string;
"""

RS: Final = """\
use std::fmt;

#[derive(Debug, Clone)]
pub struct Invoice {
    items: Vec<Item>,
}

impl Invoice {
    pub fn new(items: Vec<Item>) -> Self {
        Invoice { items }
    }

    #[inline]
    pub fn amount(&self) -> f64 {
        total(&self.items)
    }
}

impl fmt::Display for Invoice {
    fn fmt(&self, f: &mut fmt::Formatter) -> fmt::Result {
        write!(f, "{}", self.amount())
    }
}

pub trait Priced {
    fn price(&self) -> f64;
    fn twice(&self) -> f64 { self.price() * 2.0 }
}

pub fn total(items: &[Item]) -> f64 {
    items.iter().map(|i| i.price()).sum()
}
"""


def kinds(path: str, old: str, new: str) -> dict[str, ChangeKind]:
    return {
        c.symbol_id: c.kind
        for c in diff_source(path, old.encode(), new.encode())
    }


def test_ts_symbols() -> None:
    syms = extract("app.ts", TS.encode())
    assert FrozenOrderedSet((
        "app.ts::add",
        "app.ts::total",
        "app.ts::Invoice",
        "app.ts::Invoice.amount",
        "app.ts::Invoice.onClick",
        "app.ts::Invoice.of",
        "app.ts::Item",
        "app.ts::Id",
    )) <= FrozenOrderedSet(syms)
    assert entry(syms, "app.ts::Item").kind is SymbolKind.CONTRACT
    assert entry(syms, "app.ts::Invoice.amount").parent == "app.ts::Invoice"


@pytest.mark.parametrize("path", ["app.tsx", "app.js", "app.jsx", "app.mts"])
def test_ts_family_extensions(path: str) -> None:
    assert spec_for(path) is not None
    src = (
        "export const f = (x) => { return x };\nfunction g() { return f(1) }\n"
    )
    assert FrozenOrderedSet((f"{path}::f", f"{path}::g")) <= FrozenOrderedSet(
        extract(path, src.encode())
    )


def test_ts_arrow_function_body_vs_signature() -> None:
    assert kinds(
        "app.ts", TS, TS.replace("return a + 1;", "return a + 2;")
    ) == {"app.ts::add": ChangeKind.BODY}
    assert kinds(
        "app.ts",
        TS,
        TS.replace("(a: number): number =>", "(a: number, b = 0): number =>"),
    ) == {"app.ts::add": ChangeKind.SIGNATURE}


def test_ts_method_decorator_is_part_of_its_signature() -> None:
    assert kinds("app.ts", TS, TS.replace("  @memo\n", "")) == {
        "app.ts::Invoice.amount": ChangeKind.SIGNATURE
    }


def test_ts_method_body_does_not_touch_class() -> None:
    new = TS.replace(
        "return total(this.items);", "return total(this.items) || 0;"
    )
    assert kinds("app.ts", TS, new) == {
        "app.ts::Invoice.amount": ChangeKind.BODY
    }


def test_ts_class_field_arrow_is_a_method() -> None:
    new = TS.replace("this.save();", "this.save(e);")
    assert kinds("app.ts", TS, new) == {
        "app.ts::Invoice.onClick": ChangeKind.BODY
    }


def test_ts_interface_edit_is_a_contract_change() -> None:
    new = TS.replace(
        "  price: number;\n", "  price: number;\n  vat?: number;\n"
    )
    assert kinds("app.ts", TS, new) == {"app.ts::Item": ChangeKind.SIGNATURE}


def test_ts_references() -> None:
    refs = references("app.ts", TS.encode())
    assert "total" in entry(refs, "app.ts::Invoice.amount")
    assert "Invoice" in entry(refs, "app.ts::Invoice.of")
    assert "save" in entry(refs, "app.ts::Invoice.onClick")
    assert "Component" in entry(refs, "app.ts::Invoice")


def test_rust_symbols() -> None:
    syms = extract("lib.rs", RS.encode())
    assert FrozenOrderedSet((
        "lib.rs::Invoice",
        "lib.rs::impl Invoice",
        "lib.rs::Invoice.new",
        "lib.rs::Invoice.amount",
        "lib.rs::impl Display for Invoice",
        "lib.rs::Invoice as Display.fmt",
        "lib.rs::Priced",
        "lib.rs::Priced.price",
        "lib.rs::Priced.twice",
        "lib.rs::total",
    )) <= FrozenOrderedSet(syms)
    assert entry(syms, "lib.rs::Invoice").kind is SymbolKind.CONTRACT
    assert (
        entry(syms, "lib.rs::Invoice.amount").parent == "lib.rs::impl Invoice"
    )


def test_rust_struct_field_is_a_contract_change() -> None:
    new = RS.replace(
        "    items: Vec<Item>,\n", "    items: Vec<Item>,\n    paid: bool,\n"
    )
    assert kinds("lib.rs", RS, new) == {"lib.rs::Invoice": ChangeKind.SIGNATURE}


def test_rust_derive_attribute_is_part_of_the_struct() -> None:
    new = RS.replace("#[derive(Debug, Clone)]", "#[derive(Debug)]")
    assert kinds("lib.rs", RS, new) == {"lib.rs::Invoice": ChangeKind.SIGNATURE}


def test_rust_method_attribute_is_part_of_its_signature() -> None:
    assert kinds("lib.rs", RS, RS.replace("    #[inline]\n", "")) == {
        "lib.rs::Invoice.amount": ChangeKind.SIGNATURE
    }


def test_rust_method_body_vs_signature() -> None:
    body = RS.replace("total(&self.items)", "total(&self.items) * 1.0")
    sig = RS.replace(
        "pub fn amount(&self) -> f64", "pub fn amount(&self, vat: bool) -> f64"
    )
    assert kinds("lib.rs", RS, body) == {
        "lib.rs::Invoice.amount": ChangeKind.BODY
    }
    assert kinds("lib.rs", RS, sig) == {
        "lib.rs::Invoice.amount": ChangeKind.SIGNATURE
    }


def test_rust_trait_impl_method() -> None:
    new = RS.replace(
        'write!(f, "{}", self.amount())', 'write!(f, "{:.2}", self.amount())'
    )
    assert kinds("lib.rs", RS, new) == {
        "lib.rs::Invoice as Display.fmt": ChangeKind.BODY
    }


def test_rust_references_are_attributed_by_column() -> None:
    refs = references("lib.rs", RS.encode())
    assert entry(refs, "lib.rs::Priced.twice") == FrozenOrderedSet(("price",))
    assert "lib.rs::Priced.price" not in refs
    assert "Invoice" in entry(refs, "lib.rs::Invoice.new")
    assert "total" in entry(refs, "lib.rs::Invoice.amount")


def test_rust_leases_across_agents(librarian: Librarian) -> None:

    body = RS.replace("total(&self.items)", "total(&self.items) * 1.0").encode()
    field = RS.replace(
        "    items: Vec<Item>,\n", "    items: Vec<Item>,\n    paid: bool,\n"
    ).encode()
    assert edit(librarian, "a", "lib.rs", RS.encode(), body).allowed
    assert edit(librarian, "b", "lib.rs", RS.encode(), field).allowed
    assert not edit(librarian, "b", "lib.rs", RS.encode(), body).allowed
