"""Which shell commands only read. Used by the path rule (reads of protected places stay
allowed) and by H3 (while a task is locked, only reads run). A program not listed here counts as
one that may write. Options that make a reading program write a file or run another program are
writes (review S5)."""

PROGS = {"cat", "less", "more", "head", "tail", "ls", "grep", "egrep", "fgrep", "rg", "ag", "wc",
         "stat", "file", "diff", "cmp", "sha256sum", "sha1sum", "shasum", "md5", "md5sum",
         "cksum", "tree", "du", "df", "jq", "realpath", "readlink", "basename", "dirname", "test",
         "[", "echo", "printf", "pwd", "true", "false", ":", "cut", "tr", "column", "nl", "od",
         "hexdump", "strings", "which", "type", "whoami", "date", "printenv", "id", "uname",
         "hostname", "ps", "sleep", "seq", "expr", "comm", "join", "paste", "fold", "fmt", "rev",
         "tac", "cd", "pushd", "popd", "unset", "wait", "jobs", "uptime", "sort", "uniq"}
WRITE_REDIRECTS = {">", ">>", ">|", "&>", "&>>", "<>"}
SAFE_SINKS = {"/dev/null", "/dev/stdout", "/dev/stderr"}
FIND_WRITES = {"-delete", "-fprint", "-fprint0", "-fls", "-fprintf"}
FIND_EXEC = {"-exec", "-execdir", "-ok", "-okdir"}
# Options of reading programs that write a file or run a program.
WRITE_OPTS = {"rg": ("--pre", "--pre-glob"), "tree": ("-o",), "sort": ("-o", "--output"),
              "grep": (), "jq": ("--rawfile",), "diff": (), "less": ()}


def writes_by_redirect(c):
    """Targets of write redirects, /dev/null and the standard streams left out."""
    return [t for op, t, _ in c.redirects if op in WRITE_REDIRECTS and t not in SAFE_SINKS]


def _has_opt(args, names):
    return any(a == n or a.startswith(n + "=") or (n.startswith("-") and not n.startswith("--")
               and a.startswith(n) and len(a) > len(n)) for a in args for n in names)


def is_read_only(c):
    """True when the command only reads (its write redirects are judged separately)."""
    if not c.argv or c.prog_dynamic or any(c.dynamic[1:]) and c.prog not in ("echo", "printf"):
        return False
    prog, args = c.prog, c.argv[1:]
    if prog in ("find", "fd"):
        if set(args) & (FIND_WRITES | {"-x", "-X", "--exec", "--exec-batch"}):
            return False
        for i, a in enumerate(args):
            if a in FIND_EXEC:
                sub = args[i + 1] if i + 1 < len(args) else ""
                if sub.rsplit("/", 1)[-1] not in PROGS:
                    return False
        return True
    if prog == "uniq" and len([a for a in args if not a.startswith("-")]) > 1:
        return False
    if prog == "git":
        from . import rule_git
        return rule_git.read_only(c.argv, c.dynamic, c.env)
    if prog in WRITE_OPTS and _has_opt(args, WRITE_OPTS[prog]):
        return False
    return prog in PROGS
