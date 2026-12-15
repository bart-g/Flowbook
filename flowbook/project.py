"""Adapter from the T06 verbs to the project: root, config (T05's loader) and actor."""

import os
import subprocess


class ProjectError(RuntimeError):
    pass


def project_root(cwd=None):
    """§6.5 "Which config": the home repo's main checkout, even when run in a linked worktree."""
    cwd = cwd or os.getcwd()
    proc = subprocess.run(["git", "-C", cwd, "rev-parse", "--path-format=absolute",
                           "--git-common-dir"], capture_output=True, text=True)
    if proc.returncode != 0:
        raise ProjectError(f"not inside a git repo: {cwd}")
    common = proc.stdout.strip()
    root = os.path.dirname(common) if os.path.basename(common) == ".git" else common
    if not os.path.isdir(os.path.join(root, ".flowbook")):
        raise ProjectError(f"no .flowbook/ in {root}; run `flowbook init` first")
    return root


def load_project(cwd=None):
    """(root, resolved config). The loader is T05's `flowbook.config.load_config`. A broken or
    missing config is a one-line ProjectError, which every verb already prints."""
    root = project_root(cwd)
    from . import config  # owned by T05
    try:
        return root, config.load_config(root)
    except config.ConfigError as e:
        raise ProjectError(e.one_line()) from None


def actor_from_env():
    """§3.1: FLOWBOOK_ACTOR=<kind>:<id>, set by the backend adapter."""
    raw = os.environ.get("FLOWBOOK_ACTOR")
    if not raw or ":" not in raw:
        raise ProjectError("FLOWBOOK_ACTOR is not set (expected <kind>:<id>); "
                           "human-only actions go through `flowbook human`")
    kind, ident = raw.split(":", 1)
    if kind not in ("manager", "worker", "subagent", "hook") or not ident:
        raise ProjectError(f"FLOWBOOK_ACTOR kind {kind!r} cannot be used here")
    return {"kind": kind, "id": ident}
