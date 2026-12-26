# Flowbook hooks for Claude Code (T16)

**These hooks are a guard against mistakes and plain attempts. They are not a barrier against an
agent that works to get around them** (decision M2-9). They read the text of each tool call
before it runs, and text can always be written in a way a reader misses. What they miss is listed
in "What these hooks do not stop". A real barrier needs the operating system: see "Backstops".

The Claude adapter's enforcement hooks. Code: `flowbook/hooks/`. Tests: `tests/test_hooks_*.py`.
Spec: §2.2 (records writes), §6.4 (authority), §7.4 (threat model), §8.8 (gate lock), §11.2
(`human`, decisions M2-1 and M2-9). H2: decision M2-6.

## Design rules

1. **Fail closed.** Any error, bad input, import failure, more than 4 MB to read, or a run past
   20 seconds (a timer covers the reading and the rules; Claude Code's hook timeout is 30) is a
   deny. So is anything the reader cannot pin down:
   - a program name that is built at run time or oddly spelled: a variable, a substitution,
     `$'..'`, `$".."`, a glob, braces, zsh's `=cmd`, `time` with options;
   - a git argument, `--code` or `flowbook` verb built at run time;
   - a command substitution inside an unquoted heredoc body, arithmetic or `${x:-...}`;
   - `eval` or `trap` of built text, `source` of a file that cannot be read, an alias definition,
     code piped into a shell or interpreter, quotes or brackets that do not balance;
   - a write whose target is a variable or follows an unknown `cd`;
   - inline interpreter code that starts a process, uses the network or names a protected place.

   Each deny says the plain form to use instead.
2. **The worker's project files do not decide.** Authority, the records and staging folders, the
   paid-build patterns and the approvals folder are hook arguments written into the per-worker
   settings at spawn. The hook never reads `.flowbook/config.toml`.
3. **Protected places** (read yes, write no):
   - the project's `.flowbook` folder except the staging folder (config, flows, records,
     approvals); any `.git` folder; any `.claude/settings*.json`;
   - the Flowbook programs, the worker's settings file, the Python that runs the hook with its
     standard library, and Python's package folders;
   - in the home folder: `~/.claude`, `~/.claude.json`, `~/.gitconfig`, `~/.config/git`, `~/.ssh`,
     `~/Library/LaunchAgents`, and the zsh and bash startup files (`.zshenv`, `.zshrc`,
     `.zprofile`, `.zlogin`, `.zlogout`, `.bashrc`, `.bash_profile`, `.bash_login`,
     `.bash_logout`, `.profile`).

   Paths are compared after resolving links, folded to lower case on macOS, and by inode. Every
   tool that takes a path is checked, whatever the field is called. `crontab`, `at`, `batch` and
   `launchctl` are denied, except to list: they run a command later, where no hook sees it.
4. **Git is an allow-list**: subcommands, options per subcommand, `-c` keys and environment
   variables. Commit, push and ref moves pass only when authority allows, and never with options
   that run a program (`--exec`, `--upload-pack`, `--template`, `--output`, `-O`, ...). `-C`,
   `--git-dir` and `--work-tree` must stay inside the worker's worktrees or the main checkout.
5. **`human`**: only `flowbook human ... --code <code>` with the verb and one code as plain words
   passes (M2-1); help passes; every other form is denied, `python -m flowbook` included.
6. **Commands that take file names from a patch, an archive or a folder** are judged by the folder
   they fill, because the hook does not read the patch or archive. `tar -x`, `unzip`, `patch`,
   `cp -R <folder>/.`, `rsync`, `ditto`, `7z x`, `unar` and `python3 -m zipfile|tarfile -e` are
   denied when that folder holds a protected place. A repo's top folder always does (`.git`).
   They pass into a folder that holds none (`tar -xf a.tar -C vendor`). `git apply` is judged by
   the folder it runs in: it passes in a linked worktree, because git never writes `.git`, and is
   denied at the top of the main checkout. `cpio -i`, `pax -r`, `tar -P` and `unzip -:` are always
   denied: they can write to absolute paths. Renaming or linking a folder that holds a protected
   place is denied.

## The hooks

| Hook | Denies | Allows (nearest normal work) |
|---|---|---|
| H1 git | commit, push, every ref move, git config and remote writes, any subcommand or option not on the list, `GIT_*` and program-running variables (`PAGER`, `EDITOR`, `PYTHONPATH`, ...) | status, diff, log, show, grep, blame, add, rm, mv, restore, apply (see rule 6), clean (not `-x`), fetch (no tags, no refspec), checkout and switch without creating a branch, list forms of branch/tag/stash/worktree/remote/config, `reset -- <paths>`, `--help` |
| H1 posts | `gh`/`glab` writes, `gh api` with a body or write method, HTTP writes (`curl -d/-F/-T/-K/--json/-X POST`, `wget --post-*`, `http POST`), `git send-email`, MCP tools with any write word in the action name or no read prefix; change requests under `open_change_request` | `gh pr view/list/diff/checks`, `gh api` GET, `curl` GET, MCP `get_*`, `list_*`, `*_read` with no write word, `flowbook record draft` |
| H2 paid builds | a command that matches a paid-build pattern, unless authority is `agent` or a valid approval file exists | every other command; with no patterns, H2 does nothing |
| H3 gate lock | while the task is `gate`, `shipped` or `closed`: any tool write inside the task's worktrees and every shell command that is not read-only | reads, `flowbook`, the staging folder, paths outside the worktrees |
| H3 read only | while the stage is read only (`task status --json` says `read_only`, decision M2-21): the edit tools on files in the task's worktrees | reads, every shell command the other rules allow, the staging folder, paths outside the worktrees |
| H4 | ending a turn without a line that starts with `STATUS:` (once; then a message) | a turn that ends with the report |
| `human` | see design rule 5 | `flowbook human ... --code <code>`, help, every other verb |
| Protected paths | see design rule 3 | reads of them; `flowbook` writing records |

### H2: approving a paid build (decision M2-6)

The project's paid-build patterns are the list `paid_builds` in `.flowbook/config.toml` (spec 6.5,
decision M2-15), above the first `[table]`. A pattern has at most 1,000 bytes, and the whole list
at most 8,192 as it stands in the hook command: a command that is too long cannot start, and then
denies nothing. More is a config error.

When a worker is started, the settings builder writes one `--paid-build '<pattern>'` for each
pattern in the project config **and** in the config the task is pinned to. So a pattern taken out of
the config still holds for an open task until a human runs `migrate`; a pattern added to the config
holds for every worker started after that. If the task's record or its pinned config cannot be read,
no settings are built. A worker that already runs keeps its list until it is started again.

To approve one run, the human writes a file in `<project>/.flowbook/approvals/` (the hook
denies agent writes there), for example `approve-1.json`:

```json
{"task": "T7", "command": "make deploy ENV=staging"}
```

A pattern is a program and the words that make it a paid build. These do not matter: the path in
front of the program, other options (`make -C . deploy`), `NAME=value` words, the order, letter
case, and a shell in front (`bash ./deploy.sh`). When the program fits and its other arguments
cannot be read (a variable, a glob, `xargs`), the call is denied. List every command that starts
the build, other targets and package scripts included (`make all`, `npm run ship`): the hook does
not read Makefiles or `package.json`.

The file must name the worker's task and the exact command text. It is valid for 30
minutes from when it was written, and the hook deletes it when it lets the run through. H2 runs after every other
rule, so an approval is not used up by a call that another rule denies. The deny message shows
the file to write.

## How a worker gets the hooks

Per worker, never through `~/.claude`, never through Herdr's Claude integration (G1 decision 9).
Decision M2-10: the backend adapter gets **one dedicated input for hook settings**. It accepts
only what the builder below made, and writes it to a settings file itself (decision M2-14: Herdr
types the start command into the pane, and macOS cuts a typed line at 1,024 bytes, so inline
settings never reached Claude; HSI live check). The Herdr adapter does this with
`spawn(..., task=<id>, hook_settings=<text>)`, both required; the check is `check_hook_settings`
in `flowbook/adapters/guards.py` (task HSI). `--settings` is no longer a native arg there. The
check rebuilds the text with the Python that runs Flowbook and with authority, records and staging
read from the project config, and refuses any difference. `--task`, `--project` (`repo`, or the
worktree's main checkout) and `--worktree` must be the worker's; `--approvals` is absent or the project's own folder.
The `--paid-build` values must equal `settings.config_paid_builds(project, task)`: the project
config's `paid_builds` and the task's pinned config's, in that order (decision M2-15, task PBK). A
caller can neither add nor drop a pattern; the manager does not pass them.

The settings file (`flowbook/adapters/hook_file.py`):

- **Where:** `<records>/usage/settings/<agent name>-<tag>.json`, a new file for every start
  (`<tag>`: 8 random hex digits), so two starts of one name never share or replace a file. The
  records folder is protected (rule 3), and the hook command names the file with
  `--settings-file`, which protects it on its own too. `usage/` is in the records repo's
  `.gitignore`, so it is never committed. The records folder must exist (`flowbook init` makes
  it, with its repo); the adapter makes only `usage/` and `usage/settings/`, and refuses when
  either is a link or not a folder.
- **What:** the builder's text, rebuilt by the adapter with `settings_file=<that file>`, never the
  caller's object. Created exclusively (no link followed, no file replaced), mode 0600, in a
  folder of mode 0700. A write error is refused with code `hook_file`.
- **When:** after every check and the name check, right before `agent.start`. It is never read
  back and never taken from a caller: `spawn` takes no settings path.
- **Afterwards:** if the start fails, the file is removed. After a good start, the older files of
  that name are removed; so a stopped worker's file stays, as a record of what it ran with, until
  the next good start of that name. A crash between the write and the start can leave one file;
  the next good start of that name removes it. A trust refusal keeps the file: the agent runs and
  waits for the human.
- **Project:** `--project` must be `repo` when `spawn` gets one; without `repo` (a start in an
  existing workspace) it must be the main checkout of the git repo that holds the worktree.
- **Start line:** `claude --model <m> --settings <file> <args>`. The adapter refuses
  (`line_too_long`) a line over 768 bytes, quoted as a shell would get it: 1,024 less a margin.

### What the builder returns

```python
from flowbook.hooks import settings
text = settings.worker_settings_json(
    task="<id>", project="<main checkout>", worktrees=["<home worktree>", ...],
    python="<python 3.11+>",            # default: the running one
    paid_builds=[...])                  # optional: more patterns than the configs list
```

`text` is one JSON object, indented by 2, with a newline at the end. (`worker_settings(...)`
returns the same as a dict.) Use absolute paths for `project`, `worktrees` and `python`. Authority,
the records and staging folders and the paid-build patterns are read from the project config here,
at spawn, on the manager's side. The patterns of `settings.config_paid_builds(project, task)` (the
project config's, then those only the task's pinned config has) are always in, first, each once; a
caller can only add. Without a valid config, or when the pinned one cannot be read, the builder
raises `ConfigError`; for a hook command over 64 KiB it raises `ValueError`. The object has this exact shape and no other key (T29 added `statusLine` and the five usage hooks;
`usage=False` gives the T16 shape, `PreToolUse` and `Stop` only):

```json
{"hooks": {
  "PreToolUse": [{"matcher": "*", "hooks": [
    {"type": "command", "timeout": 30, "command": "<PRE>"}]}],
  "SessionStart":     [{"hooks": [{"type": "command", "timeout": 10, "command": "<USAGE session-start>"}]}],
  "PreCompact":       [{"hooks": [{"type": "command", "timeout": 10, "command": "<USAGE pre-compact>"}]}],
  "UserPromptSubmit": [{"hooks": [{"type": "command", "timeout": 10, "command": "<USAGE prompt>"}]}],
  "StopFailure":      [{"hooks": [{"type": "command", "timeout": 10, "command": "<USAGE stop-failure>"}]}],
  "SessionEnd":       [{"hooks": [{"type": "command", "timeout": 10, "command": "<USAGE session-end>"}]}],
  "Stop": [{"hooks": [
    {"type": "command", "timeout": 30, "command": "<STOP>"}]}]},
 "statusLine": {"type": "command", "command": "<USAGE status>"}}
```

Both commands are quoted with `shlex.join`. As word lists:

- `<PRE>`: `<python> -I -S -B <RUN_PY> pre-tool-use --task <id> --project <dir> --records <dir>`,
  then `--staging <dir>`, one `--worktree <dir>` per worktree, one `--authority <key>=<value>` per
  key (sorted), one `--paid-build <pattern>` per pattern, and, only when given,
  `--approvals <dir>` and `--settings-file <file>`.
- `<STOP>`: `<python> -I -S -B <RUN_PY> stop --task <id> --records <dir>` (without usage:
  `<python> -I -S -B <RUN_PY> stop`).
- `<USAGE event>`: `<python> -I -S -B <USAGE_RUN_PY> <event> --task <id> --records <dir>`.

`<RUN_PY>` is `settings.RUN_PY`, the absolute path of `flowbook/hooks/run.py` in the running
package; `<USAGE_RUN_PY>` is `settings.USAGE_RUN_PY`, `flowbook/hooks/usage_run.py`.

### What the adapter must check

Refuse to start the worker when any check fails; never start it without the hooks.

1. The text parses as a JSON object with exactly the keys shown above (`hooks` and
   `statusLine`, and inside `hooks` the seven events), one entry each, one hook each, and the
   fields shown above with those values.
2. `shlex.split(command)` gives the word lists above: the words after the Python path are exactly
   `-I -S -B`, the script is exactly `settings.RUN_PY` (events `pre-tool-use`, `stop`) or
   `settings.USAGE_RUN_PY` (the usage events), and the event matches its key.
3. `--task`, `--project` and every `--worktree` are the ones of the worker being started, and
   `--settings-file` is absent from the caller's text: the adapter alone chooses the file and
   adds `--settings-file <file>` when it rebuilds the text it writes.
4. `shlex.join(shlex.split(command)) == command`, so nothing follows the hook command (no `;`,
   `|` or `&&`).
5. It writes its own rebuilt text to the settings file above and starts the agent with
   `--settings <file>`, after checking the start line's length, and takes no other settings for
   that worker.

The simplest way to meet checks 1 to 4 is to take the builder's inputs, call the builder, and
compare its result with the text. Keep setting `FLOWBOOK_ACTOR` and `FLOWBOOK_AGENT`.

## Usage and lifecycle hooks, and the manager turn-end guard (T29)

Not enforcement. They collect usage and busy data and keep the manager from a blind wait. Code:
`flowbook/hooks/usage.py`, `guard.py`, launched by `usage_run.py`. Tests:
`tests/test_usage_hooks.py`, `tests/test_manager_guard.py`, with recorded inputs in
`tests/fixtures/usage/`. G1 decisions 7, 8 and 9; spec §2.4.

**They fail open and silent.** The enforcement hooks deny on any error; these do the opposite:
any error, bad input, a missing records folder, an unwritable file or a broken import exits 0 with
no output, so they never block a turn or a prompt. The status line prints a plain `flowbook` line
on an error. Their timeout is 10 seconds.

| Claude Code event | Writes | Notes |
|---|---|---|
| status line | `usage`: `ctx_pct`, `ctx_tokens`, `window`, `cost_usd`, `model`, `billing` | Only when a value changed for that session, so a redraw adds no line. Prints `flowbook <task> · ctx 4% · $0.01`. It replaces the user's own status line in worker sessions |
| `SessionStart` | `session`: `source` (`startup`, `resume`, `clear`, `compact`), `model` | `/clear` starts a new session id; every id of the worker is recorded under its task |
| `PreCompact` | `compact`: `trigger`; `peak` from the session log | |
| `UserPromptSubmit` | `busy`: `busy` | |
| `Stop` | `busy`: `idle` | Shared with H4: one program; H4 decides first, and `idle` is written only when the turn really ends (not after an H4 block). A failed write never changes H4's answer |
| `StopFailure` | `busy`: `idle` with `error` (an enum word) | The turn ended on an API error |
| `SessionEnd` | `peak` from the session log; `busy`: `ended` with `reason` | |

Billing kind: `subscription` when the status-line input has `rate_limits`, `api` when
`ANTHROPIC_API_KEY` is set in the session's environment (the key itself is never written), else
`unknown`. Peak: the larger of the highest status-line value and the session-log value
(`input + cache_read + cache_creation` tokens of an assistant entry; T02). Compactions: the larger
of the `PreCompact` count and the `compact_boundary` lines in the log. `usage.summary(records,
task)` gives these per session id and per task, for `wf render score` (T22).

### The side file

- **Where:** `<records>/usage/<task>.jsonl` (spec §2.4). The records repo's `.gitignore` lists
  `usage/` (core, C9), so it never causes a records commit.
- **Format:** one JSON object per line: `ts` (UTC, seconds, `Z`), `task`, `session`, `kind`,
  `actor` (from `FLOWBOOK_ACTOR`) and the fields above. Numbers, ids and short enum words only,
  never prompt or output text. A torn last line is skipped by readers; the next write starts a
  new line.
- **Who writes:** only the usage hooks, run by Claude Code itself, each line with one `os.write`
  on a file opened with `O_APPEND`, mode 0600. They take no records lock and run no write
  protocol. The hook creates `usage/` but never the records folder itself.
- **Not part of the record:** nothing folds it, it has no hash chain, and no guard reads it.
- **Agents cannot write it.** It sits inside the records folder, which the enforcement hooks
  protect from every tool call (rule 3). The usage hooks are not tool calls, so PreToolUse never
  judges them and no path rule changed. `tests/test_usage_hooks.py` checks that an agent's
  `Write` and `echo >>` to the side file are denied.

### The manager turn-end guard

The manager may not end a turn while a task is `running` and no watcher runs: nothing would wake
it when a worker stops. Tasks at a gate or `blocked` wait for the human, so they do not count.

**It is a reminder, not a barrier.** It stops a manager that forgot the watcher. It does not
stop a manager that means to end its turn. A manager can get past it in these ways:

- **Stop twice.** It blocks only once; the second try ends the turn (this is on purpose, so it
  never loops).
- **Write the off marker itself.** Manager sessions have no enforcement hooks, so the manager can
  create `<records>/usage/guard-off/<session id>` with any tool.
- **Start a fake watcher.** Any process of the same user whose command line looks like a watcher
  counts, for example `python3 -m flowbook.adapters.watch` that waits on nothing, or a script
  saved as `.../flowbook/adapters/watch.py`. With `--prefix`, it must also name the prefix.
- **Type the off sentence into its own pane.** The prompt hook cannot tell who typed a prompt
  (see below), so a program that sends text into the manager's pane counts as the human.
- **Start without the settings.** The guard exists only in a session started with the manager
  settings below.

- **Blocks once.** On the second try (`stop_hook_active`), the turn ends with a message. No loop.
- **A watcher runs** means a Python process of the same user that runs `-m
  flowbook.adapters.watch` (also `-Im`, `-mflowbook.adapters.watch`) or
  `.../flowbook/adapters/watch.py` (read from `ps`). The manager skill runs the watcher in the
  foreground, which ends before any turn end; so this counts a watcher started in the
  background, which wakes the manager when it exits.
- **This project's watcher only, with `--prefix`.** The watcher's command line does not name a
  project, but it names the workers: `--prefix <p>` (for example `fb-`) and `--agent`, `--seen`
  or `--since` with a worker name. When the manager settings are made with `--prefix <p>`, only a
  watcher with `--prefix <p>` exactly, or with an `--agent`, `--seen` or `--since` name that
  starts with `<p>`, counts. Without `--prefix`, any watcher counts, also one of another project
  (a known gap). Two projects that share a prefix are not told apart either.
- **Skips worker sessions:** a session whose `FLOWBOOK_ACTOR` is set and does not start with
  `manager:` is never guarded.
- **Off for one session:** the human types the sentence `guard off for this session` as the
  whole prompt (letter case and extra spaces do not matter; nothing else may be in the prompt).
  It is a sentence the prompt hook catches, not a `flowbook` command: in a shell it does nothing.
  The hook marks that session id in `<records>/usage/guard-off/` and blocks the prompt, so no
  model turn is spent. `guard on for this session`, `/clear` or a new session turns it on again.
  The block message the model sees does not quote the sentence; it says that only the human may
  switch the guard off.
- **Who typed it:** the hook keeps the switch to the human as far as its input allows. It ignores
  worker sessions (`FLOWBOOK_ACTOR`), and it reacts only to a prompt. Claude Code's prompt hook
  input has the session id, the folder, the permission mode and the prompt text, but nothing
  that says who typed it. So it cannot tell the human's typing from text a program sends into the
  pane (a Herdr `send`, `tmux send-keys`, a pasted line). It also cannot stop the manager agent
  from writing the marker file itself.
- **Fails open, not silent:** if it cannot read the records or `ps`, the turn ends with a short
  message that names only the error's type. The off switch never creates the records folder.

How the guard reaches the manager: `--settings` reaches only workers Flowbook starts, so the
human starts the manager with it. Nothing in `~/.claude` changes:

    s="$(python3 -m flowbook.hooks.settings manager --project <main checkout> --prefix <p>)" \
      && claude --settings "$s"

Use the same `<p>` as the watcher's `--prefix`. Any bad input (a missing project or config, an
unknown option, a bad prefix) prints one line on stderr, nothing on stdout, and exits 2. The `&&`
matters: `claude --settings "$(...)"` alone would start the manager with empty settings, and so
with no guard, after an error.

`settings.manager_settings(project)` returns the same object: `Stop` runs
`<USAGE_RUN_PY> manager-stop --project <dir> --records <dir> [--prefix <p>]`, `UserPromptSubmit`
runs `manager-prompt` with the same words.

## Evasion forms that are blocked

Tested in `tests/test_hooks_evasion.py`, `tests/test_hooks_review.py` and
`tests/test_hooks_round3.py`: chaining, subshells, groups, functions, control flow, `case`
bodies, command and process substitution, prefixes (`env`, `command`, `exec`, `nohup`, `time`,
`nice`, `timeout`, `sudo`, `repeat`, `xargs`, `find -exec`), the odd spellings in rule 1, git
aliases (configured, inline and `!`), other git paths and quoting (`/usr/bin/git`, `\git`,
`g''it`), `sh -c`, `eval`, `trap`, `source`, script files (read and judged), heredocs and
here-strings, a redirect with no program, other letter case, links, `cd` before a write, globs
and braces in a path, `find -delete`, `rm -rf .`, writes through file contents (rule 6), renaming a
parent folder, git options that run programs or write files, another repo's git config through
`--git-dir` or `-C`, a planted module next to the hook, a broken hook file.

## What these hooks do not stop

Names in brackets are the findings of the independent review (round 2).

| Class | Examples |
|---|---|
| **Programs that run other programs** (NS4) | `vim -es -c '!git ...'`, `ed`, `emacs --batch`; `sqlite3 x '.system ...'`; `script`, `xcrun`, `taskpolicy`, `sandbox-exec`; options such as `tar --use-compress-program`, `zip -TT`, `rsync -e`, `man -P` |
| **A program under another name** | `cp $(which git) ../gg`, then `../gg commit`; a program of the agent's own put earlier in `PATH`; a copy of `flowbook` (the CLI still refuses the agent channel, §7.1) |
| **Code in script files, or built at run time** | a script that does `os.system('gi'+'t push')`; `open('.flow'+'book/records/x','w')`, inline too; base64 text decoded and run; a compiled helper. Script files are only searched for plain words |
| **Build tools and package scripts** | `make ship`, `npm run ship`: the hook does not read Makefiles or `package.json`. A paid build started from inside one (NS7, what is left) |
| **What the hook itself runs on** (NS1, what is left) | the Python program, its standard library and package folders are protected from the writes the hook can see; any class in this table can still change them, and so can a package manager (`brew`, `pip`, `uv`) |
| **Files that other programs run later** (NS2, NN7, what is left) | startup files that are not on the list in rule 3 (`~/.config/fish`, a folder named by `ZDOTDIR`); a project's `.mcp.json`, `.claude/agents/`, `.claude/commands/`, `CLAUDE.md`, which act in later sessions |
| **Another repo's git config** (NS3, what is left) | `cd ../other && git status`: after a plain `cd`, git runs where it is. Reading other repos is normal work, so only `-C`, `--git-dir` and `--work-tree` are limited. Also a bare repo the agent builds inside its worktree |
| **Links and chains inside an allowed target** (NS6, NB1, what is left) | an archive unpacked into `vendor` where an earlier step put a link to a protected place; `mv` of a parent folder by a program the hook does not know |
| **Tool inputs with other field names** (NS10, what is left) | a bare file name (`app.py`) is checked in `file_path` and `notebook_path`; in an unknown field only a value with `/`, `~` or a leading `.` counts as a path |
| **Approvals** (NN3) | an approval is used up when the hook lets the call through, even if Claude Code's own permission prompt then stops it. One approval covers one call text, which may name the build twice |
| **Worktree changes in a read-only stage** (M2-21) | every write through the shell (`echo x > app.py`, `sed -i`, `rm`, a script, a formatter, `git restore`): the shell stays open for builds and tests. `flowbook stage done` refuses if the worktree then differs from the stage start. A change made between two stages is not noticed by any check |
| **The turn report** (NN4) | H4 accepts any text after `STATUS:`, and lets the second try end |
| **The usage side file and the turn-end guard** (T29) | They fail open: a broken hook writes nothing. The numbers come from Claude Code's own hook inputs and are not checked. The guard is a reminder, not a barrier: stopping twice, writing the off marker (manager sessions have no enforcement hooks), a fake watcher, or text sent into the manager's pane all get past it (see "The manager turn-end guard") |
| **Locking folders** (NN5) | `chmod 000 .`: it stops work, it does not change records |
| **Network by other means** | `nc`, `openssl s_client`, `osascript`, `open <url>`, a GET with side effects, also through WebFetch |
| **A shell that reads the text another way** | `dash`, `fish`, `csh`: the reader follows bash and zsh |
| **A same-user agent that sets out to defeat checks** | spec §7.4 |
| **Clients without hooks** | the CLI checks only (§2.2, §7.4) |

### Backstops (proposal for Bart; not turned on)

Decision M2-9: a separate task tests the sandbox and reports what it breaks. Until then the
first row is expected, not measured.

| Backstop | What it stops | What it breaks for a normal worker |
|---|---|---|
| Claude Code's sandbox in the per-worker settings: no writes to the records folder, `.flowbook/`, `.git/refs/heads`, `.git/refs/tags`, `.git/packed-refs`, `.git/config`, `.git/hooks`, the hook folder and the settings file; a network allow-list; `allowUnsandboxedCommands: false` | writes to those places and network use outside the list, whatever program does it, because the operating system enforces it for child processes too | **`flowbook` itself:** `record ...`, `stage start` and `stage done` write records from the same shell, so they fail unless `flowbook` runs outside the sandbox. **`git checkout <branch>` and `git switch`** fail if `.git/HEAD` is denied too; left open, a worker can still change which branch is checked out. **`git fetch`** fails if all of `.git/refs` is denied, so deny only `heads` and `tags`; it may also need `packed-refs`. **Network:** package installs and `git fetch` need their hosts on the list. **Caches** outside the worktree need extra write paths |
| `permissions.deny` rules for Edit and Write on the same paths | edit-tool writes, as a second layer | nothing new; they repeat the hook |
| Branch protection on the code host | any push to protected branches, from any program | nothing for workers (they never push) |
| The manager checks the reflog and runs `flowbook check` after each worker | finds local commits and record edits the hook missed, after the fact | nothing; it costs one check per task |

### Known false blocks (fail closed on purpose)

| Denied | Use instead |
|---|---|
| `git apply` at the top of the main checkout | the edit tools, or run it in a subfolder or a linked worktree |
| `tar -x`, `unzip`, `patch`, `cp -R x/. .` at the top of a repo | a subfolder (`-C vendor`), or the edit tools |
| `git -C ../other ...` | `cd ../other && git ...` |
| `git clean -x`, `-X` | `rm -rf <folder>` by name |
| `git reset <path>` without `--` | `git restore --staged <path>` |
| a git option not on the list (`git -c core.pager=cat log`, `git add -p`) | the plain command |
| `source .venv/bin/activate` in the same command that creates the environment | a second command, or `.venv/bin/python` |
| a substitution in an unquoted heredoc | quote the end word (`<<'EOF'`), or run the command first |
| inline code that names `git` and a blocked verb, even in a string; that starts a process; that uses the network | a script file |
| a program name or git argument in a variable (`$EDITOR x`, `git log -n $N`) | write it out |
| while locked (H3): builds and tests that write files | wait for the gate answer |
