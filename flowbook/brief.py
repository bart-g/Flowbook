"""The worker brief (spec §11.1): what `flowbook stage start` prints.

The brief is filled from the folded events and the task's pinned config snapshot only: no clock,
no environment, no live config. So the same record gives the same bytes. The text around the
fields comes from a template: `flowbook/templates/brief.md`, or the project's own file at
`.flowbook/templates/brief.md` in the main checkout, which wins. The config loader reads the
project's file with `load_template` and keeps its text in the resolved config as `brief_template`,
so it is pinned with the config version (spec §6.5). A project template must use every field and
no other; a bad one is a config error, never a silent fallback to the default.

Printing a brief writes nothing: `for_task` reads through `ops.load`, which takes no lock.
"""

import os
import string

from . import config as C
from . import machine as M
from . import ops
from .project import ProjectError
from .showtext import show

Refused = M.Refused

OVERRIDE = os.path.join(".flowbook", "templates", "brief.md")
DEFAULT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "templates", "brief.md")

# The §11.1 fields, in the spec's order. Each is one `${name}` in the template.
FIELDS = ("task", "stage", "attempt", "round", "level", "goal", "criteria", "output", "repos",
          "staging", "skill", "contract", "session", "authority", "previous", "answers",
          "corrections", "report")

AUTHORITY = (  # (config key, words in the brief), spec §6.4
    ("commit", "commit"), ("push", "push"), ("open_change_request", "open a change request"),
    ("post", "post"), ("paid_build", "paid build"))
AUTHORITY_MEANING = {
    "human": "only the human does this; do not do it.",
    "outbox": "draft it in the outbox; the human approves it by number before it is posted.",
    "approval": "each run needs a one-use approval from the human; ask first.",
    "agent": "you may do it.",
}

REPORT = ("End every turn with this report:\n\n"
          "    STATUS: <working, waiting, blocked or done>\n"
          "    DONE: <what changed, three lines or fewer, with file paths>\n"
          "    NEXT: <the next step, or the question>")


class BriefError(ProjectError):
    """The project's brief template cannot be used. `code` is `brief.template_missing` or
    `brief.template_broken`."""

    def __init__(self, code, where, message):
        super().__init__(f"{code} {where}: {message}")
        self.code, self.where, self.message = code, where, message


# ---------------------------------------------------------------- template

def default_template():
    with open(DEFAULT, encoding="utf-8") as f:
        return f.read()


def check_template(text, where):
    """Raise `brief.template_broken` unless the template uses every field, and no other."""
    tpl = string.Template(text)
    if not tpl.is_valid():
        raise BriefError("brief.template_broken", where,
                         "bad '$' syntax: write $$ for a dollar sign, ${name} for a field")
    used = set(tpl.get_identifiers())
    unknown = sorted(used - set(FIELDS))
    missing = [f for f in FIELDS if f not in used]
    problems = []
    if missing:
        problems.append("fields left out: " + ", ".join(missing))
    if unknown:
        problems.append("unknown fields: " + ", ".join(unknown))
    if problems:
        raise BriefError("brief.template_broken", where, "; ".join(problems))


def load_template(root):
    """The text of the project's own template, checked; None if the project has none."""
    path = os.path.join(root, OVERRIDE)
    if not os.path.lexists(path):
        return None
    if not os.path.isfile(path):
        raise BriefError("brief.template_missing", OVERRIDE,
                         "the path exists but is not a readable file (a dangling link or a "
                         "folder); fix it or remove it to use the default")
    try:
        with open(path, "rb") as f:
            data = f.read()
    except OSError as e:
        raise BriefError("brief.template_missing", OVERRIDE, f"cannot read it: {e.strerror}") \
            from None
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        raise BriefError("brief.template_broken", OVERRIDE, "not UTF-8 text") from None
    check_template(text, OVERRIDE)
    return text


def fill(template, values):
    """Put the field values into the template. No checks: `render` checks first."""
    return string.Template(template).substitute(values)


# ---------------------------------------------------------------- fields

def _lines(items, empty):
    return "\n".join(items) if items else empty


def _budget(cfg, flow, sdef):
    """§5.1: per key, stage -> flow -> project `budgets` -> context_pct 60, steps none."""
    out = {}
    for key, default in (("context_pct", 60), ("steps", None)):
        val = default
        for src in ((cfg.get("budgets") or {}), (flow.get("budget") or {}),
                    (sdef.get("budget") or {})):
            if src.get(key) is not None:
                val = src[key]
        out[key] = val
    return out


def _contract(sdef):
    outs = []
    for o in sdef.get("outputs") or []:
        where = "kept at the task root" if o.get("at") == "task" else \
            "kept in this attempt's evidence folder"
        need = "required, must not be empty" if o.get("required") else "optional"
        outs.append(f"- {o['path']}: {need}; {where}")
    handoff = ["Status", "Done", "Next"] + [x for x in sdef.get("handoff") or []
                                            if x not in ("Status", "Done", "Next")]
    checks = M.checks_of(sdef)
    read_only = ("Read only: yes. Do not change the worktree: the stamp at stage done must equal "
                 "the stamp at stage start." if sdef.get("read_only") else
                 "Read only: no. You may change the worktree.")
    return "\n\n".join([
        "Outputs (write them in the staging folder):\n"
        + _lines(outs, "- none declared; every file in the staging folder is still kept"),
        "Handoff fields: write handoff.md in the staging folder, one level-2 heading per field, "
        f"each with a non-empty body: {', '.join(handoff)}.",
        "Status is done or split. A stage that needs an answer does not end: ask the question "
        "and block the stage.",
        "Checks to record with a pass or fail result before stage done: "
        f"{', '.join(checks) if checks else 'none'}.",
        read_only])


def _gates(cfg, flow, level, sid):
    active = M.active_gates(cfg, flow, level)
    ids = M.stage_ids(flow)
    parts = []
    for name, g in sorted(active.items(), key=lambda kv: (ids.index(kv[1]["after"]), kv[0])):
        notes = []
        if g.get("label"):
            notes.append(f'"{g["label"]}"')
        if g["after"] == sid:
            notes.append("the gate after this stage")
        parts.append(name + (f" ({', '.join(notes)})" if notes else ""))
    return ", ".join(parts) or "none"


def _previous(st, cfg):
    if not st["handoffs"]:
        return "None. This is the first stage attempt of the task."
    h = st["handoffs"][-1]
    records = (cfg.get("records") or {}).get("path", C.DEFAULTS["records"]["path"])
    return (f"From {h['stage']} attempt {h['attempt']}. Full file: "
            f"tasks/{st['task']}/evidence/{h['stage']}-{h['attempt']}/handoff.md in the records "
            f"folder ({records}, in the main checkout).\n\n"
            f"Done: {show(h.get('done') or '-')}\n"
            f"Next: {show(h.get('next') or '-')}")


def fields(st, cfg):
    """The value of every §11.1 field, from the folded state and the pinned snapshot."""
    run = st["running"]
    if not st["exists"] or run is None:
        raise Refused("no stage attempt is running; the brief is printed for a running attempt")
    flow = M.flow_def(cfg, st["flow"])
    sid = run["stage"]
    sdef = M.stage_def(flow, sid)
    ids = M.stage_ids(flow)
    budget = _budget(cfg, flow, sdef)
    steps = budget["steps"] if budget["steps"] is not None else "none"
    home = st["repos"][0]["worktree"]
    staging = (cfg.get("records") or {}).get("staging", C.DEFAULTS["records"]["staging"])
    auth = dict(C.DEFAULTS["authority"], **(cfg.get("authority") or {}))
    repos = [f"- {show(r['id'])}{' (home repo)' if i == 0 else ''}: branch {show(r['branch'])}, "
             f"worktree {show(r['worktree'])}" for i, r in enumerate(st["repos"])]
    # A relayed answer carries its mark before the answer text, so no text can cut it off.
    answers = [f"- Q{n}: {show(q['text'])} — "
               + ("relayed by the manager (not proof): " if q.get("relayed") else "")
               + show(q["answer"])
               for n, q in sorted(st["questions"].items(), key=lambda kv: int(kv[0]))
               if q["answered"]]
    corrections = [f"- {show(c.get('date'))}: {show(c.get('did'))} -> {show(c.get('wanted'))}"
                   for c in st["corrections"]]
    return {
        "task": f"{st['task']} — {show(st['title'])}",
        "stage": f"{st['flow']} · {sid} (stage {ids.index(sid) + 1} of {len(ids)})",
        "attempt": str(run["attempt"]),
        "round": str(run.get("round", st["round"])),
        "level": f"{st['level'] or 'none'} · active gates: "
                 f"{_gates(cfg, flow, st['level'], sid)}",
        "goal": show(st["goal"] or "-"),
        "criteria": _lines([f"{i}. {show(c)}" for i, c in enumerate(st["criteria"], 1)],
                           "None given."),
        "output": show(st["output"] or "-"),
        "repos": "\n".join(repos),
        "staging": show(os.path.join(home, staging, st["task"], f"{sid}-{run['attempt']}") + "/"),
        "skill": f"{sdef['skill']}, found under .flowbook/ in the main checkout, else in the "
                 f"flowbook package. A project file .flowbook/skills/{sid}/SKILL.md wins over it.",
        "contract": _contract(sdef),
        "session": f"Session: {st['session'] or 'continue'}\n"
                   f"Budget: context {budget['context_pct']}%, steps {steps}. When you reach a "
                   "budget, stop: write what you have and end the stage with Status split.",
        "authority": "\n".join(f"- {words}: {auth[key]} — "
                               f"{AUTHORITY_MEANING.get(auth[key], 'see the project config.')}"
                               for key, words in AUTHORITY),
        "previous": _previous(st, cfg),
        "answers": _lines(answers, "None."),
        "corrections": _lines(corrections, "None."),
        "report": REPORT,
    }


# ---------------------------------------------------------------- render

def render(st, cfg, template=None):
    """The brief for the running attempt. Pure: same state and snapshot, same text."""
    template = default_template() if template is None else template
    check_template(template, "template")
    return fill(template, fields(st, cfg))


def for_task(ctx, task):
    """Read the record (no lock, no write) and render the brief from the pinned snapshot, with the
    template pinned in it."""
    st = ops.load(ctx, task)
    if not st["exists"]:
        raise Refused(f"task {task} does not exist")
    if st["running"] is None:
        raise Refused("no stage attempt is running; start one with `flowbook stage start`")
    cfg = ctx.records.load_snapshot(st["config_version"])
    return render(st, cfg, cfg.get("brief_template"))
