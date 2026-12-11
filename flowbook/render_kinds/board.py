"""`flowbook render board`: board.md from the records alone (spec §9.2)."""

from .. import board
from ..verbkit import run


def _board(c, a):
    rec = c.records
    if a.stdout:
        print(board.render_records(rec), end="")
        return 0
    with rec.lock():
        rec.ensure_repo()
        board.write(rec)
        rec.commit("render: board.md")
    print(board.path(rec))
    return 0


def register(subparsers):
    p = subparsers.add_parser("board", help="render board.md from every task's events")
    p.add_argument("--stdout", action="store_true", help="print the board; write nothing")
    p.set_defaults(func=run(_board, need_actor=False))
