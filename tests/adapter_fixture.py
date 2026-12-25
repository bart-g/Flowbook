"""Hook settings for adapter tests on the fake (not a test module).

`spawn` needs hook settings (HSI review S1), and the adapter reads authority, records and staging
from the project config (S2). So every test that starts an agent gets a scratch Flowbook project
with a valid config, made once per process, and the builder's own text for its worker.
"""

import atexit
import os
import shutil
import subprocess
import tempfile

from flowbook.hooks import settings

CONFIG = """version = 1
paid_builds = ["make deploy*"]
[levels]
default = "L1"
[levels.L1]
gates = []
[flows.task]
stages = [{id = "work", skill = "work.md", read_only = true}]
"""
_PROJECTS = {}


def project(name="repo"):
    """A git repo with .flowbook/config.toml and a records folder; `name` may hold a space."""
    if name not in _PROJECTS:
        tmp = os.path.realpath(tempfile.mkdtemp(prefix="fbhsi-"))
        atexit.register(shutil.rmtree, tmp, True)
        root = os.path.join(tmp, name)
        os.makedirs(os.path.join(root, ".flowbook"))
        with open(os.path.join(root, ".flowbook", "config.toml"), "w") as f:
            f.write(CONFIG)
        with open(os.path.join(root, ".flowbook", "work.md"), "w") as f:
            f.write("work\n")
        os.makedirs(os.path.join(root, ".flowbook", "records"))     # `flowbook init` makes it
        subprocess.run(["git", "init", "-q", root], check=True, capture_output=True, timeout=30)
        _PROJECTS[name] = root
    return _PROJECTS[name]


def hooks(path, task="T1", repo=None, **kw):
    """The builder's text for the worker of `task` in worktree `path`."""
    return settings.worker_settings_json(task, repo or project(), [path], **kw)


def start(path, task="T1", repo=None, **kw):
    """The spawn keywords a worker needs: its task, its hook settings and its repo (the adapter
    takes the project from the worktree only when the worktree exists; review R2-N5)."""
    return {"task": task, "hook_settings": hooks(path, task, repo, **kw), "repo": repo or project()}
