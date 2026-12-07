"""Shared plumbing for the T06 verbs. Exit codes: 0 ok, 1 error, 2 refused, 3 contract failed."""

import sys

from . import ops, project, records, stamp


def context(args, need_actor=True):
    root, cfg = project.load_project()
    actor = project.actor_from_env() if need_actor else {"kind": "hook", "id": "reader"}
    return ops.Context(root=root, config=cfg, actor=actor, channel="agent")


def run(fn, need_actor=True):
    def handler(args):
        try:
            return fn(context(args, need_actor), args) or 0
        except ops.ContractFailed as e:
            print(f"flowbook: contract failed: {', '.join(e.missing)}", file=sys.stderr)
            return 3
        except ops.Refused as e:
            print(f"flowbook: refused: {e}", file=sys.stderr)
            return 2
        except (project.ProjectError, records.RecordError, stamp.StampError) as e:
            print(f"flowbook: error: {e}", file=sys.stderr)
            return 1
    return handler


def kv(text):
    """'a=1,b=2' -> {'a': '1', 'b': '2'}"""
    out = {}
    for part in text.split(","):
        k, sep, v = part.partition("=")
        if not sep:
            raise SystemExit(f"expected key=value, got {part!r}")
        out[k.strip()] = v.strip()
    return out
