"""`flowbook render`: re-render files from the records (spec §11.2, §9).

A verb with several kinds: each module in `flowbook/render_kinds/` adds one kind with its own
`register(subparsers)`. Rendering writes no event and never changes task state.
"""

import importlib
import pkgutil

from .. import render_kinds


def discover_kinds():
    """The names of the kind modules, sorted."""
    return sorted(m.name for m in pkgutil.iter_modules(render_kinds.__path__)
                  if not m.name.startswith("_"))


def register(subparsers):
    p = subparsers.add_parser("render", help="re-render task.md, the board and other views "
                                             "from the records (writes no event)")
    sub = p.add_subparsers(dest="render_kind", metavar="<kind>", required=True)
    for name in discover_kinds():
        importlib.import_module(f"{render_kinds.__name__}.{name}").register(sub)
