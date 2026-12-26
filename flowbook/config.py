"""Load and validate the project config (spec section 6.5).

The resolved config is `.flowbook/config.toml` plus every `.flowbook/flows/<id>.toml`, with flows
under `flows`. Other tasks call `load_config(project_dir)`: it returns the validated config as plain
data (dicts, lists, strings, numbers), or raises `ConfigError`.

The returned config is the file content with two changes: a gate in the short form `"after plan"`
becomes `{"after": "plan"}` (spec 6.1), and the text of the project's own brief template, if it has
one, is added as `brief_template` (spec 6.5). Defaults are not filled in, so the config version only
changes when the files change. `DEFAULTS` holds the spec defaults for readers.

Every problem has a stable code. The C7 rules of spec section 10 and the C8 skill check live here,
because they judge the config alone; `flowbook.invariants` runs them as part of `wf check`.
"""

from __future__ import annotations

import hashlib
import json
import re
import shlex
import tomllib
from dataclasses import dataclass
from pathlib import Path

CONFIG_DIR = ".flowbook"
CONFIG_FILE = "config.toml"
FLOWS_DIR = "flows"
SCHEMA_VERSION = 1
PACKAGE_DIR = Path(__file__).resolve().parent

DEFAULTS = {
    "records": {"path": ".flowbook/records", "staging": ".flowbook/staging", "remote": None,
                "lock_timeout_s": 10},
    "raise_triggers": [],
    "authority": {"commit": "human", "push": "human", "open_change_request": "human",
                  "post": "outbox", "paid_build": "approval"},
    "budgets": {"context_pct": 60},
    "locks": {},
    "session": "continue",
    "approval": {"code_ttl_min": 30, "tty_timeout_s": 120},
}

STAGE_ID = re.compile(r"^[a-z][a-z0-9_-]*$")
SESSIONS = ("continue", "fresh")
AUTHORITY_VALUES = ("human", "outbox", "approval", "agent")
AUTHORITY_KEYS = ("commit", "push", "open_change_request", "post", "paid_build")
# `paid_builds` becomes words of a hook command. A command that is too long, or holds a NUL, cannot
# start, and a hook that cannot start denies nothing. Bytes: one pattern; the list as quoted words.
PAID_BUILD_MAX = 1000
PAID_BUILDS_MAX = 8192
PACK_ADAPTERS = ("source", "code_host", "verify", "report", "notify")


@dataclass(frozen=True)
class Problem:
    code: str
    where: str
    message: str
    severity: str = "error"  # "error", "warning" or "notice"

    def __str__(self):
        tag = {"error": "ERROR", "warning": "WARN", "notice": "NOTICE"}[self.severity]
        return f"{tag} {self.code} {self.where}: {self.message}"


class ConfigError(Exception):
    def __init__(self, problems):
        self.problems = list(problems)
        super().__init__("\n".join(str(p) for p in self.problems))

    def one_line(self):
        """The first problem, and how many more there are, on one line."""
        first, more = self.problems[0], len(self.problems) - 1
        text = " ".join(f"{first.code} {first.where}: {first.message}".split())
        return text + (f" (and {more} more; run `flowbook check`)" if more else "")


# ---------------------------------------------------------------- public API


def load_config(project_dir) -> dict:
    """Return the validated, resolved config of a project. Raise ConfigError on any error."""
    cfg, problems = validate_project(project_dir)
    errors = [p for p in problems if p.severity == "error"]
    if errors:
        raise ConfigError(errors)
    return cfg


def validate_project(project_dir):
    """Read, merge and validate. Return (config or None, problems), warnings included."""
    project = Path(project_dir)
    raw, problems = read_raw(project)
    if raw is None:
        return None, problems
    cfg, more = validate(raw)
    problems += more
    if not has_type_errors(problems):
        problems += check_skills(project, cfg)
    problems += _add_brief_template(project, cfg)
    return cfg, problems


def has_type_errors(problems):
    """The rules that read across tables need values of the right type, so they wait for that."""
    return any(p.code == "schema.type" for p in problems)


def _add_brief_template(project: Path, cfg: dict):
    """Spec 6.5: the project's own brief template is part of the resolved config. No template, no
    key, so the config version of such a project does not change."""
    from . import brief  # brief imports this module
    try:
        text = brief.load_template(project)
    except brief.BriefError as exc:
        return [Problem(exc.code, exc.where, exc.message)]
    if text is not None:
        cfg["brief_template"] = text
    return []


def read_raw(project: Path):
    """Read config.toml and flows/*.toml into one dict. Return (raw or None, problems)."""
    base = project / CONFIG_DIR
    path = base / CONFIG_FILE
    if not path.is_file():
        return None, [Problem("config.missing", str(path), "no config file; run `flowbook init`")]
    problems = []
    raw = _read_toml(path, problems)
    if raw is None:
        return None, problems
    flows_dir = base / FLOWS_DIR
    file_flows = {}
    if flows_dir.is_dir():
        for fpath in sorted(flows_dir.glob("*.toml")):
            flow = _read_toml(fpath, problems)
            if flow is not None:
                file_flows[fpath.stem] = flow
    if problems:
        return None, problems
    flows = raw.get("flows")
    if file_flows:
        if flows is None:
            flows = raw["flows"] = {}
        if isinstance(flows, dict):
            for fid, flow in file_flows.items():
                if fid in flows:
                    problems.append(Problem("flow.duplicate", f"flows.{fid}",
                                            f"flow defined in {CONFIG_FILE} and in {FLOWS_DIR}/{fid}.toml"))
                else:
                    flows[fid] = flow
    return raw, problems


def validate(raw: dict):
    """Validate a raw resolved config. Return (normalised config, problems)."""
    v = _Validator()
    cfg = v.run(raw)
    return cfg, v.problems


def config_version(cfg: dict) -> str:
    """SHA-256 of the canonical form (spec 3.2) of the resolved config."""
    return hashlib.sha256(canonical(cfg)).hexdigest()


def canonical(obj) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def resolve_skill(project_dir, stage: dict):
    """Return the path of a stage's skill, or None if it does not resolve.

    Order: the project override `.flowbook/skills/<id>/SKILL.md`; then `skill` as an absolute path,
    or relative to `.flowbook/`; then relative to the installed package (default skills).
    """
    base = Path(project_dir) / CONFIG_DIR
    override = base / "skills" / stage["id"] / "SKILL.md"
    if override.is_file():
        return override
    return resolve_path(project_dir, stage["skill"])


def resolve_path(project_dir, rel: str):
    """Resolve a skill path: absolute, then under `.flowbook/`, then under the package."""
    p = Path(rel)
    if p.is_absolute():
        return p if p.is_file() else None
    for root in (Path(project_dir) / CONFIG_DIR, PACKAGE_DIR):
        if (root / p).is_file():
            return root / p
    return None


def check_skills(project_dir, cfg: dict):
    """C8: every stage skill path resolves; every skill the pack requires exists."""
    problems = []
    for fid, flow in sorted(cfg.get("flows", {}).items()):
        if not isinstance(flow, dict) or not isinstance(flow.get("stages"), list):
            continue  # already reported by validate()
        for st in flow["stages"]:
            if not (isinstance(st, dict) and isinstance(st.get("id"), str) and isinstance(st.get("skill"), str)):
                continue  # already reported by validate()
            if resolve_skill(project_dir, st) is None:
                problems.append(Problem("skill.missing", f"flows.{fid}.{st['id']}",
                                        f"stage skill {st['skill']!r} does not resolve"))
    for rel in cfg.get("pack", {}).get("skills_required", []):
        if resolve_path(project_dir, rel) is None:
            problems.append(Problem("pack.skill_missing", "pack.skills_required",
                                    f"required skill {rel!r} does not exist"))
    return problems


def fresh_set(flow: dict):
    """Spec 6.5 fresh set F: `close.requires`, else the checks of the last stage that declares any."""
    close = flow.get("close") or {}
    if "requires" in close:
        return list(close["requires"])
    for st in reversed(flow.get("stages", [])):
        if st.get("checks"):
            return list(st["checks"])
    return []


# ---------------------------------------------------------------- internals


def _read_toml(path: Path, problems):
    try:
        with path.open("rb") as fh:
            return tomllib.load(fh)
    except (tomllib.TOMLDecodeError, UnicodeDecodeError) as exc:
        problems.append(Problem("config.parse", str(path), str(exc)))
    except OSError as exc:
        problems.append(Problem("config.parse", str(path), str(exc)))
    return None


_TYPES = {
    "int": (lambda x: isinstance(x, int) and not isinstance(x, bool), "an integer"),
    "number": (lambda x: isinstance(x, (int, float)) and not isinstance(x, bool), "a number"),
    "str": (lambda x: isinstance(x, str), "a string"),
    "bool": (lambda x: isinstance(x, bool), "true or false"),
    "dict": (lambda x: isinstance(x, dict), "a table"),
    "list": (lambda x: isinstance(x, list), "a list"),
    "strlist": (lambda x: isinstance(x, list) and all(isinstance(i, str) for i in x),
                "a list of strings"),
}


class _Validator:
    def __init__(self):
        self.problems = []

    # helpers
    def err(self, code, where, msg):
        self.problems.append(Problem(code, where, msg))

    def warn(self, code, where, msg):
        self.problems.append(Problem(code, where, msg, "warning"))

    def typed(self, obj, key, kind, where, required=False):
        """Return True if obj[key] is present and of the right type."""
        if key not in obj:
            if required:
                self.err("schema.missing", where, f"required key {key!r} is missing")
            return False
        ok, desc = _TYPES[kind]
        if not ok(obj[key]):
            self.err("schema.type", f"{where}.{key}", f"must be {desc}")
            return False
        return True

    def keys(self, obj, allowed, where):
        for k in obj:
            if k not in allowed:
                self.err("schema.unknown_key", f"{where}.{k}" if where else k, "unknown key")

    def table(self, obj, key, where, spec, required=()):
        """Validate a flat table of typed keys. spec: key -> kind."""
        if not self.typed(obj, key, "dict", where):
            return None
        t = obj[key]
        self.keys(t, spec, f"{where}.{key}" if where else key)
        for k, kind in spec.items():
            self.typed(t, k, kind, f"{where}.{key}" if where else key, required=k in required)
        return t

    def enum(self, value, allowed, where):
        if isinstance(value, str) and value not in allowed:
            self.err("schema.value", where, f"{value!r} is not one of {', '.join(allowed)}")

    # top level
    def run(self, raw):
        top = ("version", "records", "levels", "raise_triggers", "authority", "budgets", "locks",
               "session", "approval", "data_rules", "paid_builds", "pack", "flows")
        self.keys(raw, top, "")
        if self.typed(raw, "version", "int", "config", required=True) and raw["version"] != SCHEMA_VERSION:
            self.err("schema.value", "version", f"must be {SCHEMA_VERSION}")
        self.table(raw, "records", "", {"path": "str", "staging": "str", "remote": "str",
                                        "lock_timeout_s": "number"})
        levels = self.levels(raw)
        self.triggers(raw, levels)
        auth = self.table(raw, "authority", "", {k: "str" for k in AUTHORITY_KEYS})
        for k, val in (auth or {}).items():
            if k in AUTHORITY_KEYS:
                self.enum(val, AUTHORITY_VALUES, f"authority.{k}")
        self.table(raw, "budgets", "", {"max_live_workers": "int", "ask_above_usd": "number",
                                        "context_pct": "int"})
        if self.typed(raw, "locks", "dict", "config"):
            for name, n in raw["locks"].items():
                if not _TYPES["int"][0](n):
                    self.err("schema.type", f"locks.{name}", "must be an integer")
                elif n < 1:
                    self.err("schema.value", f"locks.{name}", "must be 1 or more")
        if self.typed(raw, "session", "str", "config"):
            self.enum(raw["session"], SESSIONS, "session")
        self.table(raw, "approval", "", {"code_ttl_min": "int", "tty_timeout_s": "int"})
        self.data_rules(raw)
        self.paid_builds(raw)
        pack_spec = {k: "str" for k in PACK_ADAPTERS}
        pack_spec["skills_required"] = "strlist"
        self.table(raw, "pack", "", pack_spec)
        flows = {}
        if self.typed(raw, "flows", "dict", "config", required=True):
            if not raw["flows"]:
                self.err("schema.missing", "flows", "at least one flow is required")
            for fid, flow in raw["flows"].items():
                flows[fid] = self.flow(fid, flow, levels)
        if not has_type_errors(self.problems):
            self.cross(raw, levels, flows)
        out = dict(raw)
        if "flows" in out and isinstance(out["flows"], dict):
            out["flows"] = {fid: f if f is not None else raw["flows"][fid] for fid, f in flows.items()}
        return out

    def levels(self, raw):
        """Return the ordered list of level names, or None in no-levels mode."""
        if "levels" not in raw:
            return None
        if not self.typed(raw, "levels", "dict", "config"):
            return []
        names, ranks = [], []
        for name, lv in raw["levels"].items():
            where = f"levels.{name}"
            if name == "default":
                if not isinstance(lv, str):
                    self.err("schema.type", where, "must be a string")
                continue
            names.append(name)
            if not isinstance(lv, dict):
                self.err("schema.type", where, "must be a table")
                continue
            self.keys(lv, ("gates", "rank", "model"), where)
            self.typed(lv, "gates", "strlist", where, required=True)
            self.typed(lv, "model", "str", where)
            if self.typed(lv, "rank", "int", where):
                ranks.append(name)
        if ranks and len(ranks) != len(names):
            self.err("level.rank", "levels", "if one level has a rank, every level must have one")
        default = raw["levels"].get("default")
        if not isinstance(default, str) or default not in names:
            self.err("level.default_missing", "levels.default",
                     f"default must name a declared level, got {default!r}")
        return names

    def triggers(self, raw, levels):
        if not self.typed(raw, "raise_triggers", "list", "config"):
            return
        trig = raw["raise_triggers"]
        if trig and levels is None:
            self.err("trigger.without_levels", "raise_triggers",
                     "raise triggers need levels; this project has no levels")
        for i, t in enumerate(trig):
            where = f"raise_triggers[{i}]"
            if isinstance(t, str):
                continue
            if not isinstance(t, dict):
                self.err("schema.type", where, "must be a string or a table")
                continue
            self.keys(t, ("signal", "paths", "min_level"), where)
            if ("signal" in t) == ("paths" in t):
                self.err("schema.missing", where, "needs exactly one of 'signal' or 'paths'")
            self.typed(t, "signal", "str", where)
            self.typed(t, "paths", "strlist", where)
            if self.typed(t, "min_level", "str", where, required=True) and levels is not None:
                if t["min_level"] not in levels:
                    self.err("trigger.unknown_level", f"{where}.min_level",
                             f"{t['min_level']!r} is not a declared level")

    def data_rules(self, raw):
        if not self.typed(raw, "data_rules", "list", "config"):
            return
        for i, rule in enumerate(raw["data_rules"]):
            where = f"data_rules[{i}]"
            if not isinstance(rule, dict):
                self.err("schema.type", where, "must be a table")
                continue
            self.keys(rule, ("name", "pattern"), where)
            self.typed(rule, "name", "str", where, required=True)
            if self.typed(rule, "pattern", "str", where, required=True):
                try:
                    re.compile(rule["pattern"])
                except re.error as exc:
                    self.err("data_rule.bad_pattern", f"{where}.pattern", str(exc))

    def paid_builds(self, raw):
        """Command patterns for hook H2 (spec 6.4). The core never reads what they name."""
        if not self.typed(raw, "paid_builds", "strlist", "config"):
            return
        total = 0
        for i, pattern in enumerate(raw["paid_builds"]):
            where = f"paid_builds[{i}]"
            size = len(pattern.encode("utf-8"))
            total += len(f" --paid-build {shlex.quote(pattern)}".encode("utf-8"))
            if size > PAID_BUILD_MAX:
                self.err("schema.value", where,
                         f"is {size} bytes long; a pattern may have at most {PAID_BUILD_MAX}")
            elif "\0" in pattern:
                self.err("schema.value", where, "must not hold a NUL character")
            elif not pattern.strip() or pattern.strip().startswith("-"):
                self.err("schema.value", where,
                         f"{pattern!r} must start with the program that is run")
        if total > PAID_BUILDS_MAX:
            self.err("schema.value", "paid_builds", f"the list takes {total} bytes in the hook "
                     f"command; at most {PAID_BUILDS_MAX} are allowed: use fewer or shorter patterns")

    def flow(self, fid, flow, levels):
        where = f"flows.{fid}"
        if not isinstance(flow, dict):
            self.err("schema.type", where, "must be a table")
            return None
        self.keys(flow, ("stages", "gates", "levels", "rounds", "close", "session", "budget"), where)
        out = dict(flow)
        stages = []
        if self.typed(flow, "stages", "list", where, required=True):
            if not flow["stages"]:
                self.err("schema.missing", f"{where}.stages", "a flow needs at least one stage")
            seen = set()
            for i, st in enumerate(flow["stages"]):
                if self.stage(f"{where}.stages[{i}]", st):
                    if st["id"] in seen:
                        self.err("stage.duplicate_id", f"{where}.{st['id']}", "stage id used twice")
                    seen.add(st["id"])
                    stages.append(st)
        ids = [s["id"] for s in stages]
        out["gates"] = self.gates(where, flow, ids)
        if self.typed(flow, "levels", "strlist", where) and levels is not None:
            for name in flow["levels"]:
                if name not in levels:
                    self.err("flow.unknown_level", f"{where}.levels", f"{name!r} is not a declared level")
        rounds = self.table(flow, "rounds", where, {"entry": "str"})
        if rounds and isinstance(rounds.get("entry"), str) and rounds["entry"] not in ids:
            self.err("flow.entry_unknown_stage", f"{where}.rounds.entry",
                     f"{rounds['entry']!r} is not a stage of this flow")
        self.table(flow, "close", where, {"requires": "strlist"})
        if self.typed(flow, "session", "str", where):
            self.enum(flow["session"], SESSIONS, f"{where}.session")
        self.table(flow, "budget", where, {"context_pct": "int", "steps": "int"})
        if "gates" not in flow:
            out.pop("gates")
        return out

    def stage(self, where, st):
        """Validate one stage. Return True if it has a usable id and skill."""
        if not isinstance(st, dict):
            self.err("schema.type", where, "a stage must be a table")
            return False
        self.keys(st, ("id", "skill", "outputs", "handoff", "checks", "read_only", "session",
                       "budget", "model"), where)
        ok = self.typed(st, "id", "str", where, required=True)
        if ok and not STAGE_ID.match(st["id"]):
            self.err("stage.bad_id", f"{where}.id", f"{st['id']!r} must match [a-z][a-z0-9_-]*")
            ok = False
        ok = self.typed(st, "skill", "str", where, required=True) and ok
        if self.typed(st, "outputs", "list", where):
            for j, o in enumerate(st["outputs"]):
                ow = f"{where}.outputs[{j}]"
                if not isinstance(o, dict):
                    self.err("schema.type", ow, "an output must be a table")
                    continue
                self.keys(o, ("path", "at", "required"), ow)
                if self.typed(o, "path", "str", ow, required=True):
                    p = o["path"]
                    if not p or p.startswith("/") or ".." in Path(p).parts:
                        self.err("output.bad_path", f"{ow}.path", f"{p!r} must be relative, without '..'")
                if self.typed(o, "at", "str", ow):
                    self.enum(o["at"], ("stage", "task"), f"{ow}.at")
                self.typed(o, "required", "bool", ow)
        self.typed(st, "handoff", "strlist", where)
        self.typed(st, "checks", "strlist", where)
        self.typed(st, "read_only", "bool", where)
        if self.typed(st, "session", "str", where):
            self.enum(st["session"], SESSIONS, f"{where}.session")
        self.table(st, "budget", where, {"context_pct": "int", "steps": "int"})
        self.typed(st, "model", "str", where)  # opaque text: passed on, never read by the core
        return ok

    def gates(self, where, flow, ids):
        out = {}
        if not self.typed(flow, "gates", "dict", where):
            return out
        used = {}
        for name, g in flow["gates"].items():
            gw = f"{where}.gates.{name}"
            if isinstance(g, str):
                m = re.fullmatch(r"after\s+(\S+)", g.strip())
                if not m:
                    self.err("schema.value", gw, f"short form must be 'after <stage>', got {g!r}")
                    continue
                g = {"after": m.group(1)}
            elif not isinstance(g, dict):
                self.err("schema.type", gw, "must be 'after <stage>' or a table")
                continue
            else:
                self.keys(g, ("after", "requires", "rebind", "label"), gw)
                self.typed(g, "requires", "strlist", gw)
                self.typed(g, "rebind", "bool", gw)
                self.typed(g, "label", "str", gw)
                if not self.typed(g, "after", "str", gw, required=True):
                    continue
            after = g["after"]
            if after not in ids:
                self.err("gate.after_unknown_stage", gw, f"after {after!r}: no such stage in this flow")
            elif after in used:
                self.err("gate.duplicate_after", gw, f"stage {after!r} already has gate {used[after]!r}")
            else:
                used[after] = name
            out[name] = g
        return out

    def cross(self, raw, levels, flows):
        """C7 rules that span flows and levels, and the C7 warnings."""
        declared = set()
        for flow in flows.values():
            if flow:
                declared.update(flow.get("gates", {}))
        listed = set()
        if levels is not None and isinstance(raw.get("levels"), dict):
            for name in levels:
                lv = raw["levels"].get(name)
                if isinstance(lv, dict) and isinstance(lv.get("gates"), list):
                    for g in lv["gates"]:
                        listed.add(g)
                        if g not in declared:
                            self.err("level.unknown_gate", f"levels.{name}.gates",
                                     f"gate {g!r} is not declared by any flow")
        for fid, flow in flows.items():
            if not flow:
                continue
            where = f"flows.{fid}"
            stages = [s for s in flow.get("stages", []) if isinstance(s, dict) and "id" in s]
            if levels is not None:
                for g in flow.get("gates", {}):
                    if g not in listed:
                        self.warn("gate.never_active", f"{where}.gates.{g}", "no level lists this gate")
            self.fresh_rules(where, flow, stages)

    def fresh_rules(self, where, flow, stages):
        ids = [s["id"] for s in stages]
        f = fresh_set(flow)
        if not f:
            if not all(s.get("read_only") is True for s in stages):
                self.err("flow.fresh_set_empty", where,
                         "no check must be fresh at ship and close; declare close.requires or "
                         "stage checks, or make every stage read_only")
        else:
            defining = [i for i, s in enumerate(stages) if set(s.get("checks") or []) & set(f)]
            entry = (flow.get("rounds") or {}).get("entry")
            if defining and entry in ids and ids.index(entry) > defining[-1]:
                self.warn("flow.entry_after_fresh", f"{where}.rounds.entry",
                          f"entry {entry!r} comes after stage {ids[defining[-1]]!r}, which records "
                          f"the fresh set; a round that changes code cannot re-run it")
        # rerun warning (spec 6.5)
        for i, s in enumerate(stages):
            for check in s.get("checks") or []:
                for later in stages[i + 1:]:
                    if later.get("read_only") is True or check in (later.get("checks") or []):
                        continue
                    self.warn("check.rerun", f"{where}.{later['id']}",
                              f"check {check!r} recorded by stage {s['id']!r} can go stale when "
                              f"later stage {later['id']!r}, which is not read_only, changes content")
