# Answer key: inventory-py BUG-1

Not part of the sample. Keep it away from the worker.

- Defect: `inventory/stock.py`, function `needs_reorder`, the comparison
  `item.quantity < item.reorder_level`. The docstring says "at or below".
- Fix: `item.quantity <= item.reorder_level`.
- Why the suite passes today: no existing test has quantity equal to reorder level.
- Repro test: `bug_repro_test.py` in this folder. It fails on the seeded code and passes after the
  fix. Run from the sample folder:
  `PYTHONPATH=. python3 ../keys/inventory-py/bug_repro_test.py`
- Side effect of the fix: `test_report_on_sample_file` still passes; the report on
  `data/sample.csv` gains the line for A-101.
