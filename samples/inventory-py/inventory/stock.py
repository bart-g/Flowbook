"""Stock items and the rules for reordering them."""

import csv
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation


@dataclass(frozen=True)
class Item:
    sku: str
    name: str
    quantity: int
    reorder_level: int
    unit_price: Decimal


class StockError(ValueError):
    """Raised when a stock file has a bad row."""


def parse_row(row, line):
    """Turn one CSV row (a dict) into an Item. `line` is used in error messages."""
    try:
        quantity = int(row["quantity"])
        reorder_level = int(row["reorder_level"])
        unit_price = Decimal(row["unit_price"])
    except (KeyError, ValueError, InvalidOperation) as exc:
        raise StockError(f"line {line}: {exc}") from exc
    if quantity < 0 or reorder_level < 0:
        raise StockError(f"line {line}: quantity and reorder_level must not be negative")
    return Item(
        sku=row["sku"].strip(),
        name=row["name"].strip(),
        quantity=quantity,
        reorder_level=reorder_level,
        unit_price=unit_price,
    )


def load_csv(path):
    """Read items from a CSV file with a header row.

    Columns: sku, name, quantity, reorder_level, unit_price.
    """
    with open(path, newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        # Line 1 is the header, so the first data row is line 2.
        return [parse_row(row, line) for line, row in enumerate(reader, start=2)]


def needs_reorder(items):
    """Return the items whose quantity is at or below their reorder level.

    The result keeps the input order.
    """
    return [item for item in items if item.quantity < item.reorder_level]


def total_value(items):
    """Return the total stock value: the sum of quantity * unit_price."""
    return sum((item.quantity * item.unit_price for item in items), Decimal("0"))
