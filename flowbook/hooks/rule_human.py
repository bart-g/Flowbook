"""The `human` rule: agents may not run human-only actions (spec §7.1, §7.4, §11.2).

THE ONE PLACE FOR THE RULE (T16 AC6). Decision M2-1 (Bart, 2026-12-17): a `human` call that
carries a one-time code passes, because the code is the proof and the manager types a code Bart
relayed; every other `human` call is denied. Set ALLOW_RELAYED_CODE to False to deny the whole
verb (the spec text before M2-1). Both variants are tested.

Only one form passes (review B5): the program `flowbook` (or `wf`) by name, the verb `human` as a
plain word, and exactly one `--code` option with a plain, non-empty value. Anything the reader
cannot pin down is denied: a verb or code built at run time, a second `--code` or an argparse
abbreviation of it (`--cod`), `python -m flowbook`, and Flowbook called from interpreter code.
"""

import os

ALLOW_RELAYED_CODE = True          # decision M2-1

CLI_NAMES = {"flowbook", "wf"}
SEE = "Ask the manager to bring it to the human (a terminal answer or a one-time code)."


def _deny(why):
    return f"Flowbook hook: {why}; denied. Human-only actions need the human. {SEE}"


def _verb(argv, dynamic):
    """(index of the first word that is not an option, or None)."""
    for i in range(1, len(argv)):
        if argv[i] == "--":
            return None
        if dynamic[i] or not argv[i].startswith("-"):
            return i
    return None


def _code_options(args, dynamic):
    """Every use of `--code` (argparse also takes any prefix of it from `--c`), as
    (value, value is dynamic). Arguments after `--` are not options."""
    out, i = [], 0
    while i < len(args):
        a = args[i]
        if a == "--":
            break
        name, eq, val = a.partition("=")
        if len(name) >= 3 and "--code".startswith(name):
            if eq:
                out.append((val, dynamic[i]))
            else:
                nxt = args[i + 1] if i + 1 < len(args) else ""
                out.append((nxt, dynamic[i + 1] if i + 1 < len(args) else False))
                i += 1
        i += 1
    return out


def check_argv(argv, dynamic=None, allow_code=None):
    allow_code = ALLOW_RELAYED_CODE if allow_code is None else allow_code
    dynamic = list(dynamic) if dynamic is not None else [False] * len(argv)
    v = _verb(argv, dynamic)
    if v is None:
        return None
    if dynamic[v] or set(argv[v]) & set("*?[{"):
        return _deny("the `flowbook` verb is built at run time, so it could be `human`")
    if argv[v] != "human":
        return None
    args, dyn = argv[v + 1:], dynamic[v + 1:]
    options = args[:args.index("--")] if "--" in args else args
    if any(a in ("-h", "--help") for a in options):
        return None                  # argparse prints help and stops
    if not allow_code:
        return _deny("`flowbook human` is denied in agent sessions")
    codes = _code_options(args, dyn)
    if len(codes) != 1:
        return _deny("`flowbook human` needs exactly one `--code <code>`" if codes else
                     "`flowbook human` is denied without a one-time code (`--code <code>`)")
    value, value_dyn = codes[0]
    if value_dyn:
        return _deny("the one-time code is built at run time; type it as a plain word")
    if not value.strip() or value.startswith("-"):
        return _deny("the one-time code is empty")
    return None


def check(call, ctx):
    p = call.parsed
    if p is None:
        return None
    for c in p.cmds:
        if not c.argv or c.prog_dynamic:
            continue                 # a dynamic program is denied by the git rule (H1)
        if c.argv[0] == "python -m flowbook":
            if "human" in c.argv[1:] or any(c.dynamic[1:]):
                return _deny("`python -m flowbook human` is not the plain form")
            continue
        if os.path.basename(c.argv[0]) in CLI_NAMES:
            if c.xargs:
                return _deny("`flowbook` gets arguments at run time (xargs or find -exec)")
            r = check_argv(c.argv, c.dynamic)
            if r:
                return r
    for b in p.blobs:
        t = b.text.casefold()
        if "flowbook" in t and "human" in t:
            return _deny(f"code given to an interpreter ({b.origin}) names `flowbook` and "
                         "`human`")
    return None
