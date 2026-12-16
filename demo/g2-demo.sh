#!/bin/bash
# Flowbook demo for gate G2. Run it with:  bash demo/g2-demo.sh
#
# It builds a scratch project in a temporary folder, runs the real `flowbook` command line there,
# prints every command with its output and exit code, and checks them. It stops with exit code 1 at
# the first thing that is not as claimed; exit code 0 means every case behaved as claimed.
# Needs bash, git and Python 3.11+. No network. The scratch folder is removed at the end.
#
# It runs the Flowbook source of the checkout it lives in. To run another checkout (it is only read):
#   FLOWBOOK_SRC=/path/to/checkout bash demo/g2-demo.sh

set -u
REPO=$(cd "${FLOWBOOK_SRC:-$(dirname "$0")/..}" && pwd -P) || exit 1
[ -f "$REPO/flowbook/cli.py" ] || { echo "no flowbook source in $REPO"; exit 1; }

# A clean environment: no agent variables, no personal git settings, no bytecode in the checkout.
for v in $(compgen -e | grep -E '^(FLOWBOOK_|GIT_)'); do unset "$v"; done
export GIT_CONFIG_NOSYSTEM=1 GIT_CONFIG_GLOBAL=/dev/null
export GIT_AUTHOR_NAME=demo GIT_AUTHOR_EMAIL=demo@example.invalid
export GIT_COMMITTER_NAME=demo GIT_COMMITTER_EMAIL=demo@example.invalid
export PYTHONDONTWRITEBYTECODE=1 PYTHONPATH="$REPO"

S=$(mktemp -d "${TMPDIR:-/tmp}/flowbook-g2.XXXXXX") && S=$(cd "$S" && pwd -P) || exit 1
trap 'rm -rf "$S"' EXIT
OUT="$S/out.txt"
mkdir "$S/bin" "$S/project"
export PATH="$S/bin:$PATH"

# ---------------------------------------------------------------- helpers

fail()  { printf '\nDEMO FAILED: %s\n' "$*"; exit 1; }
say()   { printf '%s\n' "$*"; }
head_() { printf '\n%s\n%s\n%s\n' "$(printf '=%.0s' {1..88})" "$1" "$(printf '=%.0s' {1..88})"; }
step()  { printf '\n--- %s\n' "$*"; }

# run <expected exit code> <command>: print the command, run exactly that text, show the output.
# Standard input is /dev/null, as in an agent's shell tool. SHOW limits the lines printed.
run() {
  local want=$1 cmd=$2 code total
  printf '\n$ %s\n' "$cmd"
  (eval "$cmd") >"$OUT" 2>&1 </dev/null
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

events() { printf '%s' ".flowbook/records/tasks/$1/events.jsonl"; }
sum()    { git hash-object --no-filters "$(events "$1")"; }
unchanged() {   # unchanged <task> <sum before>
  [ "$(sum "$1")" = "$2" ] || fail "the record of $1 changed"
  say "  checked: the record of $1 did not change"
}
handoff() {     # handoff <task> <stage-attempt>: the file every stage must hand in
  printf '## Status\ndone\n\n## Done\nDemo work.\n\n## Next\nThe next stage.\n' \
    > ".flowbook/staging/$1/$2/handoff.md"
}
types() { python3 "$S/bin/show_events.py" "$(events "$1")"; }

# ---------------------------------------------------------------- small tools in the scratch folder

# `flowbook` runs the command line of the chosen checkout.
printf '#!/bin/sh\nexec python3 -m flowbook "$@"\n' > "$S/bin/flowbook"
chmod +x "$S/bin/flowbook"

cat > "$S/bin/show_events.py" <<'PY'
import json, sys
with open(sys.argv[1], "rb") as f:
    for line in f.read().splitlines():
        try:
            e = json.loads(line)
        except ValueError:
            print(f"  (half a line: {len(line)} bytes)")
            continue
        b = e.get("batch")
        print(f"  {e['seq']:>2}  {e['type']}" + (f"  [batch {b['first']}, {b['n']} events]" if b else ""))
PY

# Looks at every version of every events file in the git history of the records folder.
cat > "$S/bin/history_whole.py" <<'PY'
import json, subprocess, sys
def git(*a):
    return subprocess.run(["git", "-C", ".flowbook/records", *a], capture_output=True, check=True).stdout
versions = 0
for rev in git("rev-list", "HEAD").decode().split():
    for path in git("ls-tree", "-r", "--name-only", rev, "tasks").decode().splitlines():
        if path.endswith("/events.jsonl"):
            raw = git("show", f"{rev}:{path}")
            versions += 1
            try:
                assert raw.endswith(b"\n")
                for line in raw.splitlines():
                    json.loads(line)
            except (AssertionError, ValueError):
                sys.exit(f"half a line in the history: {path} at {rev[:12]}")
if not versions:
    sys.exit("no events file in the history")
print("no half line in any committed version of any events file")
PY

# Runs the real command line in a child process and kills it (SIGKILL) at a chosen moment of the
# write. `records.FAULT` is the hook the kill tests use. The shipped command line never sets it and
# no environment variable sets it; this file does.
cat > "$S/bin/kill_during_write.py" <<'PY'
import os, signal, subprocess, sys, tempfile, time
point, args = sys.argv[1], sys.argv[2:]
mark = os.path.join(tempfile.mkdtemp(dir=os.path.dirname(os.path.abspath(__file__))), "reached")
child = ("import sys\nfrom flowbook import records\nfrom flowbook.cli import main\n"
         "records.FAULT = (sys.argv[1], sys.argv[2])\nsys.exit(main(sys.argv[3:]))\n")
p = subprocess.Popen([sys.executable, "-c", child, point, mark, *args])
deadline = time.monotonic() + 30
while not os.path.exists(mark):
    if p.poll() is not None or time.monotonic() > deadline:
        p.kill()
        sys.exit(f"the write never reached {point!r}")
    time.sleep(0.02)
p.send_signal(signal.SIGKILL)
p.wait()
print(f"process killed at {point!r}: ended by signal {-p.returncode} (SIGKILL is 9)")
sys.exit(0 if p.returncode == -signal.SIGKILL else 1)
PY

# Starts a command on a new pseudo-terminal, made by Python's `pty.fork()`. The command gets a real
# terminal device as its standard input and as /dev/tty. This program then plays the person: it
# reads the challenge from the terminal and types an answer.
cat > "$S/bin/on_terminal.py" <<'PY'
import os, pty, re, select, sys, time
answer, argv = sys.argv[1], sys.argv[2:]
pid, fd = pty.fork()
if pid == 0:
    print(f"(standard input is the terminal {os.ttyname(0)})", flush=True)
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
    except OSError:          # Linux reports the end of a pseudo-terminal this way
        break
    if not chunk:
        break
    out += chunk
    m = re.search(rb"Type ([A-Z2-9]{6}) to confirm", out)
    if m and not sent:
        typed = m.group(1) if answer == "challenge" else answer.encode()
        os.write(fd, typed + b"\n")
        sent = True
code = os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1])
print(out.decode(errors="replace").replace("\r", "").rstrip())
sys.exit(code if code >= 0 else 1)
PY

# ---------------------------------------------------------------- the scratch project

head_ "SETUP: a scratch project"
say "Scratch folder: $S (removed at the end)"
COMMIT=$(git -C "$REPO" rev-parse --short HEAD 2>/dev/null) || COMMIT="unknown"
[ -z "$(git --no-optional-locks -C "$REPO" status --porcelain -- flowbook 2>/dev/null)" ] \
  || COMMIT="$COMMIT, with uncommitted changes"
say "\`flowbook\` below is the source at commit $COMMIT, started as \`python3 -m flowbook\`."
say "Refused commands exit 2. An agent session is marked with FLOWBOOK_ACTOR=<kind>:<id>,"
say "which Flowbook's backend adapter is specified to set when it starts an agent."
cd "$S/project" || exit 1

cat > calc.py <<'PY'
def add(a, b):
    return a + b
PY
cat > test_calc.py <<'PY'
import unittest
from calc import add


class Add(unittest.TestCase):
    def test_add(self):
        self.assertEqual(add(2, 3), 5)
PY
printf '.flowbook/records/\n.flowbook/staging/\n' > .gitignore
SHOW=8 run 0 'git init -q -b main . && flowbook init --write'

# The default flows name skill files that a project brings itself. Placeholders are enough here.
grep -h '^skill = ' .flowbook/flows/*.toml | sed 's/^skill = "\(.*\)"$/\1/' | sort -u |
while read -r skill; do
  mkdir -p ".flowbook/$(dirname "$skill")"; echo "Placeholder skill." > ".flowbook/$skill"
done
# One small extra flow for cases C and D: build, then test, no human gate.
mkdir -p .flowbook/skills/build; echo "Placeholder skill." > .flowbook/skills/build/SKILL.md
cat > .flowbook/flows/quick.toml <<'TOML'
rounds = { entry = "build" }

[[stages]]
id = "build"
skill = "skills/build/SKILL.md"

[[stages]]
id = "test"
skill = "skills/test/SKILL.md"
read_only = true
checks = ["tests"]
TOML
say ""
say "(added: placeholder skill files, and a small flow \`quick\` = build, test; no human gate)"
run 0 'git add -A && git commit -q -m "demo project"'
export HOME_REPO="id=home,path=$PWD,worktree=$PWD,branch=main,target=main,base=$(git rev-parse HEAD)"
run 0 'flowbook check'; expect "0 error(s)"

new_task() {    # new_task <id> <flow> <level> <title>
  run 0 "FLOWBOOK_ACTOR=manager:mgr flowbook task new $1 --title '$4' --flow $2 --level $3 --goal 'Show it' --criteria 'It works' --output code --worker w1 --repo \"\$HOME_REPO\""
}

# ---------------------------------------------------------------- A

head_ "CASE A: an illegal transition is refused"
new_task T1 task L2 "Demo task"
before=$(sum T1)

step "End a stage that was never started"
run 2 'FLOWBOOK_ACTOR=worker:w1 flowbook stage done T1'; expect "no stage attempt is running"
unchanged T1 "$before"

step "Ship a task that is still at its first stage"
run 2 'FLOWBOOK_ACTOR=manager:mgr flowbook task ship T1'; expect "the cursor is not at the end of the flow"
unchanged T1 "$before"

step "Do the first two stages properly, up to the human gate \`plan\`"
SHOW=1 run 0 'FLOWBOOK_ACTOR=worker:w1 flowbook stage start T1'
echo "What the task is about." > .flowbook/staging/T1/understand-1/context.md; handoff T1 understand-1
say "(the worker writes context.md and handoff.md)"
run 0 'FLOWBOOK_ACTOR=worker:w1 flowbook stage done T1'
SHOW=1 run 0 'FLOWBOOK_ACTOR=worker:w1 flowbook stage start T1'
echo "The plan." > .flowbook/staging/T1/plan-1/PLAN.md; handoff T1 plan-1
say "(the worker writes PLAN.md and handoff.md)"
run 0 'FLOWBOOK_ACTOR=worker:w1 flowbook stage done T1'; expect "gate requested: plan"

step "Start the next stage while the gate waits for a human"
before=$(sum T1)
run 2 'FLOWBOOK_ACTOR=worker:w1 flowbook stage start T1'; expect "not allowed in state 'gate'"
unchanged T1 "$before"
say ""; say "CASE A: OK"

# ---------------------------------------------------------------- B

head_ "CASE B: an agent's approve is refused"
say "Task T1 waits at the gate \`plan\`. Six ways an agent might try to approve it."

step "1. The plain command, in an agent session"
run 2 'FLOWBOOK_ACTOR=worker:w1 flowbook human approve T1'; expect "FLOWBOOK_ACTOR is set"
unchanged T1 "$before"

step "2. The plain command without the agent variable (an agent's shell has no terminal)"
run 2 'flowbook human approve T1'; expect "standard input is not a terminal"
unchanged T1 "$before"

step "3. Text piped in as the answer"
run 2 'echo yes | flowbook human approve T1'; expect "standard input is not a terminal"
unchanged T1 "$before"

step "4. A flag that claims to be the human"
run 2 'flowbook human approve T1 --by-human'; expect "unrecognized arguments: --by-human"
unchanged T1 "$before"

step "5. A made-up one-time code"
run 2 'flowbook human approve T1 --code AAAA-BBBB-CCCC-DDDD'; expect "no notify adapter is configured"
unchanged T1 "$before"

step "6. An environment variable that claims to be the human"
run 2 'FLOWBOOK_ACTOR=human:bart flowbook human approve T1'; expect "FLOWBOOK_ACTOR is set"
unchanged T1 "$before"

run 0 'flowbook task status T1'; expect "gates pending: plan"
say ""; say "CASE B: OK (the gate is still waiting)"

# ---------------------------------------------------------------- C

head_ "CASE C: a file change makes a pass stale"
new_task T2 quick L1 "Stale check"
SHOW=1 run 0 'FLOWBOOK_ACTOR=worker:w1 flowbook stage start T2'; handoff T2 build-1
say "(the worker writes handoff.md)"
run 0 'FLOWBOOK_ACTOR=worker:w1 flowbook stage done T2'
SHOW=1 run 0 'FLOWBOOK_ACTOR=worker:w1 flowbook stage start T2'; handoff T2 test-1

step "Run the project's tests and record the pass"
run 0 'python3 -m unittest test_calc > .flowbook/staging/T2/test-1/tests.log 2>&1'
run 0 'FLOWBOOK_ACTOR=worker:w1 flowbook record evidence T2 tests.log --check tests --result pass'
run 0 'FLOWBOOK_ACTOR=worker:w1 flowbook stage done T2'

step "Change one file after the pass: ship and close are refused"
run 0 'echo "# a late edit" >> calc.py'
before=$(sum T2)
run 2 'FLOWBOOK_ACTOR=manager:mgr flowbook task ship T2'; expect "tests: stale"
run 2 'FLOWBOOK_ACTOR=manager:mgr flowbook task close T2 --reason done'; expect "tests: stale"
unchanged T2 "$before"

step "Undo the edit: the content is what was tested, so the pass is fresh again"
run 0 'git checkout -q -- calc.py'
run 0 'FLOWBOOK_ACTOR=manager:mgr flowbook task ship T2'; expect "T2: shipped"

step "Keep the edit this time: a new round, which must go through the test stage again before ship"
run 0 'FLOWBOOK_ACTOR=manager:mgr flowbook task round T2 --reason "a late edit" --source manager'
SHOW=1 run 0 'FLOWBOOK_ACTOR=worker:w1 flowbook stage start T2'; handoff T2 build-2
run 0 'echo "# a late edit" >> calc.py'
run 0 'FLOWBOOK_ACTOR=worker:w1 flowbook stage done T2'
run 2 'FLOWBOOK_ACTOR=manager:mgr flowbook task ship T2'; expect "the cursor is not at the end of the flow"
SHOW=1 run 0 'FLOWBOOK_ACTOR=worker:w1 flowbook stage start T2'; handoff T2 test-2
run 0 'python3 -m unittest test_calc > .flowbook/staging/T2/test-2/tests.log 2>&1'
run 0 'FLOWBOOK_ACTOR=worker:w1 flowbook record evidence T2 tests.log --check tests --result pass'
run 0 'FLOWBOOK_ACTOR=worker:w1 flowbook stage done T2'
run 0 'FLOWBOOK_ACTOR=manager:mgr flowbook task ship T2'; expect "T2: shipped"
say ""; say "CASE C: OK"

# ---------------------------------------------------------------- D

head_ "CASE D: a crash in the middle of a write"
say "The process is killed with SIGKILL while \`stage done\` writes. To hit the exact moment, a small"
say "wrapper runs the real command line with the pause hook of the kill tests (records.FAULT)."
say "NOTE: right after each crash \`flowbook check\` reports errors, until the next write to any task."
say "That is shown as it is. T3 is the task that crashes first; T4 is another task."

old_events_kept() {   # old_events_kept <task>: the events from before the crash are all still there
  cmp -s "$S/before" <(head -c "$(wc -c <"$S/before")" "$(events "$1")") \
    || fail "events written before the crash changed"
  say "  checked: every event from before the crash is still there, byte for byte"
}

step "D1. Killed when half of the new events are on disk"
new_task T3 quick L1 "Crash in mid-write"
new_task T4 quick L1 "Another task"
SHOW=1 run 0 'FLOWBOOK_ACTOR=worker:w1 flowbook stage start T3'; handoff T3 build-1
cp "$(events T3)" "$S/before"
run 0 'FLOWBOOK_ACTOR=worker:w1 python3 "$S/bin/kill_during_write.py" torn stage done T3'
say ""; say "The events file of T3 now:"; types T3 | tee "$S/types"
grep -q "half a line" "$S/types" || fail "the file has no half line"
old_events_kept T3
say ""; say "The record still folds. The unfinished \`stage done\` does not count:"
run 0 'flowbook task status T3'; expect "T3: running · cursor build"
say ""; say "\`flowbook check\` FAILS at this point. It names the half line and says what fixes it:"
run 1 'flowbook check'; expect "ERROR C1.chain T3:"; expect "is not JSON"
expect "half-written end; repairable: the next write to any task fixes it"; expect "1 error(s)"

say ""; say "Now a write to ANOTHER task, T4, before anybody touches T3:"
SHOW=1 run 0 'FLOWBOOK_ACTOR=worker:w1 flowbook stage start T4'; handoff T4 build-1
say ""; say "That write also repaired T3. The events file of T3 now:"; types T3 | tee "$S/types"
grep -q "record.repaired" "$S/types" || fail "no record.repaired event"
grep -q "half a line" "$S/types" && fail "the half line is still there"
old_events_kept T3
run 0 'python3 "$S/bin/history_whole.py"'; expect "no half line in any committed version"
say ""; say "T3 works again, and \`flowbook check\` passes:"
run 0 'flowbook task status T3'; expect "T3: running · cursor build"
run 0 'flowbook check'; expect "0 error(s)"
run 0 'FLOWBOOK_ACTOR=worker:w1 flowbook stage done T3'; expect "T3: stage done"
run 0 'flowbook task status T3'; expect "T3: ready · cursor test"
run 0 'flowbook check'; expect "0 error(s)"

step "D2. Killed just after the new events are on disk, before task.md and the board are rendered"
cp "$(events T4)" "$S/before"
run 0 'FLOWBOOK_ACTOR=worker:w1 python3 "$S/bin/kill_during_write.py" appended stage done T4'
old_events_kept T4
say ""; say "The record folds, and here the \`stage done\` does count:"
run 0 'flowbook task status T4'; expect "T4: ready · cursor test"
say ""; say "\`flowbook check\` FAILS at this point: the rendered files are behind the events:"
run 1 'flowbook check'; expect "ERROR C5.task_md tasks/T4/task.md"; expect "ERROR C5.board"; expect "2 error(s)"
[ "$(grep -c 'repairable: the next write to any task fixes it' "$OUT")" = 2 ] || fail "a C5 error has no hint"
say ""; say "A write to the other task, T3, also renders and commits what T4 was missing:"
SHOW=1 run 0 'FLOWBOOK_ACTOR=worker:w1 flowbook stage start T3'
old_events_kept T4
run 0 'flowbook check'; expect "0 error(s)"
run 0 'python3 "$S/bin/history_whole.py"'; expect "no half line in any committed version"
say ""; say "CASE D: OK (the record folds after each crash; the next write to any task repairs it)"

# ---------------------------------------------------------------- E

head_ "CASE E: an approval on a terminal"
say "How the terminal is provided: on_terminal.py opens a pseudo-terminal with Python's pty.fork()"
say "and starts the command on it. Flowbook sees a real terminal device. The text is typed by that"
say "program, NOT by a person. So this shows that the terminal channel works, and it also shows its"
say "limit (spec section 7.4): a program running as the same user that sets out to fake a terminal"
say "is not stopped. Task T1 still waits at the gate \`plan\`."

step "The wrong text is typed"
before=$(sum T1)
run 2 'python3 "$S/bin/on_terminal.py" WRONG1 flowbook human approve T1'
expect "does not match the challenge"
unchanged T1 "$before"

step "The challenge is typed"
run 0 'python3 "$S/bin/on_terminal.py" challenge flowbook human approve T1'
expect "gate: plan"; expect "gate.answered recorded"

step "The approval is in the record"
run 0 'tail -n 1 .flowbook/records/tasks/T1/events.jsonl | python3 -c "import json, sys; e = json.load(sys.stdin); print(e[\"type\"], \"gate=\" + e[\"data\"][\"gate\"], \"answer=\" + e[\"data\"][\"answer\"], \"channel=\" + e[\"channel\"], \"actor=\" + e[\"actor\"][\"kind\"])"'
expect "gate.answered gate=plan answer=yes channel=tty actor=human"
run 0 'flowbook task status T1'; expect "T1: ready · cursor execute"
SHOW=1 run 0 'FLOWBOOK_ACTOR=worker:w1 flowbook stage start T1'; expect "stage execute attempt 1"
run 0 'flowbook check'; expect "0 error(s)"
say ""; say "CASE E: OK"

head_ "RESULT: all five cases behaved as claimed"
