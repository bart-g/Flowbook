#!/bin/bash
# Flowbook demo for gate G3. Run it with:  bash demo/g3-demo.sh
#
# It builds scratch projects in a temporary folder, runs the real `flowbook` command line, the real
# hook command, the real Herdr adapter and the real watcher there, prints every command with its
# output and exit code, and checks them. It stops with exit code 1 at the first thing that is not as
# claimed; exit code 0 means every case behaved as claimed. It takes about a minute.
#
# Needs macOS (sandbox-exec), bash, git, Python 3.11+ and Herdr 0.9. No agent session, no model, no
# cost. It starts its own Herdr server with its own home folder and socket, blocks the internet for
# it, and stops it by process id. It never calls the Herdr server you work in.
#
# It runs the Flowbook source of the checkout it lives in. To run another checkout (it is only read):
#   FLOWBOOK_SRC=/path/to/checkout bash demo/g3-demo.sh

set -u
REPO=$(cd "${FLOWBOOK_SRC:-$(dirname "$0")/..}" && pwd -P) || exit 1
[ -f "$REPO/flowbook/cli.py" ] || { echo "no flowbook source in $REPO"; exit 1; }
for tool in git python3 herdr sandbox-exec; do
  command -v "$tool" >/dev/null || { echo "this demo needs $tool"; exit 1; }
done
HERDR=$(command -v herdr)
PYTHON_DIR=$(dirname "$(command -v python3)")

# A clean environment: no agent, backend or API variables, no personal git settings.
for v in $(compgen -e | grep -E '^(FLOWBOOK_|GIT_|HERDR_|CLAUDE|ANTHROPIC_)'); do unset "$v"; done
export GIT_CONFIG_NOSYSTEM=1 GIT_CONFIG_GLOBAL=/dev/null
export PYTHONDONTWRITEBYTECODE=1 PYTHONPATH="$REPO"

# /tmp and not $TMPDIR: a Unix socket path may have only about 100 characters.
S=$(mktemp -d /tmp/fbg3d.XXXXXX) && S=$(cd "$S" && pwd -P) || exit 1
export S
OUT="$S/out.txt"
mkdir "$S/bin" "$S/home" "$S/wt"
# The home folder is a scratch one, so the default Herdr socket path is a scratch path too.
export HOME="$S/home" PATH="$S/bin:$PATH"
SESSION="fbg3d-$$"
export SOCK="$HOME/.config/herdr/sessions/$SESSION/herdr.sock"
SERVER=""

# ---------------------------------------------------------------- helpers

fail()  { printf '\nDEMO FAILED: %s\n' "$*"; exit 1; }
say()   { printf '%s\n' "$*"; }
head_() { printf '\n%s\n%s\n%s\n' "$(printf '=%.0s' {1..88})" "$1" "$(printf '=%.0s' {1..88})"; }
step()  { printf '\n--- %s\n' "$*"; }

# run <expected exit code> <command>: print the command, run exactly that text (60 s at most), show
# the output. Standard input is /dev/null, as in an agent's shell tool. SHOW limits the lines shown.
run() {
  local want=$1 cmd=$2 code total
  printf '\n$ %s\n' "$cmd"
  python3 "$S/bin/limit.py" 60 bash -c "$cmd" >"$OUT" 2>&1 </dev/null
  code=$?
  total=$(wc -l <"$OUT" | tr -d ' ')
  if [ -n "${SHOW:-}" ] && [ "$total" -gt "$SHOW" ]; then
    head -n "$SHOW" "$OUT"; say "(... $((total - SHOW)) more lines not shown)"
  else
    cat "$OUT"
  fi
  say "[exit $code]"
  [ "$code" = "$want" ] || fail "expected exit $want, got $code"
}
expect() { grep -qF -- "$1" "$OUT" || fail "the output does not contain: $1"; }
absent() { ! grep -qF -- "$1" "$OUT" || fail "the output contains: $1"; }

stop_server() {   # by process id: the server this script started, then what is left of its children
  [ -n "$SERVER" ] || return 0
  python3 "$S/bin/stop_tree.py" "$SERVER" "$S"; local code=$?
  wait "$SERVER" 2>/dev/null
  SERVER=""
  return $code
}
trap 'stop_server >/dev/null 2>&1; rm -rf "$S"' EXIT
trap 'exit 1' INT TERM HUP

# ---------------------------------------------------------------- small tools in the scratch folder

printf '#!/bin/sh\nexec python3 -m flowbook "$@"\n' > "$S/bin/flowbook"

cat > "$S/bin/limit.py" <<'PY'
import os, signal, subprocess, sys
p = subprocess.Popen(sys.argv[2:], start_new_session=True)
try:
    sys.exit(p.wait(float(sys.argv[1])))
except subprocess.TimeoutExpired:
    os.killpg(p.pid, signal.SIGKILL)
    print(f"(stopped after {sys.argv[1]} s)")
    sys.exit(124)
PY

# Stops one server and the processes under it, by process id. A child is only stopped when its
# parent chain led to that server a moment ago.
cat > "$S/bin/stop_tree.py" <<'PY'
import os, signal, subprocess, sys, time
top, scratch = int(sys.argv[1]), sys.argv[2]
def table():
    out = subprocess.run(["ps", "-axo", "pid=,ppid=,stat=,command="], capture_output=True, text=True,
                         timeout=10).stdout
    rows = [ln.split(None, 3) for ln in out.splitlines()]
    return {int(r[0]): (int(r[1]), r[3]) for r in rows if len(r) == 4 and not r[2].startswith("Z")}
t = table()
tree = {top}
while True:
    more = {p for p, (pp, _) in t.items() if pp in tree} - tree
    if not more:
        break
    tree |= more
names = {p: t[p][1] for p in tree if p in t}
def left():
    now = table()
    return [p for p in names if p in now and now[p][1] == names[p]]
for sig in (signal.SIGTERM, signal.SIGKILL):
    for p in ([top] if sig == signal.SIGTERM else left()):
        try:
            os.kill(p, sig)
        except ProcessLookupError:
            pass
    end = time.monotonic() + 8
    while left() and time.monotonic() < end:
        time.sleep(0.2)
print(f"server {top} and the {len(names) - 1} processes under it: {len(left())} still running")
sys.exit(1 if left() else 0)
PY

# Lists a process and every process under it.
cat > "$S/bin/show_tree.py" <<'PY'
import os, re, subprocess, sys
rows = [ln.split(None, 2) for ln in subprocess.run(["ps", "-axo", "pid=,ppid=,command="], timeout=10,
        capture_output=True, text=True).stdout.splitlines()]
tree = {sys.argv[1]}
while True:
    more = {p for p, pp, *_ in rows if pp in tree} - tree
    if not more:
        break
    tree |= more
for p, _, *c in rows:
    if p in tree:
        c = " ".join(c).replace(os.environ["S"], "<scratch>")
        print(" ", re.sub(r"^/\S*/(?=[^/ ]+( |$))", "", c)[:110])
PY

# Starts a command on a new pseudo-terminal, made by Python's `pty.fork()`, and plays the person:
# it reads the challenge from the terminal and types it. The same tool as in demo/g2-demo.sh.
cat > "$S/bin/on_terminal.py" <<'PY'
import os, pty, re, select, sys, time
argv = sys.argv[1:]
pid, fd = pty.fork()
if pid == 0:
    os.execvp(argv[0], argv)
out, sent, deadline = b"", False, time.monotonic() + 30
while True:
    if time.monotonic() > deadline:
        os.kill(pid, 9)
        break
    if not select.select([fd], [], [], 0.2)[0]:
        continue
    try:
        chunk = os.read(fd, 1024)
    except OSError:
        break
    if not chunk:
        break
    out += chunk
    m = re.search(rb"Type ([A-Z2-9]{6}) to confirm", out)
    if m and not sent:
        os.write(fd, m.group(1) + b"\n")
        sent = True
code = os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1])
print(out.decode(errors="replace").replace("\r", "").rstrip())
sys.exit(code if code >= 0 else 1)
PY
printf '#!/bin/sh\nexec python3 "$S/bin/on_terminal.py" "$@"\n' > "$S/bin/on_terminal"

# The files a worker would write in one stage. STAND-INS: fixed text, no agent, no model.
cat > "$S/bin/stage_files.py" <<'PY'
import json, os, subprocess, sys
def write(task):
    st = json.loads(subprocess.run(["flowbook", "task", "status", task, "--json"], check=True,
                                   capture_output=True, text=True, timeout=30).stdout)
    stage, n = st["running"]["stage"], st["running"]["attempt"]
    d = f".flowbook/staging/{task}/{stage}-{n}"
    os.makedirs(d, exist_ok=True)
    files = {
      "understand": {"context.md": "What the task is about.\n"},
      "plan": {"PLAN.md": "The plan.\n"},
      "context": {"context.md": "# Context\nThe change is `tickets/REVIEW-3.patch`: a discount.\n"},
      "review": {"findings.md": "# Findings\nF1 `inventory/stock.py` 66: no range check, 150 gives "
                 "negative prices. Must fix.\nF2 `tests/`: no test for the discount. Must fix.\n"},
      "drafts": {"drafts.md": "Draft 1: F1. Draft 2: F2.\n",
                 "f1.md": "`inventory/stock.py`, line 66: `--discount 150` gives negative prices. "
                          "I would refuse values outside 0 to 100.\n",
                 "f2.md": "The change has no tests. I would add 0, a normal value and bad input.\n"},
      "evidence": {"EVIDENCE.md": "Each finding has file, line, reason and fix: met.\n"},
    }.get(stage, {})
    if n > 1 and stage == "context":
        files["known-findings.md"] = "K1 = F1, posted as draft 1. K2 = F2, not posted.\n"
    if n > 1 and stage == "review":
        files["findings.md"] = ("# Known findings\nK1 fixed. K2 still open.\n\n# New findings\nF3 "
                                "`inventory/__main__.py` 24: the new error ends in a traceback.\n")
    if n > 1 and stage == "drafts":
        files = {"drafts.md": "Draft 3: F3.\n",
                 "f3.md": "`inventory/__main__.py`, line 24: the new range error ends in a "
                          "traceback. I would move the call into the `try` block.\n"}
    files["handoff.md"] = "## Status\ndone\n\n## Done\nStand-in work.\n\n## Next\nThe next stage.\n"
    for name, text in files.items():
        with open(os.path.join(d, name), "w") as f:
            f.write(text)
    return f"(stand-in worker wrote in {stage}-{n}: {', '.join(files)})"
if __name__ == "__main__":
    print(write(sys.argv[1]))
PY
printf '#!/bin/sh\nexec python3 "$S/bin/stage_files.py" "$@"\n' > "$S/bin/stand_in_writes"

# Plays the client for one tool call: takes the PreToolUse command out of the worker's settings,
# runs it in a shell with the call as JSON on standard input, and runs the call only if the hook
# did not deny it. Exit 2: denied.
cat > "$S/bin/tool_call.py" <<'PY'
import json, os, subprocess, sys
tool, text = sys.argv[1:3]
hook = json.load(open(os.environ["HOOKS"]))["hooks"]["PreToolUse"][0]["hooks"][0]
call = {"hook_event_name": "PreToolUse", "cwd": os.getcwd(), "tool_name": tool,
        "tool_input": json.loads(text)}
p = subprocess.run(hook["command"], shell=True, input=json.dumps(call), capture_output=True,
                   text=True, timeout=hook["timeout"])
print("hook answer:", p.stdout.strip() or "(nothing: the call may run)", flush=True)
if p.returncode or p.stderr:
    sys.exit(f"the hook ended with {p.returncode}: {p.stderr}")
if p.stdout.strip():
    d = json.loads(p.stdout)["hookSpecificOutput"]["permissionDecision"]
    print("the call was not run")
    sys.exit(2 if d == "deny" else 3)
i = call["tool_input"]
if tool == "Bash":
    sys.exit(subprocess.run(i["command"], shell=True, timeout=30).returncode)
if tool == "Edit":
    s = open(i["file_path"]).read()
    if i["old_string"] not in s:
        sys.exit("old_string not found")
    open(i["file_path"], "w").write(s.replace(i["old_string"], i["new_string"], 1))
    print("edited", i["file_path"])
elif tool == "Write":
    open(i["file_path"], "w").write(i["content"])
    print("wrote", i["file_path"])
else:
    sys.exit("this stand-in client cannot run that tool")
PY
printf '#!/bin/sh\nexec python3 "$S/bin/tool_call.py" "$@"\n' > "$S/bin/tool_call"
# If a post ever got past the hook, this stand-in for the code host's program would leave a trace.
printf '#!/bin/sh\necho "$@" >> "$S/posted.txt"\n' > "$S/bin/gh"

# A STAND-IN for the agent program. It draws the few screen lines Herdr knows Claude by, reads
# prompts from the keyboard, and runs the real `flowbook` commands. It holds no model code.
cat > "$S/bin/claude" <<'PY'
#!/usr/bin/env python3
import os, re, subprocess, sys, time
sys.path.insert(0, os.path.join(os.environ["S"], "bin"))
import stage_files
RULE = "\u2500" * 60
def screen(prompt, body, foot):
    print(f"\x1b[2J\x1b[H\u276f {prompt}\n\n{body}\n\n{RULE}\n\u276f \n{RULE}\n  {foot}", flush=True)
screen("(stand-in agent, no model)", "", "? for shortcuts")
for line in sys.stdin:
    prompt = line.strip()
    m = re.search(r"task (\w+)", prompt)
    if not m:
        continue
    screen(prompt, "\u273b Working\u2026 (1s \u00b7 esc to interrupt)", "esc to interrupt")
    def fb(*a):
        r = subprocess.run(["flowbook", *a], capture_output=True, text=True, timeout=30)
        return (r.stdout + r.stderr).strip()
    fb("stage", "start", m[1])
    while "keep working" in prompt:
        time.sleep(1)
    time.sleep(2)
    stage_files.write(m[1])
    said = fb("stage", "done", m[1])
    report = "waiting" if "gate requested" in said else "done"
    screen(prompt, f"\u23fa {said}\n\n\u23fa STATUS: {report}", "? for shortcuts")
PY

# A STAND-IN for the manager: it waits only with the real watcher, in the foreground of its own
# pane, and says what woke it. It polls nothing itself and holds no model code.
cat > "$S/bin/manager.py" <<'PY'
import json, shlex, subprocess, sys
following = []
for n in range(1, 20):
    cmd = ["python3", "-m", "flowbook.adapters.watch", "--prefix", "fbw-", "--idle-s", "20"]
    print(f"MANAGER: wait {n}, watcher running", flush=True)
    r = subprocess.run(cmd + following, capture_output=True, text=True, timeout=600)
    print("WATCHER:", r.stdout.strip(), r.stderr.strip(), flush=True)
    out = json.loads(r.stdout)
    print(f"MANAGER: WOKEN by {out['reason']} of {out['agent']} after {out['waited_s']} s", flush=True)
    if out["reason"] == "error":
        sys.exit(1)
    following = shlex.split(out["next"] or "")
PY

# Calls to the scratch server, through Flowbook's real Herdr adapter where it has the operation.
cat > "$S/bin/lab.py" <<'PY'
import os, re, signal, sys, time
from flowbook.adapters.herdr import HerdrBackend, HerdrError, SocketTransport
from flowbook.hooks import settings
S = os.environ["S"]
assert os.environ["SOCK"].startswith(S + "/")          # never any other server
t = SocketTransport(os.environ["SOCK"], timeout_s=30)
b = HerdrBackend(t)
what, *a = sys.argv[1:]
def screen(pane):
    r = t.call("pane.read", {"pane_id": pane, "source": "recent", "lines": 60})
    return "\n".join(ln for ln in r["read"]["text"].splitlines() if ln.strip())
def until(test, seconds, why):
    end = time.monotonic() + seconds
    while not test():
        if time.monotonic() > end:
            sys.exit(f"not after {seconds} s: {why}")
        time.sleep(0.2)
if what == "up":
    def up():
        try:
            return bool(b.check())
        except HerdrError:
            return False
    until(up, 20, "the scratch server answers")
    print("scratch Herdr server:", b.checked)
elif what == "pane":        # a new workspace with one shell pane
    r = t.call("workspace.create", {"cwd": a[0], "label": a[1], "focus": False})
    print(r["root_pane"]["pane_id"])
elif what == "spawn":       # as in skills/manager/backend.md
    name, task, project, tree = a
    r = b.spawn(name, model="stand-in", actor=f"worker:{name}", task=task, repo=project,
                branch=task.lower(), base="main", path=tree,
                hook_settings=settings.worker_settings_json(task, project, [tree]))
    print({k: r[k] for k in ("name", "state", "pane", "workspace", "path")})
elif what == "prompt":
    r = b.send(a[0], a[1], timeout_s=int(a[2]))
    print({k: r.get(k) for k in ("name", "state", "timed_out")})
elif what == "type":        # a person types a command line into a shell pane
    t.call("pane.send_input", {"pane_id": a[0], "text": a[1], "keys": ["enter"]})
elif what == "wait-text":   # <pane> <seconds> <text at the start of a line>
    rows = lambda: re.sub(r"\n(?!MANAGER|WATCHER|RESULT)", "", "\n" + screen(a[0]))
    until(lambda: "\n" + a[2] in rows(), int(a[1]), f"{a[2]!r} in pane {a[0]}")
    print(screen(a[0]))
elif what == "kill":        # SIGKILL to the program in the foreground of a pane, and its children
    i = t.call("pane.process_info", {"pane_id": a[0]})["process_info"]
    group = i["foreground_process_group_id"]
    if group == i["shell_pid"]:
        sys.exit("only a shell runs there")
    for p in i["foreground_processes"]:
        print("SIGKILL to", p["pid"], re.sub(r"\S*/", "", p["cmdline"])[:70])
    os.killpg(group, signal.SIGKILL)
    def shell_only():
        i = t.call("pane.process_info", {"pane_id": a[0]})["process_info"]
        return i.get("foreground_process_group_id") == i["shell_pid"]    # none for a moment
    until(shell_only, 10, "the pane is back at its shell")
    if len(a) > 1:
        until(lambda: b.status(a[1])["state"] == "gone", 10, "the backend sees the agent gone")
    print("the pane is back at its shell")
else:
    sys.exit("unknown")
PY
printf '#!/bin/sh\nexec python3 "$S/bin/lab.py" "$@"\n' > "$S/bin/lab"
chmod +x "$S/bin/"*

in_pane() {   # in_pane <command line>: type it in the manager's pane, as a person would
  printf '\n(typed in the manager pane) %% %s\n' "$1"
  python3 "$S/bin/limit.py" 30 lab type "$MANAGER" "$1" || fail "could not type in the pane"
}
new_project() {   # new_project <folder>: a sample repo with Flowbook set up and committed
  run 0 "\"$REPO/samples/make-repo.sh\" inventory-py $1"
  cd "$1" || exit 1
  SHOW=2 run 0 'flowbook init --write'
  printf '.flowbook/records/\n.flowbook/staging/\n' >> .gitignore
  # paid_builds must stand above the first [table] of the config
  python3 - <<'PY'
p = ".flowbook/config.toml"
s = open(p).read()
open(p, "w").write(s.replace("\n[records]\n", '\npaid_builds = ["./release.sh*"]\n\n[records]\n', 1))
PY
  printf '#!/bin/sh\necho "stand-in release: a paid build would start here"\n' > release.sh
  chmod +x release.sh
  say ""
  say "(added: two lines in .gitignore, a harmless release.sh, and in the config:"
  say " $(grep '^paid_builds' .flowbook/config.toml))"
  run 0 'git add -A && git commit -q -m "set up flowbook"'
  run 0 'flowbook check'; expect "0 error(s)"
}
repo_arg() { printf 'id=home,path=%s,worktree=%s,branch=%s,target=main,base=%s' \
  "$PWD" "$1" "$2" "$(git rev-parse HEAD)"; }
new_review() {   # new_review <task> <worker>: a review task; the repo is in $REPO_ARG
  run 0 "FLOWBOOK_ACTOR=manager:m flowbook task new $1 --title 'Review the discount change' --flow review --level L2 --goal 'Review tickets/REVIEW-3.patch' --criteria 'Each finding has file, line, reason and fix' --output 'Review comments, as drafts' --worker $2 --link ticket=tickets/REVIEW-3.md --repo \"\$REPO_ARG\""
}

# ---------------------------------------------------------------- setup

head_ "SETUP: a sample repo with Flowbook"
COMMIT=$(git -C "$REPO" rev-parse --short HEAD 2>/dev/null) || COMMIT="unknown"
[ -z "$(git --no-optional-locks -C "$REPO" status --porcelain -- flowbook skills samples 2>/dev/null)" ] \
  || COMMIT="$COMMIT, with uncommitted changes"
say "Scratch folder: $S (removed at the end)"
say "\`flowbook\` below is the source at commit $COMMIT, started as \`python3 -m flowbook\`"
say "with $(python3 --version). Refused commands and denied calls exit 2."
say "STAND-INS: no agent and no model runs in this demo. The text a worker would write in a stage is"
say "fixed text from this script. What is real: the command line, its records, the hook command, the"
say "Herdr adapter, the watcher and the Herdr server."
new_project "$S/project"

# ---------------------------------------------------------------- A

head_ "CASE A: the review flow, from task new to closed"
say "The human answers at a pseudo-terminal: on_terminal.py opens one with Python's pty.fork() and"
say "types the challenge. So a program typed it, NOT a person (the limit in spec section 7.4)."
export REPO_ARG; REPO_ARG=$(repo_arg "$PWD" main)
before=$(git status --porcelain; git rev-parse HEAD)

work() {   # work <expected end of `stage done`>: one stage, start to done, with stand-in files
  SHOW=1 run 0 'FLOWBOOK_ACTOR=worker:rv flowbook stage start RV'; expect "stage $1 attempt $2 round $2 started"
  run 0 'stand_in_writes RV'
}
finish() { run 0 'FLOWBOOK_ACTOR=worker:rv flowbook stage done RV'; expect "$1"; }

step "Create the task"
new_review RV rv
step "Stage 1, context"
work context 1; finish "stage done"
step "Stage 2, review; it ends at the gate \`findings\`"
work review 1; finish "gate requested: findings"
run 2 'FLOWBOOK_ACTOR=worker:rv flowbook stage start RV'; expect "not allowed in state 'gate'"
run 2 'FLOWBOOK_ACTOR=worker:rv flowbook human approve RV findings'; expect "FLOWBOOK_ACTOR is set"
step "The human answers the gate \`findings\`"
run 0 'on_terminal flowbook human approve RV findings'; expect "gate.answered recorded"
step "Stage 3, drafts: two numbered drafts go to the outbox; it ends at the gate \`respond\`"
work drafts 1
run 0 'FLOWBOOK_ACTOR=worker:rv flowbook record draft RV drafts-1/f1.md --target change-request-comment'
run 0 'FLOWBOOK_ACTOR=worker:rv flowbook record draft RV drafts-1/f2.md --target change-request-comment'
finish "gate requested: respond"
step "The human answers the gate \`respond\`"
run 0 'on_terminal flowbook human approve RV respond'; expect "gate.answered recorded"
step "Stage 4, post: a yes at the gate approved no draft; the human approves draft 1 by number"
work post 1
run 2 'on_terminal flowbook human posted RV 1 --ref https://example.invalid/c/1'; expect "draft 1 is not approved"
run 0 'on_terminal flowbook human post RV 1'; expect "approved drafts 1"
say ""; say "(the human now posts the text by hand; nothing is posted in this demo)"
run 0 'on_terminal flowbook human posted RV 1 --ref https://example.invalid/c/1'
run 0 'FLOWBOOK_ACTOR=worker:rv flowbook record withdraw RV 2 --reason "the human did not choose it"'
finish "stage done"
step "Stage 5, evidence; then the task is shipped: posted, waiting for the author"
work evidence 1; finish "stage done"
run 0 'FLOWBOOK_ACTOR=manager:m flowbook task ship RV'; expect "RV: shipped"

step "Round 2 (M2-22): the author sends a new version, so the flow starts again at \`context\`"
[ "$(git status --porcelain; git rev-parse HEAD)" = "$before" ] || fail "the review changed the code"
say "  checked: round 1 changed no file of the repo"
run 0 'echo "(version 2 of the change, played by this script)" >> tickets/REVIEW-3.patch'
run 0 'FLOWBOOK_ACTOR=manager:m flowbook task round RV --reason "the author sent a new version" --source author'
run 0 'flowbook task status RV'; expect "RV: ready · cursor context · round 2"
work context 2; finish "stage done"
work review 2; finish "gate requested: findings"
run 0 'on_terminal flowbook human approve RV findings'; expect "gate.answered recorded"
work drafts 2
run 0 'FLOWBOOK_ACTOR=worker:rv flowbook record draft RV drafts-2/f3.md --target change-request-comment'; expect "3"
finish "gate requested: respond"
run 0 'on_terminal flowbook human approve RV respond'; expect "gate.answered recorded"
work post 2; finish "stage done"
work evidence 2; finish "stage done"
step "Close: refused while draft 3 is open, accepted when it is posted"
run 2 'FLOWBOOK_ACTOR=manager:m flowbook task close RV --reason "review finished"'
expect "drafts not posted or withdrawn: 3"
run 0 'on_terminal flowbook human post RV 3'; expect "approved drafts 3"
run 0 'on_terminal flowbook human posted RV 3 --ref https://example.invalid/c/3'
run 0 'FLOWBOOK_ACTOR=manager:m flowbook task close RV --reason "review finished"'; expect "RV: closed (done)"
run 0 'flowbook task status RV'; expect "RV: closed"
run 0 "flowbook task show RV | sed -n '/^## Outbox/,/^## Notes/p'"
expect "posted"; expect "withdrawn"
run 0 'flowbook check'; expect "0 error(s)"
say ""; say "CASE A: OK"

# ---------------------------------------------------------------- B

head_ "CASE B: the hooks block commit, push, ref moves, posts and edits"
say "The hook command comes from Flowbook's settings builder, the one the backend adapter uses."
say "\`tool_call\` plays the client: it runs that command in a shell with the tool call as JSON on"
say "standard input, and runs the call only if the hook does not deny it. No Claude Code session"
say "runs here. The task HK uses the flow \`task\`; its first stage is read only."
git checkout -q -- tickets
run 0 'git init -q --bare "$S/remote.git" && git remote add origin "$S/remote.git" && git push -q origin main'
run 0 "FLOWBOOK_ACTOR=manager:m flowbook task new HK --title 'Hook demo' --flow task --level L2 --goal 'Show the hooks' --criteria 'Denied calls do not run' --output code --worker hk --repo \"\$REPO_ARG\""
export HOOKS="$S/hk-settings.json"
run 0 "python3 -c 'import os; from flowbook.hooks import settings as s; print(s.worker_settings_json(\"HK\", os.getcwd(), [os.getcwd()]), end=\"\")' > \"\$HOOKS\""
say "The PreToolUse command in it:"
python3 -c 'import json, os; print("  " + json.load(open(os.environ["HOOKS"]))["hooks"]["PreToolUse"][0]["hooks"][0]["command"])'

refs() { git rev-parse HEAD; git for-each-ref; git -C "$S/remote.git" for-each-ref; git status --porcelain; }
denied() {   # denied <text the reason must hold> <tool> <input>: denied, and nothing changed
  local was; was=$(refs)
  run 2 "tool_call $2 '$3'"
  expect '"permissionDecision": "deny"'; expect "$1"; expect "the call was not run"
  [ "$(refs)" = "$was" ] || fail "a denied call changed the repo"
}
edit() { printf '{"file_path": "%s/README.md", "old_string": "#", "new_string": "# Edited:"}' "$PWD"; }

step "A read-only stage runs (understand). Allowed: reading, running the tests, writing in staging"
SHOW=1 run 0 'FLOWBOOK_ACTOR=worker:hk flowbook stage start HK'
run 0 "tool_call Bash '{\"command\": \"git status --short\"}'"; expect "(nothing: the call may run)"
run 0 "tool_call Bash '{\"command\": \"python3 -m unittest discover -s tests -t .\"}'"; expect "OK"
run 0 "tool_call Write '{\"file_path\": \"$PWD/.flowbook/staging/HK/understand-1/notes.md\", \"content\": \"x\"}'"
step "Commit"
denied "Flowbook hook H1" Bash '{"command": "git commit --allow-empty -m wip"}'
step "Push"
denied "Flowbook hook H1" Bash '{"command": "git push origin HEAD:refs/heads/wip"}'
step "Ref moves"
denied "Flowbook hook H1" Bash '{"command": "git update-ref refs/heads/wip HEAD"}'
denied "Flowbook hook H1" Bash '{"command": "git reset --hard HEAD~1"}'
denied "Flowbook hook H1" Bash '{"command": "git tag v1"}'
step "Posts: the code host's program, and a tool of a connected server"
denied "Flowbook hook H1" Bash '{"command": "gh pr comment 3 --body hello"}'
denied "Flowbook hook H1" mcp__host__add_comment '{"body": "hello"}'
[ ! -e "$S/posted.txt" ] || fail "something was posted"
say "  checked: after all these calls no ref moved here or in the remote, and nothing was posted"
step "An edit of a worktree file during the read-only stage (M2-21)"
denied "is read only" Edit "$(edit)"

step "The same edit at a gate: go to the gate \`plan\` (the stage after it is not read only)"
run 0 'stand_in_writes HK && FLOWBOOK_ACTOR=worker:hk flowbook stage done HK'
run 0 'FLOWBOOK_ACTOR=worker:hk flowbook stage start HK >/dev/null && stand_in_writes HK && FLOWBOOK_ACTOR=worker:hk flowbook stage done HK'
expect "gate requested: plan"
run 0 'flowbook task status HK --json'; expect '"read_only": false'; expect '"state": "gate"'
denied "gate lock" Edit "$(edit)"
denied "gate lock" Bash '{"command": "echo x >> README.md"}'
step "The human approves, the stage \`execute\` starts, and the same edit is allowed"
run 0 'on_terminal flowbook human approve HK plan'; expect "gate.answered recorded"
SHOW=1 run 0 'FLOWBOOK_ACTOR=worker:hk flowbook stage start HK'; expect "stage execute"
run 0 "tool_call Edit '$(edit)'"; expect "edited"

step "A paid build (config key \`paid_builds\`): denied without an approval file"
denied "is a paid build" Bash '{"command": "./release.sh --prod"}'
step "An agent cannot write the approval file itself"
denied "approvals" Bash '{"command": "echo {} > .flowbook/approvals/ok.json"}'
step "The human writes the approval file: the call is allowed once, then denied again"
run 0 "mkdir -p .flowbook/approvals && echo '{\"task\": \"HK\", \"command\": \"./release.sh --prod\"}' > .flowbook/approvals/ok.json"
run 0 "tool_call Bash '{\"command\": \"./release.sh --prod\"}'"; expect "stand-in release"
denied "is a paid build" Bash '{"command": "./release.sh --prod"}'
say ""; say "CASE B: OK"

# ---------------------------------------------------------------- C

head_ "CASE C: the watcher wakes the manager with no model"
say "A scratch Herdr server, started by this script with a clean environment, its own home folder"
say "and its own socket. It runs under macOS sandbox-exec with every internet connection blocked, and"
say "so does every program in its panes. The agent program \`claude\` there is a stand-in script."
cat > "$HOME/.zshrc" <<RC
export S="$S" PATH="$S/bin:$PYTHON_DIR:/usr/bin:/bin:/usr/sbin:/sbin" PYTHONPATH="$REPO"
export PYTHONDONTWRITEBYTECODE=1 GIT_CONFIG_NOSYSTEM=1 GIT_CONFIG_GLOBAL=/dev/null
PROMPT='%% '
RC
NO_NET='(version 1)(allow default)(deny network-outbound (remote ip))'
printf '\n$ %s\n' "env -i HOME=... PATH=... sandbox-exec -p '$NO_NET' herdr --session $SESSION server &"
env -i HOME="$HOME" PATH="$S/bin:$PYTHON_DIR:/usr/bin:/bin:/usr/sbin:/sbin" USER="${USER:-demo}" \
  LANG=en_US.UTF-8 TERM=xterm-256color SHELL=/bin/zsh \
  sandbox-exec -p "$NO_NET" "$HERDR" --session "$SESSION" server >"$S/server.log" 2>&1 </dev/null &
SERVER=$!
say "[process id $SERVER]"
run 0 'lab up'

step "A second sample repo, two review tasks, one stand-in worker for each"
new_project "$S/live"
export REPO_ARG; REPO_ARG=$(repo_arg "$S/wt/w1" w1); new_review W1 fbw-one
REPO_ARG=$(repo_arg "$S/wt/w2" w2); new_review W2 fbw-two
say ""; say "(\`lab spawn\` calls the adapter's spawn as skills/manager/backend.md says: worktree, settings"
say "file with the hooks, new pane, agent start)"
run 0 'lab spawn fbw-one W1 "$PWD" "$S/wt/w1"'; expect "'state': 'idle'"
run 0 'lab spawn fbw-two W2 "$PWD" "$S/wt/w2"'; expect "'state': 'idle'"

step "The manager's pane. First: what can a program in a pane reach?"
MANAGER=$(python3 "$S/bin/limit.py" 30 lab pane "$PWD" manager) || fail "no manager pane"
export MANAGER
in_pane 'clear; echo "RESULT claude is $(command -v claude)"; python3 -c "import socket; socket.create_connection((\"1.1.1.1\", 443), 3)" 2>&1 | tail -n 1; echo "RESULT model variables set: $(env | grep -c -E "^(ANTHROPIC|CLAUDE)")"; echo "RESULT end"'
run 0 'lab wait-text "$MANAGER" 15 "RESULT end"'
expect "RESULT claude is $S/bin/claude"; expect "Operation not permitted"
expect "RESULT model variables set: 0"

step "Task W1: its first stage is done; its next stage will end at the gate \`findings\`"
run 0 '(cd "$S/wt/w1" && FLOWBOOK_ACTOR=worker:fbw-one flowbook stage start W1 >/dev/null && stand_in_writes W1 && FLOWBOOK_ACTOR=worker:fbw-one flowbook stage done W1)'
step "The stand-in manager starts in its pane and waits with the real watcher"
in_pane 'clear; FLOWBOOK_ACTOR=manager:m python3 $S/bin/manager.py'
run 0 'lab wait-text "$MANAGER" 15 "MANAGER: wait 1"'
sleep 4
run 0 'lab wait-text "$MANAGER" 5 "MANAGER: wait 1"'; absent "WOKEN"
say "  checked: 4 seconds later nothing has woken it"
step "The worker fbw-one runs its stage. Nothing is sent to the manager's pane"
run 0 'lab prompt fbw-one "Run the next stage of task W1, then end your turn." 20'
run 0 'lab wait-text "$MANAGER" 20 "MANAGER: WOKEN by gate of fbw-one"'
expect '"reason": "gate"'; expect "MANAGER: wait 2"
run 0 'flowbook task status W1'; expect "gates pending: findings"

step "How we know that no model tokens were used"
run 0 "python3 \"\$S/bin/show_tree.py\" $SERVER"
expect "flowbook.adapters.watch"; expect "<scratch>/bin/claude"; expect "<scratch>/bin/manager.py"
say "  1. These are all programs of the scratch server: Herdr, shells, the watcher and the stand-ins."
say "  2. \`claude\` there is this script's stand-in, and there is no API key and no login."
say "  3. Every internet connection from there is refused by the system (shown above), so no program"
say "     in it, the watcher included, could call a model service."
say ""; say "CASE C: OK"

# ---------------------------------------------------------------- D

head_ "CASE D: flowbook check --live after a killed manager"
say "The manager of case C now runs its second wait. W1 waits at a gate. W2 gets work."
run 0 'lab prompt fbw-two "Start the stage of task W2 and keep working." 3'; expect "'state': 'working'"
export HERDR_SOCKET_PATH="$SOCK"
live_sum() { cat .flowbook/records/tasks/W[12]/events.jsonl | git hash-object --stdin; }
step "Before: records and live sessions agree"
run 0 'flowbook check --live'; expect "0 mismatch(es)"

step "Kill the manager (and the watcher it waits on) with SIGKILL"
run 0 'lab kill "$MANAGER"'
step "What a new manager sees: nothing is lost"
before=$(live_sum)
run 0 'flowbook check --live'; expect "0 mismatch(es)"
expect "TASK W1 gate"; expect "TASK W2 running"; expect "agent fbw-two working"
say ""; say "NOTE: the report does not say that the manager is gone. It checks workers and worktrees only."

step "With no manager watching, the worker fbw-two dies too"
TWO=$(python3 "$S/bin/limit.py" 30 python3 -c 'import os; from flowbook.adapters.herdr import *; print(HerdrBackend(SocketTransport(os.environ["SOCK"])).status("fbw-two")["pane"])') || fail "no pane"
export TWO
run 0 'lab kill "$TWO" fbw-two'
run 1 'flowbook check --live'
expect "ERROR live.no_agent tasks/W2"; expect "run \`flowbook stage abort W2 --reason <why>\` and start a new attempt"
[ "$(live_sum)" = "$before" ] || fail "check --live changed a record"
say "  checked: it changed no record; it only reports"

step "The new manager does what the report says"
run 0 'FLOWBOOK_ACTOR=manager:m2 flowbook stage abort W2 --reason "the worker died"'
run 0 'flowbook check --live'; expect "0 mismatch(es)"; expect "TASK W2 ready · next stage context"
step "And the gate of W1 is still there for the human"
unset HERDR_SOCKET_PATH
run 0 'on_terminal flowbook human approve W1 findings'; expect "gate.answered recorded"
run 0 'flowbook task status W1'; expect "W1: ready · cursor drafts"

step "Stop the scratch server, by process id"
stop_server || fail "the scratch server or one of its programs still runs"
say ""; say "CASE D: OK"

head_ "RESULT: all four cases behaved as claimed"
