from typing import Final


def varint(value: int) -> bytes:
    bits = value & ((1 << 64) - 1)
    count = max(1, -(-bits.bit_length() // 7))
    return bytes(
        bits >> 7 * group & 0x7F | (0x80 if group < count - 1 else 0)
        for group in range(count)
    )


def tag(number: int, wire: int) -> bytes:
    return varint(number << 3 | wire)


def field_bytes(number: int, data: bytes) -> bytes:
    return tag(number, 2) + varint(len(data)) + data


def field_int(number: int, value: int) -> bytes:
    return tag(number, 0) + varint(value)


def occ(
    symbol: str,
    line: int,
    start: int,
    end: int,
    *,
    definition: bool = False,
    typed: bool = False,
) -> bytes:
    span = (
        field_bytes(
            8, field_int(1, line) + field_int(2, start) + field_int(3, end)
        )
        if typed
        else field_bytes(1, varint(line) + varint(start) + varint(end))
    )
    roles = field_int(3, 1) if definition else b""
    return span + field_bytes(2, symbol.encode()) + roles


def doc(path: str, *occurrences: bytes) -> bytes:
    return field_bytes(
        2,
        field_bytes(1, path.encode())
        + b"".join(field_bytes(2, o) for o in occurrences),
    )


def index(*docs: bytes) -> bytes:
    return field_bytes(1, b"") + b"".join(docs)


TOTAL, INVOICE, AMOUNT = (
    "py . shop billing/total().",
    "py . shop billing/Invoice#",
    "py . shop billing/Invoice#amount().",
)
CALLER: Final = """\
from billing import total as t


def report(inv):
    return t(inv.items)


def total(x):
    return x
"""


def billing_index(*, typed: bool = False) -> bytes:
    return index(
        doc(
            "billing.py",
            occ(TOTAL, 5, 4, 9, definition=True, typed=typed),
            occ(INVOICE, 9, 6, 13, definition=True, typed=typed),
            occ(AMOUNT, 14, 8, 14, definition=True, typed=typed),
            occ(TOTAL, 15, 15, 20, typed=typed),
            occ(AMOUNT, 19, 20, 26, typed=typed),
            occ("local 0", 6, 15, 16, typed=typed),
        ),
        doc(
            "caller.py",
            occ(TOTAL, 0, 21, 26, typed=typed),
            occ(TOTAL, 4, 11, 12, typed=typed),
            occ(
                "py . shop caller/total().",
                7,
                4,
                9,
                definition=True,
                typed=typed,
            ),
        ),
    )


IMPL_SRC: Final = """\
class Priced:
    def price(self):
        raise NotImplementedError


class Book(Priced):
    def price(self):
        return 1
"""


def symbol_info(symbol: str, implements: str) -> bytes:
    relationship = field_bytes(1, implements.encode()) + field_int(3, 1)
    return field_bytes(1, symbol.encode()) + field_bytes(4, relationship)
