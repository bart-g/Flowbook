"""H1 for posts and change requests (spec §6.4 keys `post` and `open_change_request`).

The Claude adapter's default list of post commands names real tools (`gh`, `glab`, HTTP
clients) and MCP tool names. It lives only here, in the Claude hook module; the core names none.
A read passes; a write is a post, or a change request when it opens one.
"""

import re

ADVICE = {"post": "Draft it with `flowbook record draft`; the human approves posts by number.",
          "open_change_request": "Opening a change request is not a worker step; the manager "
                                 "or the human opens it."}

CR_ACTIONS = {("pr", "create"), ("mr", "create")}
READ_ACTIONS = {"view", "list", "status", "diff", "checks", "browse", "download", "watch",
                "search", "ls", "show", "get"}
READ_TOP = {"status", "search", "browse", "help", "version", "completion", "--version",
            "--help", "-h"}
MCP_READ = {"get", "list", "search", "read", "fetch", "query", "describe", "view", "show",
            "find", "lookup", "whoami", "count", "guide", "explain", "preview", "inspect"}
# A write word anywhere in an MCP action makes it a write (review S6: `get_or_create_issue`).
MCP_WRITE = {"create", "post", "send", "merge", "delete", "update", "add", "set", "push",
             "comment", "write", "edit", "close", "approve", "upload", "publish", "reply",
             "submit", "resolve", "dismiss", "fork", "assign", "label", "mark", "manage", "remove",
             "rerun", "cancel", "trigger", "run", "dispatch", "invite", "share", "move", "rename",
             "copy", "pin", "unpin", "react", "star", "watch", "unwatch", "lock", "unlock",
             "transfer", "archive", "restore", "insert", "replace", "patch", "put", "str",
             "declare", "complete", "authenticate", "batch", "import", "export", "save", "store"}
MCP_CR = re.compile(r"(pull|merge)_request")
HTTP_WRITE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}


def _deny(ctx, key, what):
    return (f"Flowbook hook H1: {what} is denied in agent sessions (authority {key} = "
            f"{ctx.authority.get(key)!r}). {ADVICE[key]}")


def _blocked(ctx, key):
    return ctx.authority.get(key) != "agent"


def _gh(argv):
    """'read' | 'post' | 'cr' for a gh or glab command line."""
    args = [a for a in argv[1:]]
    pos = [a for a in args if not a.startswith("-")]
    if not pos:
        return "read"
    top = pos[0]
    if top in READ_TOP or (top == "auth" and pos[1:2] == ["status"]) or \
            (top == "config" and pos[1:2] in (["get"], ["list"])):
        return "read"
    if top == "api":
        return _gh_api(args)
    action = pos[1] if len(pos) > 1 else ""
    if (top, action) in CR_ACTIONS:
        return "cr"
    if action in READ_ACTIONS:
        return "read"
    return "post"


def _gh_api(args):
    """gh api sends GET, or POST once a field or body is given, unless -X/--method says."""
    method, has_body = None, False
    for i, a in enumerate(args):
        if a in ("-X", "--method") and i + 1 < len(args):
            method = args[i + 1]
        elif a.startswith("--method="):
            method = a.split("=", 1)[1]
        elif a.startswith("-X") and len(a) > 2:
            method = a[2:]
        elif a in ("-f", "-F", "--field", "--raw-field", "--input") or \
                a.startswith(("--field=", "--raw-field=", "--input=")):
            has_body = True
    method = (method or ("POST" if has_body else "GET")).upper()
    return "read" if method in ("GET", "HEAD") else "post"


def _curl(args):
    for i, a in enumerate(args):
        if a in ("-X", "--request"):
            if i + 1 < len(args) and args[i + 1].upper() in HTTP_WRITE_METHODS:
                return True
        elif a.startswith("--request="):
            if a.split("=", 1)[1].upper() in HTTP_WRITE_METHODS:
                return True
        elif a.startswith(("--data", "--form", "--json", "--upload-file", "--config")) or \
                a in ("-T", "-K") or (a.startswith("-K") and len(a) > 2):
            return True
        elif a.startswith("-") and not a.startswith("--") and len(a) > 1:
            letters = a[1:]
            for k, ch in enumerate(letters):
                if ch in "dFTK":
                    return True
                if ch == "X":
                    m = letters[k + 1:] or (args[i + 1] if i + 1 < len(args) else "")
                    if m.upper() in HTTP_WRITE_METHODS:
                        return True
                    break
                if ch in "oHAeuwbcrEKm":        # options that take a value: stop reading
                    break
    return False


def _wget(args):
    for a in args:
        if a.startswith(("--post-data", "--post-file", "--body-data", "--body-file")):
            return True
        if a.startswith("--method"):
            m = a.split("=", 1)[1] if "=" in a else ""
            if m.upper() in HTTP_WRITE_METHODS or not m:
                return True
    return False


def _httpie(args):
    pos = [a for a in args if not a.startswith("-")]
    if pos and pos[0].upper() in HTTP_WRITE_METHODS:
        return True
    return any(re.match(r"^[^:/=@]+(:=|==|=|@|:=@)", a) and "==" not in a for a in pos[1:])


BLOB_POST = re.compile(
    r"\b(gh|glab)\b[^\n;|&]{0,40}?\b(pr|mr|issue|release|repo|gist|api)\b[^\n;|&]{0,40}?"
    r"\b(create|comment|merge|close|edit|review|note|delete|-f|-X|--method)\b"
    r"|\b(requests|httpx|session|client)\.(post|put|patch|delete)\s*\("
    r"|method\s*[:=]\s*['\"](POST|PUT|PATCH|DELETE)['\"]|\bdata\s*=\s*[b'\"{]"
    r"|\burlopen\s*\(|\bfetch\s*\([^)]*method"
    r"|\bcurl\b[^\n]{0,80}?(\s-X\s*(POST|PUT|PATCH|DELETE)|\s--data|\s-d\s)", re.I)


def check(call, ctx):
    if call.mcp:
        action = call.tool.rsplit("__", 1)[-1].lower()
        words = re.split(r"[_\-]+", action)
        if not (set(words) & MCP_WRITE) and (words[0] in MCP_READ or words[-1] in MCP_READ):
            return None
        if MCP_CR.search(action) and "create" in words:
            if _blocked(ctx, "open_change_request"):
                return _deny(ctx, "open_change_request", f"the tool `{call.tool}`")
            return None
        if _blocked(ctx, "post"):
            return _deny(ctx, "post", f"the tool `{call.tool}` (it writes outside the worktree)")
        return None
    p = call.parsed
    if p is None:
        return None
    for c in p.cmds:
        if not c.argv or c.prog_dynamic:
            continue
        prog, args = c.prog, c.argv[1:]
        kind = None
        if prog in ("gh", "glab"):
            kind = _gh(c.argv)
            if c.xargs and kind == "read" and len([a for a in args if not a.startswith("-")]) < 2:
                kind = "post"
        elif prog == "curl" and _curl(args):
            kind = "post"
        elif prog == "wget" and _wget(args):
            kind = "post"
        elif prog in ("http", "https", "xh", "xhs") and _httpie(args):
            kind = "post"
        if kind == "cr" and _blocked(ctx, "open_change_request"):
            return _deny(ctx, "open_change_request", f"`{prog} {' '.join(args[:2])}`")
        if kind == "post" and _blocked(ctx, "post"):
            return _deny(ctx, "post", f"`{prog} {' '.join(args[:2])}` (it writes to a remote)")
    if _blocked(ctx, "post"):
        for b in p.blobs:
            if BLOB_POST.search(b.text):
                return _deny(ctx, "post", f"code given to an interpreter ({b.origin}) that posts")
    return None
