"""`flowbook record`: evidence, note, question, correction, lesson, raise, draft, withdraw, more
(spec §11.2).

Each kind is one module in `flowbook/record_kinds/` with `register(subparsers)`. This verb only
discovers them, so tasks that add a kind write their own file and nothing else.
"""

import importlib
import pkgutil

from .. import record_kinds


def discover_kinds():
    """The names of the kind modules, sorted."""
    return sorted(m.name for m in pkgutil.iter_modules(record_kinds.__path__)
                  if not m.name.startswith("_"))


def register(subparsers):
    p = subparsers.add_parser("record", help="record evidence, notes, questions and more")
    sub = p.add_subparsers(dest="record_kind", metavar="<kind>", required=True)
    for name in discover_kinds():
        importlib.import_module(f"{record_kinds.__name__}.{name}").register(sub)
