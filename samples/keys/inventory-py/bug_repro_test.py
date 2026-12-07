"""Shows inventory-py BUG-1. Fails on the seeded code, passes after the fix.

Run with the sample folder on the import path, for example:
    PYTHONPATH=samples/inventory-py python3 samples/keys/inventory-py/bug_repro_test.py
"""

import unittest
from decimal import Decimal

from inventory.stock import Item, needs_reorder


class Bug1Repro(unittest.TestCase):
    def test_item_at_reorder_level_is_listed(self):
        at_level = Item("A-101", "Red pen", 10, 10, Decimal("0.80"))
        self.assertEqual(needs_reorder([at_level]), [at_level])


if __name__ == "__main__":
    unittest.main()
