"""Command line: python3 -m inventory report <file.csv>"""

import argparse
import sys

from .report import format_report
from .stock import StockError, load_csv


def main(argv=None):
    parser = argparse.ArgumentParser(prog="inventory", description="Stock report tool.")
    commands = parser.add_subparsers(dest="command", required=True)
    report = commands.add_parser("report", help="print a stock report for a CSV file")
    report.add_argument("path", help="CSV file with columns sku,name,quantity,reorder_level,unit_price")
    args = parser.parse_args(argv)

    try:
        items = load_csv(args.path)
    except (OSError, StockError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    sys.stdout.write(format_report(items))
    return 0


if __name__ == "__main__":
    sys.exit(main())
