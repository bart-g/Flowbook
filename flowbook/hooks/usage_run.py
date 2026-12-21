"""Launcher for the usage hooks and the manager turn-end guard (T29):
`python3 -I -S -B <this file> <event> [options]`.

Unlike run.py (the enforcement hooks, which fail closed), these fail OPEN and silent: an error at
any point, the import included, exits 0 with no output, so a broken usage hook never blocks a turn
or a prompt. Only the status line prints something on an error, a plain fallback line. The path
rules are those of run.py: `-I -S`, and this package's folder is added at the END of the path.
"""

import sys


def _quiet_exit():
    if sys.argv[1:2] == ["status"]:
        sys.stdout.write("flowbook\n")
    sys.stdout.flush()
    sys.exit(0)


try:
    import os
    _parent = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    sys.path.append(_parent)
    import flowbook.hooks.guard as _guard
    import flowbook.hooks.usage as _usage
    for _m in (_guard, _usage):
        if os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(_m.__file__)))) \
                != _parent:
            raise ImportError("flowbook was imported from another folder")
except BaseException:              # noqa: BLE001 - fail open, SystemExit included
    _quiet_exit()

if __name__ == "__main__":
    try:
        _argv = sys.argv[1:]
        _main = _guard.main if _argv[:1] and _argv[0] in _guard.EVENTS else _usage.main
        _main(_argv, sys.stdin, sys.stdout)
    except BaseException:          # noqa: BLE001
        sys.exit(0)
    sys.exit(0)
