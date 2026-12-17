"""Render `task.md` from the folded state and the pinned config snapshot (spec §9.1).

Pure: no clock, no environment, no live config. "Fresh" and "stale" are judged against the
latest stamp recorded in the events, because a render never computes a live stamp.
"""

from . import machine as M
from . import stamp as S
from .showtext import show

HEADER = "<!-- rendered by flowbook from events.jsonl; do not edit -->"


def _cell(v):
    return show(v).replace("|", "\\|")


def _question(n, q):
    """One Questions line. A question with options (T17) lists them, marks the recommended one
    and gives the answer's time. One without options keeps the older line format. Text goes
    through `show`, so the line stays one line."""
    relayed = " (relayed)" if q["relayed"] else ""
    options = q.get("options") or []
    if not options:
        return f"- Q{n}: {show(q['text'])} — " + (f"answered: {show(q['answer'])}{relayed}"
                                                   if q["answered"] else "open")
    listed = "; ".join(f"{i}. {show(o)}" + (" (recommended)" if o == q.get("recommendation")
                                             else "") for i, o in enumerate(options, 1))
    state = f"answered {q.get('answered_ts')}: {show(q['answer'])}{relayed}" if q["answered"] \
        else "open"
    return f"- Q{n}: {show(q['text'])} — options: {listed} — {state}"


def render(st, cfg):
    flow = M.flow_def(cfg, st["flow"])
    ids = M.stage_ids(flow)
    gates = M.gates_of(flow)
    active = M.active_gates(cfg, flow, st["level"])
    state = st["state"] + (f" ({st['resolution']})" if st["state"] == "closed" else "")
    cur = st["cursor_stage"]
    run = st["running"]
    stage = f"{st['flow']} · stage {ids.index(cur) + 1} {cur}" if cur else f"{st['flow']} · at end"
    att = run["attempt"] if run else st["attempts"].get(cur, 0) + 1 if cur else None
    if att:
        stage += f" · attempt {att}"
    for g in sorted(st["pending"]):
        stage += f" · GATE {gates[g].get('label', g)}"
    if st["level"]:
        level = f"{st['level']} (proposed {st['level_proposed']}, chosen {st['level_chosen']})"
        for r in st["raises"]:
            verb = "raised" if r["type"] == "level.raised" else "lowered"
            level += f", {verb} to {r['to']}: {r['reason']}"
    else:
        level = "none"
    gate_parts = []
    for name, g in gates.items():
        label = g.get("label", name)
        if name not in active:
            gate_parts.append(f"{label} off")
        elif name in st["pending"]:
            gate_parts.append(f"{label} pending")
        else:
            yes = [a for a in st["answers"] if a["gate"] == name and a["answer"] == "yes"]
            if yes and g.get("rebind", True) and st["last_stamp"] and yes[-1]["round"] == st["round"] \
                    and M._idx(flow, g["after"]) >= st["cursor"] - 1 \
                    and yes[-1]["stamp"] != st["last_stamp"]:
                gate_parts.append(f"{label} stale")
            elif yes:
                gate_parts.append(f"{label} passed")
            else:
                gate_parts.append(f"{label} to come")
    repos = "; ".join(f"{r['id']}{' (home)' if i == 0 else ''}: {r['branch']} at {r['worktree']}"
                      for i, r in enumerate(st["repos"]))
    links = ", ".join(f"{x.get('kind')}: {x.get('ref')}" for x in st["links"]) or "-"
    last = st["last"] or {}
    record = f"seq {last.get('seq')} · {str(last.get('hash'))[:12]} · {last.get('ts')}"
    flows = st["flow"] + (f" (before: {', '.join(st['flows_prev'])})" if st["flows_prev"] else "")
    rows = [("ID", st["task"]), ("Title", st["title"]), ("State", state), ("Flow", flows),
            ("Stage", stage), ("Round", st["round"]), ("Level", level),
            ("Gates", ", ".join(gate_parts) or "-"), ("Repos", repos),
            ("Worker", st["worker"] or "-"), ("Session", st["session"] or "-"),
            ("Links", links), ("Config version", st["config_version"]), ("Record", record)]
    out = [HEADER, "", f"# {st['task']} — {_cell(st['title'])}", "", "| Field | Value |",
           "|---|---|"]
    out += [f"| {k} | {_cell(v)} |" for k, v in rows]

    def section(title, lines):
        out.extend(["", f"## {title}", ""])
        out.extend(lines or ["-"])

    section("Goal", [show(st["goal"] or "-")])
    section("Acceptance criteria", [f"{i}. {show(c)}" for i, c in enumerate(st["criteria"], 1)])
    section("Output", [show(st["output"] or "-")])
    section("Done so far", [f"- {h['stage']} {h['attempt']}: {show(h['done'])}"
                            for h in st["handoffs"] if h.get("done")])
    if st["pending"]:
        nxt = [f"Waiting on gate {', '.join(sorted(st['pending']))}."]
    elif any(not q["answered"] for q in st["questions"].values()):
        nxt = ["Waiting on an answer to an open question."]
    elif st["handoffs"]:
        nxt = [show(st["handoffs"][-1].get("next") or "-")]
    else:
        nxt = []
    section("Next", nxt)
    section("Questions", [_question(n, q) for n, q in
                          sorted(st["questions"].items(), key=lambda kv: int(kv[0]))])
    ev_lines = ["| Path | Check | Result | Stamp |", "|---|---|---|---|"]
    for e in st["evidence"]:
        if e["superseded"]:
            fresh = "superseded"
        elif e.get("check"):
            fresh = "fresh" if e["stamp"] == st["last_stamp"] else "stale"
        else:
            fresh = S.short(e["stamp"])
        ev_lines.append(f"| {_cell(e['path'])} | {_cell(e.get('check') or '-')} | "
                        f"{_cell(e.get('result') or '-')} | {fresh} |")
    section("Evidence", ev_lines if st["evidence"] else [])
    section("Outbox", [f"- {n}: {show(o['target'])} — {o['state']}" for n, o in
                       sorted(st["outbox"].items(), key=lambda kv: int(kv[0]))])
    section("Notes and decisions", [f"- {show(n['kind'])}: {show(n['text'])}"
                                    for n in st["notes"]])
    section("Corrections", [f"- {show(c.get('date'))}: {show(c.get('did'))} -> "
                            f"{show(c.get('wanted'))}" for c in st["corrections"]])
    section("Lessons", [f"- {show(x.get('text'))}" for x in st["lessons"]])
    return "\n".join(out) + "\n"
