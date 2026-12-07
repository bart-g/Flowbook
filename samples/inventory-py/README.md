# inventory

A small stock-keeping tool. It reads items from a CSV file, finds the items to reorder, and
prints a report. Python 3.9 or later, standard library only. No network needed.

## Use
```
python3 -m inventory report data/sample.csv
```

## Build and test
Run from this folder:
```
python3 -m compileall -q inventory     # build (byte-compile)
python3 -m unittest discover -s tests -t .
```

## Layout
- `inventory/stock.py`: items, CSV loading, reorder rule, total value.
- `inventory/report.py`: the text report.
- `inventory/__main__.py`: the command line.
- `tests/`: unit tests.
- `data/sample.csv`: example input.
- `tickets/`: open tickets, as Markdown.
