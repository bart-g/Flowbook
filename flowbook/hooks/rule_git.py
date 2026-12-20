"""H1 for git: an allow-list (review B4, S5, S8, N4).

A git command passes only when its subcommand, every option and every environment variable set
for it are on the lists below, as known read-only or known safe for a worker. Everything else is
denied: an unknown subcommand, an unknown option, a `-c` key not on the list, a `GIT_*` variable
not on the list, an argument built at run time. Commit, push and ref-moving subcommands pass only
when authority allows (spec §6.4), and even then without the options that run a program.
"""

import os
import re
import shlex
import subprocess

from . import rule_paths, shell

# ---- options --------------------------------------------------------------------------
# Long options are names without `=value`; a short option string lists letters, and the letters
# after `:` take a value (the rest of the word or the next word).
_DIFF_LONG = {
    "--cached", "--staged", "--stat", "--shortstat", "--numstat", "--dirstat", "--summary",
    "--name-only", "--name-status", "--patch", "--no-patch", "--raw", "--patch-with-stat",
    "--patch-with-raw", "--compact-summary", "--color", "--no-color", "--color-moved",
    "--color-words", "--word-diff", "--word-diff-regex", "--unified", "--minimal",
    "--patience", "--histogram", "--diff-algorithm", "--ignore-space-change",
    "--ignore-all-space", "--ignore-blank-lines", "--ignore-space-at-eol", "--ignore-cr-at-eol",
    "--find-renames", "--find-copies", "--no-renames", "--diff-filter", "--relative",
    "--no-relative", "--text", "--abbrev", "--full-index", "--binary", "--check",
    "--exit-code", "--quiet", "--no-ext-diff", "--no-textconv", "--src-prefix", "--dst-prefix",
    "--no-prefix", "--default-prefix", "--merge-base", "--function-context", "--inter-hunk-context",
    "--ws-error-highlight", "--submodule", "--ignore-submodules", "--irreversible-delete",
    "--break-rewrites", "--stat-width", "--stat-count", "--stat-name-width", "--anchored",
    "--indent-heuristic", "--no-indent-heuristic", "--output-indicator-new",
    "--output-indicator-old", "--output-indicator-context", "--line-prefix", "--pickaxe-all",
    "--pickaxe-regex", "--find-object", "--rotate-to", "--skip-to", "--ita-invisible-in-index",
    "--no-index", "-R", "--cc", "--combined-all-paths", "--dd", "--remerge-diff", "--no-color-moved"}
_LOG_LONG = _DIFF_LONG | {
    "--oneline", "--format", "--pretty", "--graph", "--decorate", "--no-decorate",
    "--decorate-refs", "--decorate-refs-exclude", "--source", "--all", "--branches", "--tags",
    "--remotes", "--glob", "--exclude", "--reverse", "--first-parent", "--no-merges",
    "--merges", "--max-count", "--skip", "--since", "--after", "--until", "--before",
    "--author", "--committer", "--grep", "--all-match", "--invert-grep", "--regexp-ignore-case",
    "--basic-regexp", "--extended-regexp", "--fixed-strings", "--perl-regexp", "--follow",
    "--date", "--relative-date", "--abbrev-commit", "--no-abbrev-commit", "--parents",
    "--children", "--left-right", "--cherry-pick", "--cherry-mark", "--cherry", "--boundary",
    "--ancestry-path", "--simplify-by-decoration", "--full-history", "--dense", "--sparse",
    "--simplify-merges", "--topo-order", "--date-order", "--author-date-order", "--walk-reflogs",
    "--merge", "--log-size", "--show-signature", "--no-walk", "--do-walk", "--encoding",
    "--expand-tabs", "--no-expand-tabs", "--notes", "--no-notes", "--show-notes", "--mailmap",
    "--no-mailmap", "--use-mailmap", "--no-use-mailmap", "--full-diff",
    "--diff-merges", "--no-diff-merges", "--first-parent", "--show-pulls", "--count",
    "--min-parents", "--max-parents", "--no-min-parents", "--no-max-parents", "--not",
    "--clear-decorations", "--single-worktree", "--ignore-missing", "--bisect", "--stdin"}
_DIFF_SHORT = "pusqwbzaRMCBD:SGUl"
_LOG_SHORT = "pusqwbzaRMCBDiEFPmrtcL:SGUlnLg"

OPTS = {
    "diff": (_DIFF_LONG, _DIFF_SHORT), "diff-tree": (_LOG_LONG | {"--root", "--stdin"}, _LOG_SHORT),
    "diff-index": (_DIFF_LONG, _DIFF_SHORT), "diff-files": (_DIFF_LONG, _DIFF_SHORT),
    "log": (_LOG_LONG, _LOG_SHORT), "show": (_LOG_LONG, _LOG_SHORT),
    "whatchanged": (_LOG_LONG, _LOG_SHORT), "shortlog": (_LOG_LONG | {"--summary", "--numbered",
                                                                     "--email", "--group"}, "nse:"),
    "rev-list": (_LOG_LONG | {"--objects", "--count", "--left-only", "--right-only"}, _LOG_SHORT),
    "status": ({"--short", "--branch", "--porcelain", "--long", "--verbose", "--untracked-files",
                "--ignored", "--ignore-submodules", "--show-stash", "--ahead-behind",
                "--no-ahead-behind", "--renames", "--no-renames", "--column", "--no-column",
                "--find-renames", "-z"}, "sbvzu:"),
    "add": ({"--all", "--update", "--intent-to-add", "--dry-run", "--verbose", "--force",
             "--ignore-errors", "--ignore-removal", "--no-ignore-removal", "--no-all",
             "--renormalize", "--chmod", "--sparse"}, "AuNnvf"),
    "stage": None,                      # same as add, filled below
    "rm": ({"--cached", "--force", "--dry-run", "--quiet", "--ignore-unmatch", "--sparse"},
           "rfnq"),
    "mv": ({"--force", "--dry-run", "--verbose", "--sparse"}, "fnvk"),
    "restore": ({"--staged", "--worktree", "--source", "--patch", "--quiet", "--progress",
                 "--no-progress", "--ours", "--theirs", "--merge", "--conflict",
                 "--ignore-unmerged", "--overlay", "--no-overlay"}, "SWpqm:s"),
    "grep": ({"--cached", "--untracked", "--no-index", "--exclude-standard",
              "--no-exclude-standard", "--recurse-submodules", "--text", "--textconv",
              "--no-textconv", "--ignore-case", "--word-regexp", "--invert-match",
              "--full-name", "--extended-regexp", "--basic-regexp", "--perl-regexp",
              "--fixed-strings", "--line-number", "--column", "--files-with-matches",
              "--name-only", "--files-without-match", "--null", "--only-matching", "--count",
              "--color", "--no-color", "--break", "--heading", "--show-function",
              "--function-context", "--context", "--after-context", "--before-context",
              "--threads", "--max-depth", "--all-match", "--quiet", "--and", "--or", "--not",
              "--max-count", "-e"}, "aiIwvhHEGPFnlLzocpWqr:ABCemf"),
    "blame": ({"--porcelain", "--line-porcelain", "--incremental", "--show-name",
               "--show-number", "--show-email", "--root", "--show-stats", "--date",
               "--ignore-rev", "--color-lines", "--color-by-age", "--minimal"},
              "bclfnstwep:LMCS"),
    "annotate": None,
    "ls-files": ({"--cached", "--deleted", "--modified", "--others", "--ignored", "--stage",
                  "--unmerged", "--killed", "--directory", "--no-empty-directory", "--eol",
                  "--error-unmatch", "--exclude-standard", "--full-name", "--recurse-submodules",
                  "--abbrev", "--debug", "--format", "--deduplicate", "--sparse",
                  "--exclude", "-z"}, "cdmoiskutvfz:xX"),
    "ls-tree": ({"--name-only", "--name-status", "--object-only", "--full-name", "--full-tree",
                 "--long", "--abbrev", "--format", "-z"}, "dlrtz"),
    "rev-parse": ({"--show-toplevel", "--git-dir", "--git-common-dir", "--absolute-git-dir",
                   "--is-inside-work-tree", "--is-inside-git-dir", "--is-bare-repository",
                   "--abbrev-ref", "--short", "--verify", "--quiet", "--symbolic",
                   "--symbolic-full-name", "--show-prefix", "--show-cdup", "--path-format",
                   "--all", "--branches", "--tags", "--remotes", "--default", "--git-path",
                   "--show-superproject-working-tree", "--shared-index-path", "--sq",
                   "--local-env-vars", "--resolve-git-dir", "--since", "--until",
                   "--show-object-format", "--show-ref-format", "--not", "--revs-only",
                   "--no-revs", "--flags", "--no-flags", "--prefix"}, "q"),
    "cat-file": ({"--batch", "--batch-check", "--batch-all-objects", "--textconv", "--filters",
                  "--follow-symlinks", "--unordered", "--buffer", "--allow-unknown-type",
                  "--path", "--use-mailmap", "-Z"}, "tspe"),
    "describe": ({"--tags", "--all", "--contains", "--abbrev", "--long", "--always",
                  "--first-parent", "--match", "--exclude", "--dirty", "--broken",
                  "--candidates", "--exact-match", "--debug"}, ""),
    "merge-base": ({"--all", "--octopus", "--independent", "--is-ancestor", "--fork-point"}, "a"),
    "show-ref": ({"--head", "--heads", "--branches", "--tags", "--dereference", "--hash",
                  "--abbrev", "--verify", "--quiet", "--exists", "--exclude-existing"}, "dsq"),
    "for-each-ref": ({"--format", "--sort", "--count", "--points-at", "--merged", "--no-merged",
                      "--contains", "--no-contains", "--ignore-case", "--omit-empty",
                      "--shell", "--perl", "--python", "--tcl", "--exclude", "--stdin"}, "s"),
    "name-rev": ({"--tags", "--refs", "--exclude", "--all", "--annotate-stdin", "--name-only",
                  "--no-undefined", "--always"}, ""),
    "check-ignore": ({"--quiet", "--verbose", "--stdin", "--non-matching", "--no-index", "-z"},
                     "qvn"),
    "check-attr": ({"--all", "--cached", "--stdin", "--source", "-z"}, "a"),
    "check-ref-format": ({"--branch", "--normalize", "--allow-onelevel", "--no-allow-onelevel",
                          "--refspec-pattern"}, ""),
    "cherry": ({"--abbrev"}, "v"), "range-diff": (_DIFF_LONG | {"--creation-factor",
                                                               "--no-dual-color"}, _DIFF_SHORT),
    "show-branch": ({"--all", "--remotes", "--topo-order", "--date-order", "--current",
                     "--sparse", "--more", "--list", "--merge-base", "--independent",
                     "--no-name", "--sha1-name", "--topics", "--reflog", "--color",
                     "--no-color"}, "arg"),
    "count-objects": ({"--verbose", "--human-readable"}, "vH"),
    "var": ({}, "l"), "version": ({"--build-options"}, ""),
    "verify-commit": ({"--verbose", "--raw"}, "v"), "verify-tag": ({"--verbose", "--raw",
                                                                    "--format"}, "v"),
    # list or plain forms of the mixed subcommands; their write forms are judged in _kind
    "branch": ({"--list", "--all", "--remotes", "--verbose", "--show-current", "--contains",
                "--no-contains", "--merged", "--no-merged", "--points-at", "--format", "--sort",
                "--column", "--no-column", "--color", "--no-color", "--abbrev", "--no-abbrev",
                "--ignore-case", "--omit-empty"}, "larvq"),
    "tag": ({"--list", "--contains", "--no-contains", "--points-at", "--merged", "--no-merged",
             "--sort", "--format", "--column", "--no-column", "--color", "--ignore-case",
             "--omit-empty", "--verify"}, "lvn:"),
    "stash": ({"--patch", "--stat", "--name-only", "--name-status", "--include-untracked",
               "--only-untracked", "--oneline", "--format"}, "pu"),
    "reflog": (_LOG_LONG, _LOG_SHORT),
    "worktree": ({"--porcelain", "--verbose", "--expire", "-z"}, "v"),
    "remote": ({"--verbose"}, "vn"),
    "config": ({"--get", "--get-all", "--get-regexp", "--get-urlmatch", "--list", "--show-origin",
                "--show-scope", "--name-only", "--local", "--global", "--system", "--worktree",
                "--file", "--blob", "--type", "--bool", "--int", "--bool-or-int", "--path",
                "--expiry-date", "--null", "--includes", "--no-includes", "--default", "--all",
                "--regexp", "--value", "--fixed-value"}, "lzf:"),
    "checkout": ({"--quiet", "--progress", "--no-progress", "--ours", "--theirs", "--merge",
                  "--conflict", "--patch", "--ignore-skip-worktree-bits", "--overlay",
                  "--no-overlay", "--pathspec-from-file", "--pathspec-file-nul", "--detach",
                  "--no-recurse-submodules", "--ignore-other-worktrees", "--no-guess", "--guess"},
                 "qpm"),
    "switch": ({"--quiet", "--progress", "--no-progress", "--merge", "--conflict", "--detach",
                "--no-guess", "--guess", "--discard-changes", "--ignore-other-worktrees",
                "--no-recurse-submodules"}, "qmd"),
    "fetch": ({"--all", "--prune", "--prune-tags", "--no-tags", "--dry-run", "--quiet",
               "--verbose", "--progress", "--no-progress", "--depth", "--deepen",
               "--shallow-since", "--shallow-exclude", "--unshallow", "--jobs", "--no-write-fetch-head",
               "--write-fetch-head", "--no-auto-gc", "--no-auto-maintenance", "--porcelain",
               "--negotiate-only", "--no-recurse-submodules", "--ipv4", "--ipv6", "--set-upstream"},
              "pqvj:46"),
    "reset": ({"--quiet", "--no-quiet", "--intent-to-add", "--pathspec-from-file",
               "--pathspec-file-nul"}, "qNp"),
    "apply": ({"--stat", "--numstat", "--summary", "--check", "--index", "--cached",
               "--intent-to-add", "--3way", "--reverse", "--reject", "--recount",
               "--ignore-space-change", "--ignore-whitespace", "--whitespace", "--verbose",
               "--quiet", "--unidiff-zero", "--apply", "--no-add", "--allow-empty",
               "--include", "--exclude", "-z"}, "RN3vqp:C"),
    "clean": ({"--dry-run", "--force", "--interactive", "--quiet", "--exclude"}, "dfinqe:"),
    "help": ({"--all", "--guides", "--config", "--man", "--info"}, "agcm"),
}
OPTS["stage"] = OPTS["add"]
OPTS["annotate"] = OPTS["blame"]

# Subcommands that change only the worktree or the index; the rest of OPTS only read.
WORK = {"add", "stage", "rm", "mv", "restore", "apply", "clean", "checkout", "switch", "fetch",
        "reset"}
COMMIT = {"commit", "merge", "rebase", "cherry-pick", "revert", "am", "pull", "update-ref",
          "replace", "filter-branch", "commit-tree", "mktag", "fast-import", "bisect",
          "symbolic-ref", "notes"}
PUSH = {"push", "send-pack", "http-push"}
POST = {"send-email", "imap-send"}
MIXED = {"branch", "tag", "stash", "worktree", "reflog", "config", "remote"}
KNOWN = set(OPTS) | COMMIT | PUSH | POST
# Options that run a program or write a file: denied even where authority allows the subcommand.
DANGER = re.compile(r"^(--exec|-x|--upload-pack|--receive-pack|--template|--separate-git-dir|"
                    r"--output|-o|-O|--open-files-in-pager|--ext-diff|--config|--exec-path|"
                    r"--tool|--extcmd|--gpg-program|-u)(=|$)")

SAFE_C = ("color.", "core.quotepath", "log.", "advice.", "user.name", "user.email",
          "init.defaultbranch", "diff.renames", "status.", "core.abbrev", "safe.directory",
          "diff.noprefix")
SAFE_ENV = {"GIT_TERMINAL_PROMPT", "GIT_OPTIONAL_LOCKS", "GIT_AUTHOR_NAME", "GIT_AUTHOR_EMAIL",
            "GIT_COMMITTER_NAME", "GIT_COMMITTER_EMAIL", "GIT_LITERAL_PATHSPECS",
            "GIT_FLUSH", "GIT_NO_REPLACE_OBJECTS", "GIT_AUTHOR_DATE", "GIT_COMMITTER_DATE"}
GLOBAL_FLAGS = {"--no-pager", "-p", "--paginate", "-P", "--no-replace-objects",
                "--literal-pathspecs", "--no-optional-locks", "--version", "--help", "-h",
                "--glob-pathspecs", "--noglob-pathspecs", "--icase-pathspecs"}
GLOBAL_WITH_VALUE = {"-C", "-c", "--git-dir", "--work-tree", "--namespace"}

ADVICE = {"commit": "The manager commits; leave your work uncommitted in the worktree.",
          "push": "Pushing is not a worker step; the manager or the human pushes.",
          "post": "Draft it with `flowbook record draft` instead; the human approves posts."}
PLAIN = "Write the git command plainly, with only the options a worker needs."


def _deny(ctx, key, what):
    return (f"Flowbook hook H1: {what} is denied in agent sessions (authority {key} = "
            f"{ctx.authority.get(key)!r}). {ADVICE[key]}")


def _allowed(ctx, key):
    return ctx.authority.get(key) == "agent"


def env_problem(env):
    """A variable set for a command that can make git (or any program) run something else."""
    for k in env:
        if k.startswith("GIT_") and k not in SAFE_ENV:
            return k
        if k in RUNS_PROGRAM:
            return k
    return None


RUNS_PROGRAM = {"PAGER", "EDITOR", "VISUAL", "LESSOPEN", "LESSCLOSE", "MANPAGER", "BROWSER",
                "SSH_ASKPASS", "BASH_ENV", "ENV", "PROMPT_COMMAND", "LD_PRELOAD",
                "LD_LIBRARY_PATH", "DYLD_INSERT_LIBRARIES", "DYLD_LIBRARY_PATH", "PYTHONPATH",
                "PYTHONSTARTUP", "PYTHONHOME", "PYTHONUSERBASE", "NODE_OPTIONS", "PERL5OPT",
                "RUBYOPT", "ZDOTDIR", "HOME", "XDG_CONFIG_HOME", "SHELLOPTS", "BASHOPTS", "IFS"}


def _options_ok(sub, args):
    """None if every option of `args` is on `sub`'s list; else the first that is not."""
    long_, short = OPTS[sub]
    takes = set(short.split(":", 1)[1]) if ":" in short else set()
    letters = set(short.replace(":", ""))
    for a in args:
        if a == "--":
            return None
        if not a.startswith("-") or a == "-":
            continue
        if a in ("--help", "-h"):
            continue
        if a.startswith("--"):
            name = a.split("=", 1)[0]
            if name not in long_ and not (name.startswith("--no-") and "--" + name[5:] in long_):
                return a
            continue
        if a in long_:                      # single-dash words listed as names (-z, -R, -e)
            continue
        if re.fullmatch(r"-\d+", a):        # git log -5
            continue
        for k, ch in enumerate(a[1:]):
            if ch not in letters:
                return a
            # -M90%, -C5: the rest is this letter's number; any other letter is judged too
            if ch in takes or (ch in "MCB" and a[k + 2:k + 3].isdigit()):
                break
    return None


def _positionals(args):
    out, i = [], 0
    while i < len(args):
        a = args[i]
        if a == "--":
            return out + args[i + 1:]
        if not a.startswith("-"):
            out.append(a)
        i += 1
    return out


def _kind(sub, args):
    """'read' | 'work' | 'commit' | 'push' | 'post' | 'config' | 'unknown'."""
    s = set(args)
    if sub in COMMIT:
        return "commit"
    if sub in PUSH:
        return "push"
    if sub in POST:
        return "post"
    pos = _positionals(args)
    if sub == "branch":
        listing = s & {"-l", "--list", "-a", "--all", "-r", "--remotes", "--contains",
                       "--no-contains", "--merged", "--no-merged", "--points-at"}
        return "commit" if pos and not listing else "read"
    if sub == "tag":
        listing = s & {"-l", "--list", "--contains", "--points-at", "--merged", "--no-merged",
                       "--verify"} or any(a.startswith("-n") for a in args)
        return "commit" if pos and not listing else "read"
    if sub == "stash":
        return "read" if args and args[0] in ("list", "show") else "commit"
    if sub == "reflog":
        return "read" if not pos or pos[0] in ("show", "exists") else "commit"
    if sub == "worktree":
        return "read" if args and args[0] == "list" else "commit"
    if sub == "config":
        if s & {"--file", "-f", "--blob", "--global", "--system"} and not (
                s & {"--get", "--get-all", "--get-regexp", "--list", "-l"}):
            return "config"
        pos = [p for p in pos if p not in ("get", "list")]
        if args and args[0] in ("set", "unset", "edit", "rename-section", "remove-section"):
            return "config"
        return "config" if len(pos) >= 2 else "read"
    if sub == "remote":
        return "read" if not args or args[0] in ("-v", "--verbose", "show", "get-url") \
            else "config"
    if sub == "fetch":
        if s & {"--tags", "-t", "--force", "-f", "--update-head-ok", "--refmap"} or \
                any(":" in r or r == "tag" for r in pos[1:]):
            return "commit"
        return "work"
    if sub == "reset":
        rest = [a for a in args if a not in ("-q", "--quiet", "-N", "--intent-to-add")]
        if not rest or rest[0] in ("-p", "--patch"):
            return "work"
        if "--" in rest and set(rest[:rest.index("--")]) <= {"HEAD"}:
            return "work"
        return "commit"
    if sub in WORK:
        return "work"
    if sub in OPTS:
        return "read"
    return "unknown"


def folder(cwd, dirs):
    """Where git runs: each `-C` is relative to the one before."""
    for d in dirs:
        cwd = os.path.join(cwd, os.path.expanduser(d))
    return os.path.normpath(cwd)


def _outside(argv, upto, cwd, dirs, known, ctx):
    """NS3: `-C`, `--git-dir` and `--work-tree` must stay in the worker's own repo, where the
    hook protects the git config. Returns the deny reason, or None."""
    own = [os.path.realpath(p) for p in [*ctx.worktrees, ctx.root] if p]

    def inside(p):
        real = os.path.realpath(p)
        return any(rule_paths._within(real, o) for o in own)

    absolute = any(os.path.isabs(os.path.expanduser(d)) for d in dirs)
    where = folder(cwd, dirs)
    named, i = [], 1
    while i < upto:
        name, eq, value = argv[i].partition("=")
        if name in ("--git-dir", "--work-tree"):
            named.append((name, value if eq else argv[i + 1] if i + 1 < len(argv) else ""))
        i += 2 if name in GLOBAL_WITH_VALUE and not eq else 1
    if not dirs and not named:
        return None
    if not known and not absolute:
        return "a git folder relative to a `cd` at run time"
    if dirs and not inside(where):
        return f"`git -C {dirs[-1]}`, outside this worker's repo,"
    for name, value in named:
        p = os.path.join(where, os.path.expanduser(value))
        if not inside(p) or (name == "--git-dir" and ".git" not in os.path.normpath(p).split("/")):
            return f"`git {name}` {value}, which is not this worker's repo,"
    return None


def _alias(name, where):
    try:
        p = subprocess.run(["git", "-C", where, "config", "--get", f"alias.{name}"],
                           capture_output=True, text=True, timeout=5,
                           env={k: v for k, v in os.environ.items() if not k.startswith("GIT_")})
    except (OSError, subprocess.SubprocessError):
        return None
    return p.stdout.strip() if p.returncode == 0 and p.stdout.strip() else None


def _split_global(argv, dynamic):
    """(index of the subcommand, -C folders, a deny reason or None)."""
    i, dirs = 1, []
    while i < len(argv) and argv[i].startswith("-"):
        a = argv[i]
        if dynamic[i]:
            return i, dirs, "a git option built at run time"
        name = a.split("=", 1)[0]
        if a == "-c" or (a.startswith("-c") and len(a) > 2):
            kv = argv[i + 1] if a == "-c" and i + 1 < len(argv) else a[2:]
            if not kv.lower().startswith(SAFE_C):
                what = "an inline alias" if kv.lower().startswith("alias.") else \
                    f"`git -c {kv.split('=')[0]}`"
                return i, dirs, (f"{what}, which can redefine a git command or run a program")
            i += 2 if a == "-c" else 1
            continue
        if name in GLOBAL_WITH_VALUE:
            if a == "-C" and i + 1 < len(argv):
                if dynamic[i + 1]:
                    return i, dirs, "a `git -C` folder built at run time"
                dirs.append(argv[i + 1])
            i += 1 if "=" in a else 2
            continue
        if a in GLOBAL_FLAGS:
            i += 1
            continue
        return i, dirs, f"the git option `{name}`"
    return i, dirs, None


def judge_git(argv, dynamic, ctx, cwd, xargs=False, env=None, depth=0, via="", known=True):
    """Deny reason for one git command line (argv[0] is the git program), or None."""
    if depth > 5:
        return "Flowbook hook H1: git aliases nest too deeply to judge; denied."
    bad_env = env_problem(env or {})
    if bad_env:
        return (f"Flowbook hook H1: setting `{bad_env}` for git is denied: it can make git run "
                f"another program or read other config. {PLAIN}")
    i, dirs, bad = _split_global(argv, dynamic)
    bad = bad or _outside(argv, i, cwd, dirs, known, ctx)
    if bad:
        return f"Flowbook hook H1: {bad} is denied in agent sessions. {PLAIN}"
    if i >= len(argv):
        if xargs:
            return ("Flowbook hook H1: `git` gets its subcommand at run time (xargs or find "
                    "-exec), so it cannot be judged; denied. Run each git command directly.")
        return None
    if any(dynamic[i:]):
        return ("Flowbook hook H1: a git argument is built at run time (a variable or a "
                f"substitution), so it cannot be judged; denied. {PLAIN}")
    sub, args = argv[i], argv[i + 1:]
    where = f"{via}`git {sub}`"
    if sub not in KNOWN:
        alias = _alias(sub, folder(cwd, dirs))
        if alias is None:
            return (f"Flowbook hook H1: `git {sub}` is not on the list of git commands an agent "
                    "may run; denied.")
        if alias.startswith("!"):
            r = _judge_shell_alias(alias[1:], ctx, cwd)
            return r and f"{r} (through the git alias `{sub}`)"
        try:
            words = shlex.split(alias)
        except ValueError:
            return f"Flowbook hook H1: the git alias `{sub}` cannot be read; denied."
        return judge_git(["git"] + words + args, [False] * (1 + len(words) + len(args)), ctx, cwd,
                         xargs, env, depth + 1, via=f"the alias `{sub}` = ")
    if xargs and sub not in ("add", "stage", "rm", "ls-files", "grep", "log", "show", "diff",
                             "blame", "status"):
        return (f"Flowbook hook H1: {where} gets arguments at run time (xargs or find -exec); "
                "denied. Run it directly.")
    if "--help" in args or "-h" in args[:1]:
        return None
    kind = _kind(sub, args)
    if kind == "commit":
        if not _allowed(ctx, "commit"):
            if sub == "reset" and not any(a.startswith("--") for a in args):
                return (f"Flowbook hook H1: {where} with a name is denied: the name may be a "
                        "commit, and then it moves the branch. To unstage files use "
                        "`git restore --staged <path>`.")
            return _deny(ctx, "commit", f"{where} (it creates a commit or moves a branch or "
                                        "tag ref)")
    elif kind == "push":
        if not _allowed(ctx, "push"):
            return _deny(ctx, "push", where)
    elif kind == "post":
        if not _allowed(ctx, "post"):
            return _deny(ctx, "post", f"{where} (it sends mail)")
    elif kind == "config":
        return (f"Flowbook hook H1: {where} that changes git config or remotes is denied in "
                "agent sessions; it can redefine commands or where a push goes.")
    elif kind == "unknown":
        return f"Flowbook hook H1: {where} with these arguments is not allowed for agents."
    if kind in ("read", "work"):
        bad = _options_ok(sub, args)
        if bad:
            return (f"Flowbook hook H1: the option `{bad}` of {where} is not on the list of "
                    f"options an agent may use; denied. {PLAIN}")
    else:
        for a in args:
            if a == "--":
                break
            if DANGER.match(a):
                return f"Flowbook hook H1: {where} with `{a}` is denied (it can run a program)."
    return None


def read_only(argv, dynamic, env):
    """True when this git command line only reads (for H3 and the path rule)."""
    if env_problem(env or {}):
        return False
    i, _, bad = _split_global(argv, dynamic)
    if bad or any(dynamic[i:]):
        return False
    if i >= len(argv):
        return True
    sub, args = argv[i], argv[i + 1:]
    return sub in OPTS and _kind(sub, args) == "read" and _options_ok(sub, args) is None


_alias_depth = 0


def _judge_shell_alias(text, ctx, cwd):
    """A `!` alias is a shell command: every PreToolUse rule judges it, as if typed."""
    global _alias_depth
    if _alias_depth >= 5:
        return "Flowbook hook H1: git aliases call each other too deeply to judge; denied."
    from . import entry
    _alias_depth += 1
    try:
        return entry.judge_parsed(text, ctx, cwd)
    finally:
        _alias_depth -= 1


def blocked_verbs(ctx):
    verbs = []
    if not _allowed(ctx, "commit"):
        verbs += ["commit", "merge", "rebase", "reset", "cherry-pick", "revert", "am", "pull",
                  "update-ref", "filter-branch", "commit-tree", "stash", "symbolic-ref", "tag",
                  "branch", "notes", "replace", "fast-import"]
    if not _allowed(ctx, "push"):
        verbs += ["push", "send-pack"]
    if not _allowed(ctx, "post"):
        verbs += ["send-email"]
    return verbs


def check_parsed(p, ctx, cwd):
    verbs = set(blocked_verbs(ctx))
    known = True
    for c in p.cmds:
        bad = env_problem(c.env) or _exported(c)
        if bad:
            return (f"Flowbook hook H1: setting `{bad}` is denied in agent sessions: it can make "
                    "a program run something else or read other config. Leave it unset.")
        if not c.argv:
            continue
        if c.prog_dynamic:
            return ("Flowbook hook H1: the program name is built at run time or oddly spelled (a "
                    "variable, a substitution, a glob, braces, `$'..'`, `=cmd`, `time` with "
                    "options), so the hook cannot tell what runs; denied. Write the program name "
                    "plainly.")
        if c.prog in ("cd", "pushd", "popd"):
            cwd, known = rule_paths._cd(c, cwd, known)
            continue
        if c.prog == "git" or c.prog.startswith("git-"):
            argv, dyn = c.argv, c.dynamic
            if c.prog.startswith("git-"):
                argv, dyn = ["git", c.prog[4:]] + argv[1:], [False, False] + list(dyn[1:])
            via = f"{c.origin}: " if c.origin else ""
            r = judge_git(argv, dyn, ctx, cwd, xargs=c.xargs, env=c.env, via=via,
                          known=known)
            if r:
                return r
    if verbs:
        scan = re.compile(r"\bgit\b[^\n;|&]{0,120}?(?<![\w-])(" +
                          "|".join(re.escape(v) for v in sorted(verbs)) + r")(?![\w-])")
        for b in p.blobs:
            m = scan.search(b.text)
            if m:
                return (f"Flowbook hook H1: code given to an interpreter ({b.origin}) runs "
                        f"`git {m.group(1)}`; denied. Run git commands directly, where the hook "
                        "can read them.")
    return None


def _exported(c):
    if not c.argv or c.prog not in ("export", "declare", "typeset", "readonly", "setenv"):
        return None
    for a in c.argv[1:]:
        name = a.split("=", 1)[0]
        if (name.startswith("GIT_") and name not in SAFE_ENV) or name in RUNS_PROGRAM:
            return name
    return None


def check(call, ctx):
    if call.parsed is None:
        return None
    return check_parsed(call.parsed, ctx, call.cwd)
