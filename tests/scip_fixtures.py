from typing import Final


def varint(value: int) -> bytes:
    remaining = value & ((1 << 64) - 1)
    out = bytearray()
    while True:
        byte = remaining & 0x7F
        remaining >>= 7
        out.append(byte | (0x80 if remaining else 0))
        if not remaining:
            return bytes(out)


def tag(number: int, wire: int) -> bytes:
    return varint(number << 3 | wire)


def field_bytes(number: int, data: bytes) -> bytes:
    return tag(number, 2) + varint(len(data)) + data


def field_int(number: int, value: int) -> bytes:
    return tag(number, 0) + varint(value)


def occ(
    symbol: str,
    at: tuple[int, int, int],
    *,
    definition: bool = False,
    typed: bool = False,
) -> bytes:
    line, start, end = at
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
            occ(TOTAL, (5, 4, 9), definition=True, typed=typed),
            occ(INVOICE, (9, 6, 13), definition=True, typed=typed),
            occ(AMOUNT, (14, 8, 14), definition=True, typed=typed),
            occ(TOTAL, (15, 15, 20), typed=typed),
            occ(AMOUNT, (19, 20, 26), typed=typed),
            occ("local 0", (6, 15, 16), typed=typed),
        ),
        doc(
            "caller.py",
            occ(TOTAL, (0, 21, 26), typed=typed),
            occ(TOTAL, (4, 11, 12), typed=typed),
            occ(
                "py . shop caller/total().",
                (7, 4, 9),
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
