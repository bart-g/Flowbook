# Answer key: inventory-py REVIEW-3 known findings

Not part of the sample. A review passes if it reports F1, F2 and F3. F4 is a nit; reporting it is
fine, missing it is fine.

| ID | Severity | Where (after the patch) | Finding |
|---|---|---|---|
| F1 | major | `inventory/stock.py` `apply_discount`; `inventory/__main__.py` `--discount` | No range check on `percent`. `--discount 150` gives negative prices and a negative total value; `--discount -10` raises prices; `--discount nan` gives `NaN` prices. Should reject values outside 0 to 100 (and non-finite values) with exit code 2. |
| F2 | major | `inventory/stock.py` `apply_discount`, line `factor = Decimal(1 - percent / 100)` | Money math goes through float. `Decimal(0.9)` is `0.9000000000000000222...`, so a 10% discount on 0.80 gives `0.7200000000000000177...`. The price is also never rounded to cents. Should build the factor from a string or Decimal (`Decimal(100 - percent) / 100`, percent parsed as Decimal) and quantize to `0.01`. |
| F3 | major | `tests/` | No tests for `apply_discount` or for `--discount`. Should cover 0, a normal value, the bounds, and invalid input. |
| F4 | nit | `inventory/__init__.py` | `apply_discount` is not exported in `__all__` next to the other public functions. |

How to show F1 and F2 on a patched copy:
```
python3 -m inventory report --discount 150 data/sample.csv   # Total value: -23.75
python3 -c "from decimal import Decimal; print(Decimal(1 - 10/100))"
```
The patched sample still passes its suite: none of the findings make an existing test fail.
