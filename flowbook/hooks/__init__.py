"""Flowbook's enforcement hooks for Claude Code (the Claude adapter, T16).

A guard against mistakes and plain attempts, not a barrier (decision M2-9, docs/hooks.md).

- H1: commit, push, ref moves and posts (rule_git.py, rule_post.py)
- H2: one-use paid-build approval, decision M2-6 (rule_paid_build.py)
- H3: gate lock while the task is at a gate, shipped or closed (rule_gatelock.py)
- H4: a `STATUS:` line at turn end (stop_status.py)
- `flowbook human` without a one-time code, decision M2-1 (rule_human.py)
- writes into protected places (rule_paths.py, rule_trees.py)

T29 adds the usage and lifecycle hooks (usage.py) and the manager turn-end guard (guard.py),
which fail open (usage_run.py). Delivered per worker with `claude --settings` (settings.py);
enforcement hooks run by run.py. Claude Code is named
only in this package and its docs (docs/hooks.md).
"""
