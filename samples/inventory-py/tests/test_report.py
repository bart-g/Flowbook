import io
import os
import unittest
from contextlib import redirect_stderr, redirect_stdout
from decimal import Decimal

from inventory.__main__ import main
from inventory.report import format_report
from inventory.stock import Item

HERE = os.path.dirname(os.path.abspath(__file__))
SAMPLE = os.path.join(HERE, "..", "data", "sample.csv")


class FormatReportTest(unittest.TestCase):
    def test_report_with_nothing_to_reorder(self):
        items = [Item("A-1", "Pen", 10, 2, Decimal("0.50"))]
        self.assertEqual(format_report(items), "Items: 1\nTotal value: 5.00\nReorder: none\n")

    def test_report_lists_low_items(self):
        items = [Item("A-1", "Pen", 1, 2, Decimal("0.50"))]
        text = format_report(items)
        self.assertIn("Reorder:\n  A-1  Pen  (1 left, level 2)\n", text)


class CommandLineTest(unittest.TestCase):
    def run_main(self, argv):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = main(argv)
        return code, out.getvalue(), err.getvalue()

    def test_report_on_sample_file(self):
        code, out, _ = self.run_main(["report", SAMPLE])
        self.assertEqual(code, 0)
        self.assertTrue(out.startswith("Items: 4\nTotal value: 47.50\n"))
        self.assertIn("B-200", out)
        self.assertIn("C-300", out)

    def test_missing_file_exits_2(self):
        code, _, err = self.run_main(["report", "no-such-file.csv"])
        self.assertEqual(code, 2)
        self.assertIn("error:", err)


if __name__ == "__main__":
    unittest.main()
