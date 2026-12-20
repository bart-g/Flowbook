"""A small shell reader for the Claude Code hooks (T16). Standard library only.

It does not run anything. It splits a command line the way a POSIX shell would, closely enough to
judge it: simple commands, operators (`;`, `&&`, `||`, `|`, `&`, newlines, `(`, `)`, `{`, `}`),
quotes, `$(...)`, backticks, `<(...)`, heredocs and redirects. Then `expand` unwraps the prefixes
that run another command (`env`, `VAR=x`, `command`, `nohup`, `timeout`, `xargs`, `find -exec`,
`sh -c`, `eval`, ...) so a rule sees the real program.

Code given to an interpreter (`python -c`, a script file, a heredoc body, text piped into a shell)
cannot be parsed as shell. It comes back as a `Blob` for a plain text scan.

Anything this reader cannot judge is marked (`dynamic`, `odd`, `xargs`, `unsure`) so rules can
deny it. The limits are listed in docs/hooks.md.
"""

import os
import re
import shlex
import time
from dataclasses import dataclass, field

MAX_DEPTH = 8
MAX_READ = 1 << 20          # bytes read from a script file for a scan

SEPARATORS = {";", "&", "&&", "||", "\n", "(", ")", "|", "|&", ";;", ";&", ";;&"}
REDIRECTS = (">>", ">|", ">&", "&>>", "&>", "<<<", "<<-", "<<", "<>", "<&", ">", "<")
KEYWORDS = {"if", "then", "else", "elif", "fi", "do", "done", "while", "until", "!", "{", "}",
            "esac", "function", "time", "coproc"}
HEADERS = {"for", "select", "case"}          # a segment that starts with these runs nothing
ASSIGN = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*\+?=")

SHELLS = {"sh", "bash", "zsh", "dash", "ksh", "mksh", "fish", "csh", "tcsh", "busybox"}
INTERPRETERS = re.compile(r"^(python[0-9.]*|pypy[0-9.]*|node|nodejs|deno|bun|perl[0-9.]*|"
                          r"ruby[0-9.]*|php[0-9.]*|lua[0-9.]*|luajit|osascript|Rscript|"
                          r"awk|gawk|mawk|nawk|tclsh|expect|jshell|groovy|swift|julia|"
                          r"pwsh|powershell|uv|uvx|pipx)$")


class TooDeep(Exception):
    pass


class Arg(str):
    """An argv word. `odd`: spelled so that the shell may run another program than the text
    says, if it stands where a program name goes (`$'..'`, `$".."`, a glob, `=cmd`, braces)."""
    odd = False


def _arg(value, odd):
    a = Arg(value)
    a.odd = odd
    return a


@dataclass
class Word:
    value: str
    dynamic: bool = False       # holds an expansion the reader cannot resolve
    odd: bool = False           # see Arg
    brace: bool = False         # holds an unquoted `{`
    quoted: bool = False        # any part is quoted (a heredoc delimiter: the body is literal)


@dataclass
class Cmd:
    """One simple command, after prefixes are unwrapped."""
    argv: list
    dynamic: list = field(default_factory=list)   # per argv item: True if not static
    redirects: list = field(default_factory=list)  # (op, target, dynamic); heredocs excluded
    heredoc: str = None
    piped_in: bool = False      # stdin comes from an earlier pipeline part
    xargs: bool = False         # more arguments are added at run time (xargs, find -exec)
    env: dict = field(default_factory=dict)
    origin: str = ""            # how it was reached, for messages: "bash -c", "xargs", ...

    @property
    def prog(self):
        return os.path.basename(self.argv[0]) if self.argv else ""

    @property
    def prog_dynamic(self):
        """The program is not known for sure: built at run time, oddly spelled (Arg), or an
        option where a program should be (`time -p git ...`, zsh's `- git ...`)."""
        return bool(self.argv and (self.dynamic[0] or getattr(self.argv[0], "odd", False)
                                   or self.argv[0].startswith("-")))


@dataclass
class Blob:
    """Code for an interpreter: scanned as text, never parsed. `inline` is code written in the
    command itself (`-c`, `-e`, a heredoc); otherwise it is a script file's text."""
    text: str
    origin: str
    inline: bool = False


@dataclass
class Parsed:
    cmds: list
    blobs: list
    text: str
    unsure: list = field(default_factory=list)   # (what, plain form to use instead)
    sourced: list = field(default_factory=list)  # [file, *args] of each `source` (for H2)


class OverBudget(Exception):
    """Too much to read, or too slow: the caller denies (fail closed)."""


READ_BUDGET = 4 << 20       # bytes read from files per hook run
DEADLINE = None             # time.monotonic() value set by the entry point
_budget = [READ_BUDGET]


def reset_budget(deadline=None):
    global DEADLINE
    _budget[0] = READ_BUDGET
    DEADLINE = deadline


def _check_time():
    if DEADLINE is not None and time.monotonic() > DEADLINE:
        raise OverBudget("the hook ran out of time while reading the command")


# ---------------------------------------------------------------- lexer

class _Lexer:
    def __init__(self, text):
        self.t, self.i, self.n = text, 0, len(text)
        self.tokens = []       # ("w", Word) | ("op", str) | ("redir", op, Word|None, body)
        self.subs = []         # inner texts of $(...), `...`, <(...), >(...)
        self.pending = []      # heredoc redir tokens waiting for their body
        self.unsure = []       # (what, instead), as in Parsed
        self.reset_word()

    def reset_word(self):
        self.word, self.dyn, self.in_word = [], False, False
        self.odd = self.brace = self.quoted = False

    def end_word(self):
        if self.in_word:
            v = "".join(self.word)
            self.tokens.append(["w", Word(v, self.dyn, self.odd and v not in ("[", "[["),
                                          self.brace, self.quoted)])
        self.reset_word()

    def plain(self, c):
        """One unquoted character."""
        if c in "*?[" or (c == "=" and not self.in_word):
            self.odd = True
        elif c == "{":
            self.brace = True
        self.add(c)

    def substitution(self, start, end):
        """The text of `$(...)`, `<(...)`: judged as commands of its own."""
        body = self.t[start:end - 1]
        if _CASE.search(body):
            self.unsure.append(("a `case` inside a substitution", "write it as its own command"))
        self.subs.append(body)

    def no_code(self, text, where):
        """Fail closed: a substitution in a place this reader does not parse."""
        if _runs_code(text):
            self.unsure.append((f"a command substitution inside {where}",
                                "run that command on its own line first, or quote the text"))

    def add(self, s, dynamic=False):
        self.word.append(s)
        self.in_word = True
        self.dyn = self.dyn or dynamic

    def balanced(self, start, open_, close):
        """Index just past the `close` that balances the `open_` before `start`."""
        depth, i, t, bodies = 1, start, self.t, []
        while i < self.n:
            c = t[i]
            if c == "\\":
                i += 2
                continue
            if open_ == "(" and c == "#" and t[i - 1] in " \t\n;(":     # a comment
                j = t.find("\n", i)
                i = self.n if j < 0 else j
                continue
            if open_ == "(" and t.startswith("<<", i) and t[i + 2:i + 3] != "<":
                m = _HEREDOC.match(t, i)
                if m:
                    bodies.append(m.group(2))
                    i = m.end()
                    continue
            if c == "\n" and bodies:                    # skip the heredoc bodies
                for delim in bodies:
                    m = re.compile(r"\n[ \t]*" + re.escape(delim) + r"(?=[\n)]|$)").search(t, i)
                    i = m.end() if m else self.n
                bodies = []
                continue
            if c == "'":
                j = t.find("'", i + 1)
                i = self.n if j < 0 else j + 1
                continue
            if c == '"':
                i = self.dquote_end(i + 1)
                continue
            if c == open_:
                depth += 1
            elif c == close:
                depth -= 1
                if depth == 0:
                    return i + 1
            i += 1
        self.unsure.append(("brackets or quotes that do not balance",
                            "put the text in a file and name the file"))
        return self.n

    def dquote_end(self, i):
        t = self.t
        while i < self.n:
            c = t[i]
            if c == "\\":
                i += 2
                continue
            if c == '"':
                return i + 1
            if c == "$" and i + 1 < self.n and t[i + 1] == "(":
                i = self.balanced(i + 2, "(", ")")
                continue
            if c == "`":
                j = self.backtick_end(i + 1)
                i = j
                continue
            i += 1
        return self.n

    def backtick_end(self, i):
        t = self.t
        while i < self.n:
            if t[i] == "\\":
                i += 2
                continue
            if t[i] == "`":
                return i + 1
            i += 1
        return self.n

    def dollar(self, i, in_dquote=False):
        """At a `$`: read one expansion; returns the new index."""
        t = self.t
        nxt = t[i + 1] if i + 1 < self.n else ""
        if nxt == "(":
            j = self.balanced(i + 2, "(", ")")
            if t[i + 2:i + 3] == "(" and self.balanced(i + 3, "(", ")") == j - 1:
                self.no_code(t[i + 3:j - 2], "arithmetic")         # $(( ... ))
            else:
                self.substitution(i + 2, j)
            self.add(t[i:j], dynamic=True)
            return j
        if nxt == "{":
            j = self.balanced(i + 2, "{", "}")
            self.no_code(t[i + 2:j - 1], "`${...}`")
            if _EVAL_FLAG.match(t[i + 2:j - 1]):
                self.unsure.append(("`${...}` that evaluates its value as code",
                                    "write the command itself"))
            self.add(t[i:j], dynamic=True)
            return j
        if nxt == '"' and not in_dquote:        # $"..": bash and zsh read it differently
            self.odd = self.quoted = True
            j = self.dquote(i + 2)
            self.dyn = True
            return j
        if nxt == "'" and not in_dquote:        # $'...' ANSI-C quoting
            self.odd = self.quoted = True
            j = i + 2
            out, coded = [], False
            while j < self.n and t[j] != "'":
                if t[j] == "\\" and j + 1 < self.n:
                    coded = coded or t[j + 1] not in _ANSI      # \x67, \147, \u0067, ...
                    out.append(_ANSI.get(t[j + 1], t[j + 1]))
                    j += 2
                    continue
                out.append(t[j])
                j += 1
            self.add("".join(out), dynamic=coded)
            return j + 1
        m = re.match(r"[A-Za-z_][A-Za-z0-9_]*|[0-9@*#?$!-]", t[i + 1:])
        if m:
            self.add(t[i:i + 1 + m.end()], dynamic=True)
            return i + 1 + m.end()
        self.add("$")
        return i + 1

    def read_heredocs(self):
        for tok in self.pending:
            delim, strip = tok[2].value, tok[1] == "<<-"
            body = []
            while self.i < self.n:
                j = self.t.find("\n", self.i)
                line = self.t[self.i:] if j < 0 else self.t[self.i:j]
                self.i = self.n if j < 0 else j + 1
                cmp = line.lstrip("\t") if strip else line
                if cmp == delim:
                    break
                body.append(cmp)
            tok[3] = "\n".join(body)
            if not tok[2].quoted:
                self.no_code(tok[3], "a heredoc with an unquoted end word")
        self.pending = []

    def run(self):
        t = self.t
        while self.i < self.n:
            c = t[self.i]
            if c in " \t":
                self.end_word()
                self.i += 1
            elif c == "\n":
                self.end_word()
                self.tokens.append(["op", "\n"])
                self.i += 1
                if self.pending:
                    self.read_heredocs()
            elif c == "#" and not self.in_word:
                j = t.find("\n", self.i)
                self.i = self.n if j < 0 else j
            elif c == "\\":
                if t[self.i + 1:self.i + 2] == "\n":
                    self.i += 2
                else:
                    self.escaped()
            elif self.quoted_part(c):
                pass
            elif c in "<>" and t[self.i + 1:self.i + 2] == "(":
                j = self.balanced(self.i + 2, "(", ")")
                self.substitution(self.i + 2, j)
                self.add(t[self.i:j], dynamic=True)
                self.i = j
            elif c in "<>&" and self.redirect():
                pass
            elif c in ";&|()":
                self.end_word()
                for op in (";;&", ";;", ";&", "&&", "||", "|&", ";", "&", "|", "(", ")"):
                    if t.startswith(op, self.i):
                        self.tokens.append(["op", op])
                        self.i += len(op)
                        break
            else:
                self.plain(c)
                self.i += 1
        self.end_word()
        if self.pending:
            for tok in self.pending:
                tok[3] = ""
        return self.tokens

    def escaped(self):
        self.add(self.t[self.i + 1:self.i + 2])
        self.quoted = True
        self.i += 2

    def quoted_part(self, c):
        """Read one quoted part or expansion at self.i, if there is one."""
        t = self.t
        if c == "'":
            j = t.find("'", self.i + 1)
            j = self.n if j < 0 else j
            self.add(t[self.i + 1:j])
            self.quoted = True
            self.i = j + 1
        elif c == '"':
            self.i = self.dquote(self.i + 1)
        elif c == "$":
            self.i = self.dollar(self.i)
        elif c == "`":
            j = self.backtick_end(self.i + 1)
            self.subs.append(t[self.i + 1:j - 1].replace("\\`", "`"))
            self.add(t[self.i:j], dynamic=True)
            self.i = j
        else:
            return False
        return True

    def dquote(self, i):
        t, out = self.t, []
        self.in_word = self.quoted = True
        while i < self.n:
            c = t[i]
            if c == "\\" and i + 1 < self.n:
                out.append(t[i + 1] if t[i + 1] in '$`"\\\n' else c + t[i + 1])
                i += 2
            elif c == '"':
                self.add("".join(out))
                return i + 1
            elif c == "$":
                self.add("".join(out))
                out = []
                i = self.dollar(i, in_dquote=True)
            elif c == "`":
                self.add("".join(out))
                out = []
                j = self.backtick_end(i + 1)
                self.subs.append(t[i + 1:j - 1])
                self.add(t[i:j], dynamic=True)
                i = j
            else:
                out.append(c)
                i += 1
        self.add("".join(out))
        return self.n

    def redirect(self):
        t = self.t
        for op in REDIRECTS:
            if t.startswith(op, self.i):
                # a pure number written right before the operator is a file descriptor
                if self.in_word and "".join(self.word).isdigit() and not self.dyn:
                    self.reset_word()
                self.end_word()
                self.i += len(op)
                if op in (">&", "<&"):
                    m = re.match(r"\s*([0-9]+-?|-)", t[self.i:])
                    if m:                       # 2>&1, <&0: a descriptor copy, not a file
                        self.i += m.end()
                        return True
                while self.i < self.n and t[self.i] in " \t":
                    self.i += 1
                tok = ["redir", op, None, None]
                self.tokens.append(tok)
                start = len(self.tokens)
                self.read_one_word()
                if len(self.tokens) > start:
                    tok[2] = self.tokens.pop()[1]
                else:
                    tok[2] = Word("")
                if op in ("<<", "<<-"):
                    self.pending.append(tok)
                return True
        return False

    def read_one_word(self):
        """Read the next word only (a redirect target)."""
        t = self.t
        while self.i < self.n:
            c = t[self.i]
            if c in " \t\n;&|()<>":
                break
            if c == "\\":
                self.escaped()
            elif not self.quoted_part(c):
                self.plain(c)
                self.i += 1
        self.end_word()


_ANSI = {"n": "\n", "t": "\t", "r": "\r", "\\": "\\", "'": "'", '"': '"', "e": "\x1b"}
_HEREDOC = re.compile(r"<<-?[ \t]*(['\"\\]?)([\w.-]+)\1?")
_CASE = re.compile(r"(^|[\s;|&(])case\s[^)]*?\sin\b")
_EVAL_FLAG = re.compile(r"\([^)]*e[^)]*\)|.*@P$", re.S)     # zsh ${(e)x}, bash ${x@P}


def _runs_code(text):
    """True when `text`, where the shell expands it, holds a command substitution. Plain
    `$((1 + 2))` is arithmetic; anything else that opens with `$(` or a backtick runs code."""
    i = 0
    while i < len(text):
        c = text[i]
        if c == "\\":
            i += 2
            continue
        if c == "`" or text.startswith(("<(", ">("), i) and text[i - 1:i] != "$":
            return True
        if text.startswith("$(", i):
            lx = _Lexer(text)
            j = lx.balanced(i + 2, "(", ")")
            if text[i + 2:i + 3] != "(" or lx.balanced(i + 3, "(", ")") != j - 1 or lx.unsure:
                return True
            i += 3
            continue
        i += 1
    return False


MAX_BRACES = 256


def _braces(text):
    """The words bash and zsh make of `a{b,c}` and `a{1..3}`; [text] when nothing expands."""
    _check_time()
    opens = []
    for i, c in enumerate(text):
        if c == "{":
            opens.append((i, []))
        elif c == "," and opens:
            opens[-1][1].append(i)
        elif c == "}" and opens:
            start, commas = opens.pop()
            body = text[start + 1:i]
            m = re.fullmatch(r"(-?\d+)\.\.(-?\d+)|([A-Za-z])\.\.([A-Za-z])", body)
            if commas:
                cuts = [start] + commas + [i]
                parts = [text[a + 1:b] for a, b in zip(cuts, cuts[1:])]
            elif m:
                a, b = (int(m[1]), int(m[2])) if m[1] else (ord(m[3]), ord(m[4]))
                if abs(a - b) > MAX_BRACES:
                    raise OverBudget("a brace range is too large to judge")
                parts = [str(n) if m[1] else chr(n) for n in range(min(a, b), max(a, b) + 1)]
            else:
                continue
            out = []
            for part in parts:
                out += _braces(text[:start] + part + text[i + 1:])
                if len(out) > MAX_BRACES:
                    raise OverBudget("the braces expand to too many words to judge")
            return out
    return [text]


# ---------------------------------------------------------------- simple commands

def _split(tokens):
    """Simple commands. Reserved words are dropped; so are `for`/`select` headers, `case` words
    and patterns, and the name after `function` (none of them runs; what is substituted inside
    them is judged on its own)."""
    cmds, cur, piped = [], None, False
    cases = []                  # open `case` statements: "word" | "pattern" | "body"
    name_next = in_test = False

    def flush():
        nonlocal cur
        if cur is not None and (cur.argv or cur.redirects or cur.heredoc is not None):
            cmds.append(cur)
        cur = None

    for tok in tokens:
        if in_test:                         # `[[ ... ]]` compares; it runs nothing
            in_test = not (tok[0] == "w" and tok[1].value == "]]" and not tok[1].quoted)
            continue
        state = cases[-1] if cases else None
        if tok[0] == "op":
            flush()
            op = tok[1]
            if state == "pattern" and op == ")":
                cases[-1] = "body"
            elif state == "body" and op in (";;", ";&", ";;&"):
                cases[-1] = "pattern"
            elif state == "word" and op != "\n":
                cases.pop()     # not a form this reader knows: judge what follows as commands
            piped = op in ("|", "|&")
            continue
        if tok[0] == "w" and state in ("word", "pattern"):
            w = tok[1]
            if state == "word" and w.value in ("in", "{") and not w.quoted:
                cases[-1] = "pattern"
            elif state == "pattern" and w.value == "esac" and not w.quoted:
                cases.pop()
            continue
        if cur is None:
            cur = Cmd(argv=[], piped_in=piped)
            piped = False
        if tok[0] == "w":
            w = tok[1]
            if name_next:
                name_next = False
                continue
            if not cur.argv and not w.dynamic and not w.quoted:
                if w.value == "[[":
                    in_test = True
                    continue
                if w.value == "case":
                    cases.append("word")
                    continue
                if w.value == "esac" and cases:
                    cases.pop()
                name_next = w.value == "function"
                if w.value in KEYWORDS:
                    continue
            assign = not cur.argv and ASSIGN.match(w.value)
            values = [w.value] if w.dynamic or not w.brace or assign else _braces(w.value)
            odd = w.odd or len(values) > 1
            for v in values:
                cur.argv.append(_arg(v, odd and not assign))
                cur.dynamic.append(w.dynamic)
        else:
            _, op, target, body = tok
            if op in ("<<", "<<-"):
                cur.heredoc = body or ""
            elif op == "<<<":
                cur.heredoc = target.value
            else:
                many = target.brace and not target.dynamic and len(_braces(target.value)) > 1
                cur.redirects.append((op, target.value, target.dynamic or many))
    flush()
    return [c for c in cmds if not (c.argv and c.argv[0] in HEADERS and not c.dynamic[0])]


def parse(text, cwd=None, depth=0):
    """All simple commands and code blobs in `text`, unwrapped, sub-commands included."""
    if depth > MAX_DEPTH:
        raise TooDeep("the command nests shells or substitutions too deeply to judge")
    _check_time()
    lx = _Lexer(text)
    raw = _split(lx.run())
    out = Parsed([], [], text, unsure=list(lx.unsure))
    for sub in lx.subs:
        _merge(out, parse(sub, cwd, depth + 1))
    for c in raw:
        _expand(c, cwd, depth, out, raw)
    return out


def _strip_assignments(c):
    # `NAME=` is literal text here even when the value is not (`X=$(pwd)`): `$` never matches
    while c.argv and ASSIGN.match(c.argv[0]):
        k, _, v = c.argv[0].partition("=")
        c.env[k.rstrip("+")] = v
        c.argv, c.dynamic = c.argv[1:], c.dynamic[1:]


def _drop(c, n):
    c.argv, c.dynamic = c.argv[n:], c.dynamic[n:]


# option letters that take a value, per wrapper; a wrapper's first non-option word is the command
_WRAP = {
    "env": ("uCSP", ("--unset", "--chdir", "--split-string", "--default-signal",
                     "--ignore-signal", "--block-signal")),
    "command": ("", ()), "builtin": ("", ()), "exec": ("a", ()), "nohup": ("", ()),
    "time": ("fo", ()), "nice": ("n", ("--adjustment",)), "stdbuf": ("ioe", ()),
    "sudo": ("ugCDhprtTUc", ("--user", "--group", "--chdir", "--host", "--prompt",
                             "--role", "--type", "--other-user", "--close-from")),
    "doas": ("uC", ()), "caffeinate": ("tw", ()), "setsid": ("", ()), "arch": ("", ()),
    "chronic": ("", ()), "ionice": ("cnp", ()), "nocorrect": ("", ()), "noglob": ("", ()),
    "unbuffer": ("", ()), "timeout": ("sk", ("--signal", "--kill-after")),
    "gtimeout": ("sk", ("--signal", "--kill-after")),
    "xargs": ("aEeIiLlnPdsR", ("--arg-file", "--eof", "--replace", "--max-lines",
                               "--max-args", "--max-procs", "--delimiter", "--max-chars")),
}


def _unwrap_one(c):
    """Strip one wrapper. Returns the wrapper name, or None if argv[0] is not one."""
    prog = c.prog
    if c.prog_dynamic or prog not in _WRAP:
        return None
    takes, long_takes = _WRAP[prog]
    i, n = 1, len(c.argv)
    while i < n:
        a = c.argv[i]
        if a == "--":
            i += 1
            break
        if prog == "env" and ASSIGN.match(a):
            k, _, v = a.partition("=")
            c.env[k] = v
            i += 1
            continue
        if prog == "env" and (a in ("-S", "--split-string") or a.startswith("--split-string=")
                              or (a.startswith("-S") and len(a) > 2)):
            s = (a.split("=", 1)[1] if a.startswith("--split-string=")
                 else a[2:] if a.startswith("-S") and len(a) > 2 else
                 (c.argv[i + 1] if i + 1 < n else ""))
            j = i + 1 if a.startswith("--split-string=") or len(a) > 2 else i + 2
            try:
                words = shlex.split(s)
            except ValueError:
                words = s.split()
            c.argv = [prog] + words + c.argv[j:]
            c.dynamic = [False] * (1 + len(words)) + c.dynamic[j:]
            _unwrap_one(c)
            return prog
        if a.startswith("--"):
            if "=" not in a and a in long_takes:
                i += 2
            else:
                i += 1
            continue
        if a.startswith("-") and len(a) > 1 and not (prog == "nice" and a[1:].isdigit()):
            letters = a[1:]
            for k, ch in enumerate(letters):
                if ch in takes:
                    i += 1 if k < len(letters) - 1 else 2
                    break
            else:
                i += 1
            if prog == "command" and ("v" in letters or "V" in letters):
                c.argv, c.dynamic = [], []      # `command -v x` only looks x up
                return prog
            continue
        if prog in ("timeout", "gtimeout"):     # the duration
            i += 1
        break
    _drop(c, i)
    _strip_assignments(c)
    return prog


def _merge(out, p):
    out.cmds += p.cmds
    out.blobs += p.blobs
    out.unsure += p.unsure
    out.sourced += p.sourced


def _read(path, cwd):
    """A file's text for a scan, within the read budget; None if it is not a readable file."""
    _check_time()
    p = os.path.expanduser(path)
    p = p if os.path.isabs(p) else os.path.join(cwd or os.getcwd(), p)
    try:
        if not os.path.isfile(p):
            return None
        with open(p, "rb") as f:
            data = f.read(min(MAX_READ, _budget[0]) + 1)
    except OSError:
        return None
    _budget[0] -= len(data)
    if _budget[0] < 0 or len(data) > MAX_READ:
        raise OverBudget(f"{path} is too large to read and judge")
    return data.decode("utf-8", "replace")


def _unsure(out, what, instead):
    out.unsure.append((what, instead))


def _expand(c, cwd, depth, out, siblings):
    _strip_assignments(c)
    while c.argv:
        w = _unwrap_one(c)
        if w is None:
            break
        c.origin = (c.origin + " " + w).strip()
        if w == "xargs":
            c.xargs = True
    if not c.argv:
        if c.redirects or c.env:
            out.cmds.append(c)          # `> file`, `env > file`, `A=1`: redirects still write
        return
    prog = c.prog
    args = c.argv[1:]
    if c.prog_dynamic:
        out.cmds.append(c)
        return
    if prog == "alias" and any("=" in a for a in args):
        _unsure(out, "an alias definition", "call the program by its own name")
        return
    if prog == "repeat" and len(args) > 1:         # zsh: repeat N command
        _drop(c, 2)
        _expand(c, cwd, depth + 1, out, siblings)
        return
    if prog == "trap" and args and args[0] not in ("-", "-l", "-p", ""):
        if c.dynamic[1]:
            _unsure(out, "`trap` with a command built at run time", "write the command itself")
            return
        _sub(args[0], cwd, depth, out, "trap")
        return
    if prog == "eval":
        if any(c.dynamic[1:]):
            _unsure(out, "`eval` of text built at run time", "write the command itself")
            return
        _merge(out, parse(" ".join(args), cwd, depth + 1))
        return
    if prog in ("source", "."):
        body = _read(args[0], cwd) if args and not c.dynamic[1] else None
        venv = bool(args) and args[0].endswith("/bin/activate")
        if body is None:
            _unsure(out, f"`{prog}` of a file that cannot be read now",
                    "call the environment's programs by path (`.venv/bin/python -m pytest`), or "
                    f"run `{prog}` in a later command, when the file exists" if venv else
                    "run the script with `bash <file>` where the file exists")
            return
        if venv and _venv_activate(body, cwd, depth):
            return
        out.sourced.append(list(args))
        _sub(body, cwd, depth, out, f"source {args[0]}")
        return
    if prog in ("watch", "flock"):
        rest = [a for a in args if not a.startswith("-")]
        if prog == "flock" and rest:
            rest = rest[1:]
        _sub(" ".join(rest), cwd, depth, out, prog)
        return
    if prog in ("find", "fd"):
        out.cmds.append(c)
        i = 0
        while i < len(args):
            if args[i] in ("-exec", "-execdir", "-ok", "-okdir", "-x", "--exec", "-X",
                           "--exec-batch"):
                j = i + 1
                while j < len(args) and args[j] not in (";", "+", "\\;"):
                    j += 1
                sub = Cmd(argv=args[i + 1:j], dynamic=c.dynamic[i + 2:j + 1], xargs=True,
                          origin=f"{prog} {args[i]}")
                _expand(sub, cwd, depth + 1, out, siblings)
                i = j
            i += 1
        return
    if prog in SHELLS or INTERPRETERS.match(prog):
        _program_input(c, prog, args, cwd, depth, out)
        out.cmds.append(c)
        return
    out.cmds.append(c)


# What the activate scripts of venv, virtualenv and uv do (NS9). The text is judged, not the name:
# a script with any other command goes through the rules like every sourced file.
_VENV_PROGS = {"deactivate", "pydoc", "[", "export", "unset", "hash", "true", "echo", "exit",
               "uname", "cygpath", "basename", "alias", "unalias", "command"}
_VENV_VARS = re.compile(r"(_OLD_)?(VIRTUAL_\w+|SCRIPT_PATH)|PATH|PS1|PYTHONHOME")
_VENV_LINES = re.compile(r'^\s*python -m pydoc "\$@"$|\$\(command -v cygpath &> /dev/null\)', re.M)


def _venv_activate(body, cwd, depth):
    p = parse(_VENV_LINES.sub("true", body), cwd, depth + 1)
    return "VIRTUAL_ENV" in body and not p.unsure and not p.blobs and all(
        (not c.argv or c.prog in _VENV_PROGS and not c.prog_dynamic)
        and all(_VENV_VARS.fullmatch(k) for k in c.env)
        and all(t == "/dev/null" or op in ("<", "<&", ">&") for op, t, _ in c.redirects)
        for c in p.cmds)


def _program_input(c, prog, args, cwd, depth, out):
    """What a shell or interpreter will run: parsed (shell) or kept as a blob (others)."""
    shell_ = prog in SHELLS
    if c.xargs:
        _unsure(out, f"`{prog}` run by xargs or find -exec", "run the script file directly")
        return
    if c.piped_in and not _has_code_source(args, shell_):
        _unsure(out, f"code piped into `{prog}`", "write the script to a file and run the file")
        return
    for op, target, dyn in c.redirects:
        if op == "<" and not _has_code_source(args, shell_):
            body = None if dyn else _read(target, cwd)
            if body is None:
                _unsure(out, f"`{prog}` reading code from {target}", "run the file directly")
                return
            _code(body, shell_, cwd, depth, out, f"{prog} < {target}", inline=False)
    if c.heredoc is not None:
        _code(c.heredoc, shell_, cwd, depth, out, f"{prog} heredoc", inline=True)
    if not shell_:
        for i, a in enumerate(args):
            if a.startswith("-m") and len(a) > 2:        # -mflowbook is -m flowbook
                args = args[:i] + ["-m", a[2:]] + args[i + 1:]
                break
        if "-m" in args:
            k = args.index("-m")
            if k + 1 < len(args) and args[k + 1].split(".")[0] == "flowbook":
                out.cmds.append(Cmd(argv=["python -m flowbook"] + args[k + 2:],
                                    dynamic=[False] * (len(args) - k - 1), origin=prog))
        if any(c.dynamic[1:]):
            _unsure(out, f"`{prog}` with arguments built at run time",
                    "write the code or the script path literally")
            return
        out.blobs.append(Blob(" ".join(args), f"{prog} arguments", inline=True))
        first = next((a for a in args if not a.startswith("-")), None)
        if first and "-c" not in args and "-e" not in args:
            body = _read(first, cwd)
            if body is not None:
                out.blobs.append(Blob(body, f"{prog} {first}"))
        return
    script, i = None, 0
    while i < len(args):
        a = args[i]
        if a.startswith("-") and len(a) > 1 and not a.startswith("--") and "c" in a[1:]:
            if i + 1 >= len(args) or c.dynamic[i + 2]:
                _unsure(out, f"`{prog} -c` with a script built at run time",
                        "write the commands themselves")
                return
            script = args[i + 1]
            break
        if a.startswith(("-", "+")):
            i += 1
            continue
        if c.dynamic[i + 1]:
            _unsure(out, f"`{prog}` running a script named at run time", "name the script file")
            return
        body = _read(a, cwd)
        if body is not None:
            _sub(body, cwd, depth, out, f"{prog} {a}")
        break
    if script:
        _sub(script, cwd, depth, out, f"{prog} -c")


def _has_code_source(args, shell_):
    """True when the code comes from an argument or a file, so stdin is only data."""
    for a in args:
        if a == "-" or (shell_ and a == "-s"):
            return False
        if a.startswith("-") and not a.startswith("--") and (
                ("c" in a[1:]) if shell_ else (a[1:2] in ("c", "e", "m", "E", "r"))):
            return True
        if not a.startswith(("-", "+")):
            return True
    return False


def _code(text, shell_, cwd, depth, out, origin, inline):
    if shell_:
        _sub(text, cwd, depth, out, origin)
    else:
        out.blobs.append(Blob(text, origin, inline=inline))


def _sub(text, cwd, depth, out, origin):
    p = parse(text, cwd, depth + 1)
    for c in p.cmds:
        c.origin = (origin + (" > " + c.origin if c.origin else "")).strip()
    _merge(out, p)
