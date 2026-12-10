from typing import Final
lazy from pathlib import Path

import pytest
from ordered.types import FrozenOrderedDict, FrozenOrderedSet

from librarian.core.check import proposed
from librarian.core.diff import ChangeKind
from librarian.core.languages import spec_for
from librarian.core.names import references
from librarian.core.symbols import Contract, SymbolId, extract, scope_of
from tests.program import edit, librarian_in
from tests.support import entry, repo_path, symbol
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


def kinds(
    path: str, old: str, new: str
) -> FrozenOrderedDict[SymbolId, ChangeKind]:
    return FrozenOrderedDict(
        (c.symbol_id, c.kind)
        for c in proposed(repo_path(path), old.encode(), new.encode()).changes
    )


def test_ts_symbols() -> None:
    syms = extract(repo_path("app.ts"), TS.encode())
    assert FrozenOrderedSet((
        symbol("app.ts::add"),
        symbol("app.ts::total"),
        symbol("app.ts::Invoice"),
        symbol("app.ts::Invoice.amount"),
        symbol("app.ts::Invoice.onClick"),
        symbol("app.ts::Invoice.of"),
        symbol("app.ts::Item"),
        symbol("app.ts::Id"),
    )) <= FrozenOrderedSet(syms)
    assert isinstance(entry(syms, symbol("app.ts::Item")), Contract)
    assert scope_of(entry(syms, symbol("app.ts::Invoice.amount"))) == symbol(
        "app.ts::Invoice"
    )


@pytest.mark.parametrize("path", ["app.tsx", "app.js", "app.jsx", "app.mts"])
def test_ts_family_extensions(path: str) -> None:
    assert spec_for(path) is not None
    src = (
        "export const f = (x) => { return x };\nfunction g() { return f(1) }\n"
    )
    assert FrozenOrderedSet((
        symbol(f"{path}::f"),
        symbol(f"{path}::g"),
    )) <= FrozenOrderedSet(extract(repo_path(path), src.encode()))


def test_ts_arrow_function_body_vs_signature() -> None:
    assert kinds(
        "app.ts", TS, TS.replace("return a + 1;", "return a + 2;")
    ) == {symbol("app.ts::add"): ChangeKind.BODY}
    assert kinds(
        "app.ts",
        TS,
        TS.replace("(a: number): number =>", "(a: number, b = 0): number =>"),
    ) == {symbol("app.ts::add"): ChangeKind.SIGNATURE}


def test_ts_method_decorator_is_part_of_its_signature() -> None:
    assert kinds("app.ts", TS, TS.replace("  @memo\n", "")) == {
        symbol("app.ts::Invoice.amount"): ChangeKind.SIGNATURE
    }


def test_ts_method_body_does_not_touch_class() -> None:
    new = TS.replace(
        "return total(this.items);", "return total(this.items) || 0;"
    )
    assert kinds("app.ts", TS, new) == {
        symbol("app.ts::Invoice.amount"): ChangeKind.BODY
    }


def test_ts_class_field_arrow_is_a_method() -> None:
    new = TS.replace("this.save();", "this.save(e);")
    assert kinds("app.ts", TS, new) == {
        symbol("app.ts::Invoice.onClick"): ChangeKind.BODY
    }


def test_ts_interface_edit_is_a_contract_change() -> None:
    new = TS.replace(
        "  price: number;\n", "  price: number;\n  vat?: number;\n"
    )
    assert kinds("app.ts", TS, new) == {
        symbol("app.ts::Item"): ChangeKind.SIGNATURE
    }


def test_ts_references() -> None:
    refs = references(repo_path("app.ts"), TS.encode())
    assert "total" in entry(refs, symbol("app.ts::Invoice.amount"))
    assert "Invoice" in entry(refs, symbol("app.ts::Invoice.of"))
    assert "save" in entry(refs, symbol("app.ts::Invoice.onClick"))
    assert "Component" in entry(refs, symbol("app.ts::Invoice"))


def test_rust_symbols() -> None:
    syms = extract(repo_path("lib.rs"), RS.encode())
    assert FrozenOrderedSet((
        symbol("lib.rs::Invoice"),
        symbol("lib.rs::impl Invoice"),
        symbol("lib.rs::Invoice.new"),
        symbol("lib.rs::Invoice.amount"),
        symbol("lib.rs::impl Display for Invoice"),
        symbol("lib.rs::Invoice as Display.fmt"),
        symbol("lib.rs::Priced"),
        symbol("lib.rs::Priced.price"),
        symbol("lib.rs::Priced.twice"),
        symbol("lib.rs::total"),
    )) <= FrozenOrderedSet(syms)
    assert isinstance(entry(syms, symbol("lib.rs::Invoice")), Contract)
    assert scope_of(entry(syms, symbol("lib.rs::Invoice.amount"))) == symbol(
        "lib.rs::impl Invoice"
    )


def test_rust_struct_field_is_a_contract_change() -> None:
    new = RS.replace(
        "    items: Vec<Item>,\n", "    items: Vec<Item>,\n    paid: bool,\n"
    )
    assert kinds("lib.rs", RS, new) == {
        symbol("lib.rs::Invoice"): ChangeKind.SIGNATURE
    }


def test_rust_derive_attribute_is_part_of_the_struct() -> None:
    new = RS.replace("#[derive(Debug, Clone)]", "#[derive(Debug)]")
    assert kinds("lib.rs", RS, new) == {
        symbol("lib.rs::Invoice"): ChangeKind.SIGNATURE
    }


def test_rust_method_attribute_is_part_of_its_signature() -> None:
    assert kinds("lib.rs", RS, RS.replace("    #[inline]\n", "")) == {
        symbol("lib.rs::Invoice.amount"): ChangeKind.SIGNATURE
    }


def test_rust_method_body_vs_signature() -> None:
    body = RS.replace("total(&self.items)", "total(&self.items) * 1.0")
    sig = RS.replace(
        "pub fn amount(&self) -> f64", "pub fn amount(&self, vat: bool) -> f64"
    )
    assert kinds("lib.rs", RS, body) == {
        symbol("lib.rs::Invoice.amount"): ChangeKind.BODY
    }
    assert kinds("lib.rs", RS, sig) == {
        symbol("lib.rs::Invoice.amount"): ChangeKind.SIGNATURE
    }


def test_rust_trait_impl_method() -> None:
    new = RS.replace(
        'write!(f, "{}", self.amount())', 'write!(f, "{:.2}", self.amount())'
    )
    assert kinds("lib.rs", RS, new) == {
        symbol("lib.rs::Invoice as Display.fmt"): ChangeKind.BODY
    }


def test_rust_references_are_attributed_by_column() -> None:
    refs = references(repo_path("lib.rs"), RS.encode())
    assert entry(refs, symbol("lib.rs::Priced.twice")) == FrozenOrderedSet((
        "price",
    ))
    assert symbol("lib.rs::Priced.price") not in refs
    assert "Invoice" in entry(refs, symbol("lib.rs::Invoice.new"))
    assert "total" in entry(refs, symbol("lib.rs::Invoice.amount"))


@pytest.fixture
def librarian(tmp_path: Path) -> Librarian:
    return librarian_in(tmp_path)


def test_rust_holds_across_agents(librarian: Librarian) -> None:

    body = RS.replace("total(&self.items)", "total(&self.items) * 1.0").encode()
    field = RS.replace(
        "    items: Vec<Item>,\n", "    items: Vec<Item>,\n    paid: bool,\n"
    ).encode()
    assert edit(librarian, "a", "lib.rs", RS.encode(), body).allowed
    assert edit(librarian, "b", "lib.rs", RS.encode(), field).allowed
    assert not edit(librarian, "b", "lib.rs", RS.encode(), body).allowed
