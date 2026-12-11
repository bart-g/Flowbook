"""`flowbook record draft <task> <file> --target <t>`: take an outbox draft in (spec §2.2, §8.9).

A kind under the `record` verb (owned by T08). The draft is a file in the task's staging folder,
`<home worktree>/<records.staging>/<task>/<file>`. The CLI numbers it, hashes it and copies it to
`outbox/<n>.md`; there is no option for a number, a hash or a path in the records.
"""

from .. import outbox
from ..verbkit import run


def _draft(c, a):
    ev = outbox.add(c, a.id, a.file, a.target)
    d = ev["data"]
    print(f"{a.id}: draft {d['n']} ({d['target']}) at {d['path']}, sha256 {d['sha256'][:12]}")
    print(f"a human approves it with: flowbook human post {a.id} {d['n']}")


def register(subparsers):
    p = subparsers.add_parser("draft", help="outbox.drafted: take a draft from the staging folder")
    p.add_argument("id")
    p.add_argument("file", help="path relative to the task's staging folder")
    p.add_argument("--target", required=True,
                   help="where it would be posted, for example change-request-comment")
    p.set_defaults(func=run(_draft))
