"""Launcher for the Flowbook hooks: `python3 -I -S -B <this file> pre-tool-use|stop [options]`.

Fail closed from the first line (review S1): `-I` keeps PYTHONPATH, the user site and the
script's folder out, `-S` skips site-packages and its `.pth` files, and this file adds its own
package folder at the END of the path, so a planted module cannot shadow the standard library.
Any error while importing is answered with a deny, never with silence.
"""

import sys

_DENY = ('{"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny", '
         '"permissionDecisionReason": "Flowbook hook could not start (%s); denied to be safe. '
         'Tell the manager."}}')


def _fail(e):
    name = type(e).__name__.replace('"', "")
    if sys.argv[1:2] == ["stop"]:
        sys.stdout.write('{"decision": "block", "reason": "Flowbook hook H4 could not start (%s)."}'
                         % name)
    else:
        sys.stdout.write(_DENY % name)
    sys.stdout.flush()
    sys.exit(0)


try:
    import os
    _parent = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    sys.path.append(_parent)
    import flowbook.hooks.entry as _entry
    if os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(_entry.__file__)))) \
            != _parent:
        raise ImportError("flowbook was imported from another folder")
except BaseException as _e:        # noqa: BLE001 - SystemExit and KeyboardInterrupt included
    _fail(_e)

if __name__ == "__main__":
    try:
        sys.exit(_entry.main())
    except BaseException as _e:    # noqa: BLE001
        if isinstance(_e, SystemExit) and _e.code in (0, None):
            raise
        _fail(_e)
