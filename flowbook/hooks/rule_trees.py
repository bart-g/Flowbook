"""Commands that write files whose names the command line does not show (review NB1, NS6).

`git apply`, `patch`, `tar -x`, `unzip`, `cpio`, `pax`, `7z`, `rsync`, `ditto`, `cp -R folder/.`
and `python3 -m zipfile|tarfile -e` take the file names from a patch, an archive or a folder. The
hook does not read those. It works out the folder the command writes into and denies the command
when that folder holds a protected place. Writing into a folder that holds none stays allowed:
`tar -xf a.tar -C vendor`, `unzip a.zip -d vendor`, `cp -R assets/. out/`.

`git apply` is judged by the folder it runs in: git itself never writes `.git` and, in a
subfolder, skips files outside it. So it passes in a linked worktree and is denied where the
folder holds `.flowbook`.

`targets(cmd, cwd)` returns (folders, files, reason): folders the command fills with files it does
not name, files it creates by a name that can be read, and a deny reason when the form itself is
not allowed.
"""

import glob
import os
import re

EXTRACT = {"tar", "bsdtar", "gtar", "unzip", "cpio", "pax", "patch", "gpatch", "7z", "7za", "7zz",
           "unar", "ditto", "rsync"}
COPY = {"cp", "gcp", "mv", "gmv", "ln", "install"}
PROGS = EXTRACT | COPY
INSTEAD = ("Name a folder that holds no protected place (for example `-C vendor`, `-d vendor`), or "
           "change the files with the edit tools.")
READ_APPLY = {"--check", "--stat", "--numstat", "--summary"}


def _values(args, short, long_=()):
    """Values of an option: `-C dir`, `-Cdir`, `--directory dir`, `--directory=dir`."""
    out = []
    for i, a in enumerate(args):
        nxt = args[i + 1] if i + 1 < len(args) else ""
        if a == short or a in long_:
            out.append(nxt)
        elif a.startswith(short) and len(a) > 2 and not a.startswith("--"):
            out.append(a[2:])
        else:
            out += [a[len(n) + 1:] for n in long_ if a.startswith(n + "=")]
    return out


def _flag(args, letters, long_=()):
    """A short flag among bundled letters, or one of the long names."""
    return any(a.split("=", 1)[0] in long_ or
               (re.fullmatch(r"-[A-Za-z0-9]+", a) and set(a[1:]) & set(letters)) for a in args)


def _names(args):
    return [a for a in args if not a.startswith("-")]


def _tar(args):
    bundle = args[0] if args and re.fullmatch(r"[A-Za-z]+", args[0]) else ""
    if not ("x" in bundle or _flag(args, "x", ("--extract", "--get"))):
        return [], None
    if "P" in bundle or _flag(args, "P", ("--absolute-names", "--absolute-paths")):
        return [], "`tar -P` writes to the absolute paths in the archive"
    dirs = _values(args, "-C", ("--directory", "--cd"))
    return (["."] if "C" in bundle or not dirs else dirs), None


def _unzip(args):
    if _flag(args, "lptvzZ"):
        return [], None
    if any(a.startswith("-") and ":" in a for a in args):
        return [], "`unzip -:` writes outside the target folder"
    return _values(args, "-d") or ["."], None


def _extract(prog, args):
    if prog in ("tar", "bsdtar", "gtar"):
        return _tar(args)
    if prog == "unzip":
        return _unzip(args)
    if prog in ("patch", "gpatch"):
        if _flag(args, "", ("--dry-run", "--version", "--help")):
            return [], None
        return _values(args, "-d", ("--directory",)) or ["."], None
    if prog == "cpio":
        if _flag(args, "i", ("--extract",)) and not _flag(args, "t", ("--list",)):
            return [], "`cpio -i` can write to absolute paths in the archive"
        return (_names(args)[-1:] or ["."], None) if _flag(args, "p", ("--pass-through",)) \
            else ([], None)
    if prog == "pax":
        return ([], "`pax -r` can write to absolute paths in the archive") if _flag(args, "r") \
            else ([], None)
    if prog.startswith("7z"):
        if not args or args[0] not in ("x", "e"):
            return [], None
        return _values(args, "-o") or ["."], None
    if prog == "unar":
        return _values(args, "-o", ("--output-directory",)) or ["."], None
    return _names(args)[-1:], None          # ditto


def _into(args, cwd, contents):
    """cp, mv, ln, install, rsync: where each source lands. (folders filled, files made)."""
    names = _names(args)
    to = _values(args, "-t", ("--target-directory",))
    if to:
        dest, sources = to[-1], [n for n in names if n != to[-1]]
    elif len(names) >= 2:
        dest, sources = names[-1], names[:-1]
    else:
        return [], []
    full = os.path.join(cwd, os.path.expanduser(dest))
    if not (to or os.path.isdir(full)):
        return ([dest] if contents else []), [dest]
    folders, files = [], []
    for src in sources:
        for s in (glob.glob(os.path.join(cwd, src)) if set(src) & set("*?[") else None) or [src]:
            base = os.path.basename(s)
            if base in ("", ".", "..") or "{}" in s or set(base) & set("*?["):
                folders.append(dest)                    # the contents land in `dest` itself
            else:
                files.append(os.path.join(dest, base))
                if contents:
                    folders.append(os.path.join(dest, base))
    return folders, files


def targets(c, cwd):
    prog, args = c.prog, [str(a) for a in c.argv[1:]]
    if prog in COPY:
        folders, files = _into(args, cwd, _flag(args, "rRa", ("--recursive", "--archive")))
        return folders, files, None
    if prog == "rsync":
        folders, files = _into(args, cwd, True)
        return folders, files, None
    if prog in EXTRACT:
        folders, reason = _extract(prog, args)
        return folders, [], reason
    if "-m" in args:
        k = args.index("-m")
        if args[k + 1:k + 2] in (["zipfile"], ["tarfile"]) and \
                _flag(args[k + 2:], "e", ("--extract",)):
            return _names(args[k + 2:])[1:] or ["."], [], None
    return [], [], None


def git_targets(c, cwd):
    """The same for `git apply`, `git am` and `git mv`: (folder git runs in, folders, files)."""
    from . import rule_git
    i, dirs, bad = rule_git._split_global(c.argv, c.dynamic)
    if bad or i >= len(c.argv):
        return cwd, [], []
    where, sub, args = rule_git.folder(cwd, dirs), c.argv[i], list(c.argv[i + 1:])
    if sub == "am" or (sub == "apply" and (not set(args) & READ_APPLY or "--apply" in args)):
        return where, ["."], []
    if sub == "mv":
        folders, files = _into(args, where, False)
        return where, folders, files
    return where, [], []
