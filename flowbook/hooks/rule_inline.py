"""Interpreter code written in the command itself (`python3 -c`, `node -e`, a heredoc):
the hook cannot follow what it does, so it fails closed (review item 1). Such code is denied when
it can start a process, use the network, or names a protected place. Plain inline code (math,
JSON, text edits in the worktree) still runs. Script files are scanned more narrowly by the git,
post and human rules. Code built at run time can still hide all of this: see docs/hooks.md.
"""

import re

SPAWN = re.compile(r"\b(subprocess|os\.system|os\.popen|os\.exec\w*|os\.spawn\w*|os\.fork|"
                   r"pty\.spawn|Popen|child_process|execSync|spawnSync|execFile|shell_exec|"
                   r"proc_open|passthru|IO\.popen|Open3|Kernel\.system|"
                   r"(?<![\w.])system\s*\(|(?<![\w.])exec\s*\(|(?<![\w.])eval\s*\(|"
                   r"__import__|importlib|ctypes|multiprocessing)")
NETWORK = re.compile(r"\b(urllib|urlopen|http\.client|httplib|requests|httpx|aiohttp|socket|"
                     r"smtplib|ftplib|telnetlib|fetch\s*\(|XMLHttpRequest|Net::HTTP|LWP|"
                     r"HTTP::Tiny|IO::Socket|curl_exec|WebSocket|net\.connect|https?\.request)")
PROTECTED = re.compile(r"\.git(?![\w-])|\.flowbook(?!/staging)|\.claude|gitconfig|"
                       r"site-packages|dist-packages", re.I)
INSTEAD = "Write the code to a script file in the worktree and run the file, or use a plain command."


def check(call, ctx):
    p = call.parsed
    if p is None:
        return None
    marks = [ctx.records]
    for b in p.blobs:
        if not b.inline:
            continue
        for rx, what in ((SPAWN, "starts a process"), (NETWORK, "uses the network"),
                         (PROTECTED, "names a protected place")):
            m = rx.search(b.text)
            if m:
                return (f"Flowbook hook: inline interpreter code ({b.origin}) {what} "
                        f"(`{m.group(0)}`); denied. {INSTEAD}")
        if any(mk and mk in b.text for mk in marks):
            return (f"Flowbook hook: inline interpreter code ({b.origin}) names the records "
                    f"folder; denied. {INSTEAD}")
    return None
