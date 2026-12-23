"""The hook settings file of one worker start (decision M2-14), for any backend adapter.

A backend that types the start command into a terminal cannot pass the settings inline: macOS
cuts a typed line at 1,024 bytes. So the adapter checks the caller's builder text
(guards.check_hook_settings), rebuilds it with `settings_file=<file>`, and writes that text itself:

- Where: `<records>/usage/settings/<agent name>-<tag>.json`, a new file for every start (`tag`:
  8 random hex digits), so two starts of one name never share or replace a file. The records
  folder is on the hooks' protected list, and the hook command names the file
  (`--settings-file`), so an agent write to it, or next to it, is denied. `usage/` is in the
  records repo's .gitignore. The records folder must exist (`flowbook init` makes it, with its
  repo); only `usage/` and `usage/settings/` are made here, and `usage/settings/` must resolve to
  that place inside the records folder: no link on the way.
- How: created exclusively (O_EXCL, O_NOFOLLOW), mode 0600, in a folder of mode 0700. Any write
  error is Refused (`hook_file`).
- When: after every check, once the name is free, right before the agent starts. Never read back,
  never taken from a caller; callers pass neither settings nor a path.
- After: if the start fails, the file is removed. After a good start, the older files of that
  name (and temp files of an older version) are removed. So a stopped worker's file stays as the
  record of what it ran with, until the next good start of that name. A crash between the write
  and the start can leave one file, which the next good start of that name removes.
- Project: with no `repo` (a start in an existing workspace), `--project` must be the main
  checkout of the git repo that holds the worktree (review R2-N5).
"""

import os
import re
import secrets
import subprocess

from flowbook.adapters.guards import Refused, check_hook_settings, check_start_line


def main_checkout(path):
    """The main checkout of the git repo that holds folder `path`, else Refused."""
    def no(why):
        return Refused("bad_hook_settings", f"cannot tell the project of {path!r} ({why}); "
                                            "pass repo=<main checkout>")
    if not (isinstance(path, str) and os.path.isdir(path)):
        raise no("no such folder")
    try:
        p = subprocess.run(["git", "-c", "core.fsmonitor=false", "-C", path, "rev-parse",
                            "--path-format=absolute", "--git-common-dir"],
                           capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise no(type(e).__name__) from None
    common = p.stdout.strip()
    if p.returncode or os.path.basename(common) != ".git":
        raise no("not in a git checkout")
    return os.path.dirname(common)


class HookFile:
    def __init__(self, text, path, task, repo, name):
        if repo is None and type(text) is str:      # bad text: let the check say why
            repo = main_checkout(path)
        self.name, tag = name, secrets.token_hex(4)
        self.path, self.text = check_hook_settings(text, path, task, repo, name=name, tag=tag)

    def argv(self, kind, model, args):
        """The agent's args: model, the settings file, then the checked native args."""
        argv = ["--model", model, "--settings", self.path] + list(args)
        check_start_line(kind, argv)
        return argv

    def start(self, run):
        """Write the file, then `run()` the start: on failure remove the file, on success the
        older files of this name. Returns what `run()` returns."""
        self.write()
        try:
            out = run()
        except BaseException:
            _remove(self.path)
            raise
        self.sweep()
        return out

    def write(self):
        folder = os.path.dirname(self.path)
        usage, records = os.path.dirname(folder), os.path.dirname(os.path.dirname(folder))
        if not os.path.isdir(records):
            raise Refused("bad_hook_settings", f"the records folder {records} does not exist; "
                                               "run `flowbook init` first")
        made = False
        try:
            for d in (usage, folder):          # checked before anything is made inside
                if os.path.islink(d) or (os.path.lexists(d) and not os.path.isdir(d)):
                    raise Refused("hook_file", f"{d} must be a plain folder inside the records "
                                               "folder, with no link on the way")
                if not os.path.lexists(d):
                    os.mkdir(d, 0o700)
            os.chmod(folder, 0o700)
            fd = os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
            made = True
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(self.text)
                f.flush()
                os.fsync(f.fileno())
        except OSError as e:
            if made:
                _remove(self.path)
            raise Refused("hook_file", f"cannot write {self.path} ({type(e).__name__}: "
                                       f"{e.strerror or e})") from None
        return self.path

    def sweep(self):
        """Remove the older settings files of this name; never another name's, never a folder."""
        folder, own = os.path.dirname(self.path), os.path.basename(self.path)
        old = re.compile(re.escape(self.name) + r"(-[0-9a-f]{8})?\.json|\..*\.flowbook-tmp")
        try:
            names = os.listdir(folder)
        except OSError:
            return
        for n in names:
            if n != own and old.fullmatch(n):
                _remove(os.path.join(folder, n))


def _remove(path):
    try:
        if not os.path.isdir(path) or os.path.islink(path):
            os.remove(path)
    except OSError:
        pass
