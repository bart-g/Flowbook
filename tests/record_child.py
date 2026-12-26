"""Child process for the kill and concurrency tests (not a test module).

Usage: python3 record_child.py <spec.json>
spec: {"root", "cfg", "actor", "op": "stage_done" | "notes" | "append" | "stages",
       "task", "count", "tag", "type", "data", "channel"}
"""

import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from flowbook import ops, records  # noqa: E402

import record_helpers as h  # noqa: E402


def main():
    with open(sys.argv[1]) as f:
        spec = json.load(f)
    if spec.get("fault"):          # test-only fault point, set in code, never from the env
        records.FAULT = (spec["fault"], spec["mark"])
    c = ops.Context(root=spec["root"], config=spec["cfg"], actor=spec["actor"],
                    channel=spec.get("channel", "agent"))
    if spec["op"] == "stage_done":
        ops.stage_done(c, spec["task"])
    elif spec["op"] == "notes":
        for i in range(spec["count"]):
            ops.append(c, spec["task"], "note.added",
                       {"kind": "note", "text": f"{spec['tag']}-{i}"})
    elif spec["op"] == "append":
        ops.append(c, spec["task"], spec["type"], spec["data"])
    elif spec["op"] == "stages":       # multi-event batches: two full stages
        h.run_stage(spec["root"], spec["cfg"], spec["task"], c)
        h.run_stage(spec["root"], spec["cfg"], spec["task"], c, {"PLAN.md": "plan"})
    else:
        raise SystemExit("unknown op")


if __name__ == "__main__":
    main()
