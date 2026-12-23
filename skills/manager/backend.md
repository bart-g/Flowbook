# Backend calls: Herdr

How the manager starts, prompts and stops workers on the Herdr backend. `SKILL.md` says when. Fill
in the `<...>` parts and run each block as it is. The calls reach the Herdr server your own pane
runs in. Each prints one result; a `Refused` error says why and what a person can do. Use only these
calls and the watcher, never Herdr's own command line: it has none of the safety checks.

## Start the manager

The human does this, in the project's main checkout. `<prefix>` is the workers' name prefix, the same
as the watcher's. The settings add a guard: it stops you once if you end a turn while a task runs and
no watcher does.

```sh
s="$(python3 -m flowbook.hooks.settings manager --project <checkout> --prefix <prefix>)" \
  && FLOWBOOK_ACTOR=manager:<name> claude --settings "$s"
```

## Start a worker

`<worker-skill-folder>` is the absolute path of `../worker` next to this folder. `<model>` is the
one the human named, else `sonnet`.

```sh
python3 - <<'EOF'
import os, tempfile
from flowbook.adapters.herdr import HerdrBackend
from flowbook.hooks import settings
hooks = os.path.join(tempfile.mkdtemp(prefix="flowbook-"), "worker.json")
with open(hooks, "w") as f:
    f.write(settings.worker_settings_json("<task>", "<checkout>", ["<worktree>"], settings_file=hooks))
print(HerdrBackend().spawn("<worker>", model="<model>", actor="worker:<worker>",
    repo="<checkout>", branch="<branch>", base="<target>", path="<worktree>",
    args=["--settings", hooks, "--add-dir", "<worker-skill-folder>"]))
EOF
```

This makes the worktree and the branch, and starts the worker with Flowbook's hooks. Put the
`workspace` and `pane` it prints into the note. To start a new worker in a worktree that exists,
replace `repo`, `branch` and `base` with `workspace="<that workspace>"`.

- `trust_dialog`: the worker waits at Claude's folder-trust question. Only the human answers it, in
  the workspace the refusal names. Note that workspace. After the answer the worker is idle: do not
  start it again, send it the first message.
- `name_in_use`: it already runs. Prompt it.

## Prompt a worker

```sh
python3 -c 'import sys; from flowbook.adapters.herdr import HerdrBackend
print(HerdrBackend().send("<worker>", sys.stdin.read(), timeout_s=5))' <<'EOF'
<message>
EOF
```

`timed_out: True` with `state: working` is the normal result: the worker is busy. Now wait with the
watcher. `busy` or `dialog` means nothing was sent. The messages:

- First: "Read `<worker-skill-folder>/SKILL.md` and follow it. You are the worker for task
  `<task>`. Run its current stage, then end your turn."
- Next stage: "Run the next stage of task `<task>`, then end your turn."
- Turn ended, stage still `running`: "Task `<task>` is still running. Finish the stage as your skill
  says, then end your turn."

## Relay the human's words

```sh
python3 -c 'import sys; from flowbook.adapters.herdr import HerdrBackend
print(HerdrBackend().steer("<worker>", sys.stdin.read(), "<worktree>", "<task>", timeout_s=5))' <<'EOF'
USER: <words>
EOF
```

It writes a numbered message and rings the worker. With `rung: False` the message is kept but the
worker was busy: after its turn ends, prompt it to read the `path` that was printed.

## Look at a worker's screen

```sh
python3 -c 'from flowbook.adapters.herdr import HerdrBackend
print(HerdrBackend().read("<worker>")["text"])'
```

## Stop a worker

Only after its turn has ended. The worktree and the branch stay.

```sh
python3 -c 'from flowbook.adapters.herdr import HerdrBackend
print(HerdrBackend().stop("<worker>"))'
```
