"""The `flowbook` command line.

The parser is built by discovering every module in `flowbook/verbs/` and calling its
`register(subparsers)`. A verb's `register` adds its subparser and sets `func` with
`set_defaults(func=...)`; `func(args)` returns the exit code.
"""

from __future__ import annotations

import argparse
import importlib
import pkgutil

from flowbook import verbs


def discover_verbs():
    """Return the names of the verb modules, sorted."""
    return sorted(m.name for m in pkgutil.iter_modules(verbs.__path__) if not m.name.startswith("_"))


def build_parser():
    parser = argparse.ArgumentParser(prog="flowbook", description="Flowbook: a workflow for coding agents.")
    sub = parser.add_subparsers(dest="verb", metavar="<verb>")
    for name in discover_verbs():
        module = importlib.import_module(f"{verbs.__name__}.{name}")
        module.register(sub)
    return parser


def main(argv=None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not getattr(args, "func", None):
        parser.print_help()
        return 2
    return int(args.func(args) or 0)
