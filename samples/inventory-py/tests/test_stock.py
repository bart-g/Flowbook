import os
import tempfile
import unittest
from decimal import Decimal

from inventory.stock import Item, StockError, load_csv, needs_reorder, total_value

HERE = os.path.dirname(os.path.abspath(__file__))
SAMPLE = os.path.join(HERE, "..", "data", "sample.csv")


def item(sku="X-1", quantity=5, reorder_level=2, unit_price="1.00"):
    return Item(sku, "Thing", quantity, reorder_level, Decimal(unit_price))


class LoadCsvTest(unittest.TestCase):
    def test_loads_sample_file(self):
        items = load_csv(SAMPLE)
        self.assertEqual([i.sku for i in items], ["A-100", "A-101", "B-200", "C-300"])
        self.assertEqual(items[2].quantity, 3)
        self.assertEqual(items[2].unit_price, Decimal("2.50"))

    def test_bad_number_names_the_line(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "bad.csv")
            with open(path, "w", encoding="utf-8") as handle:
                handle.write("sku,name,quantity,reorder_level,unit_price\n")
                handle.write("A-1,Pen,4,1,0.50\n")
                handle.write("A-2,Pencil,four,1,0.30\n")
            with self.assertRaises(StockError) as ctx:
                load_csv(path)
            self.assertIn("line 3", str(ctx.exception))

    def test_negative_quantity_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "neg.csv")
            with open(path, "w", encoding="utf-8") as handle:
                handle.write("sku,name,quantity,reorder_level,unit_price\n")
                handle.write("A-1,Pen,-1,1,0.50\n")
            with self.assertRaises(StockError):
                load_csv(path)


class NeedsReorderTest(unittest.TestCase):
    def test_item_below_level_is_listed(self):
        low = item(sku="LOW", quantity=1, reorder_level=3)
        self.assertEqual(needs_reorder([low]), [low])

    def test_item_above_level_is_not_listed(self):
        self.assertEqual(needs_reorder([item(quantity=9, reorder_level=3)]), [])

    def test_keeps_input_order(self):
        a = item(sku="A", quantity=0, reorder_level=1)
        b = item(sku="B", quantity=1, reorder_level=4)
        self.assertEqual(needs_reorder([a, b]), [a, b])


class TotalValueTest(unittest.TestCase):
    def test_sums_quantity_times_price(self):
        items = [item(quantity=2, unit_price="1.25"), item(quantity=3, unit_price="0.10")]
        self.assertEqual(total_value(items), Decimal("2.80"))

    def test_empty_list_is_zero(self):
        self.assertEqual(total_value([]), Decimal("0"))


if __name__ == "__main__":
    unittest.main()
