"""`flowbook init`: write the default config and flows, and set up the records folder.

Dry run by default: it prints what it would write. `--write` writes. It never overwrites a file.
Files written (spec sections 0, 2.1, 11.2 and C9): `.flowbook/config.toml`,
`.flowbook/flows/<id>.toml` for each default flow, and the records folder with its `.gitignore`,
made its own git repo. The project's own `.gitignore` is not changed; init prints the lines to add.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

from flowbook import config, invariants

TEMPLATES = Path(__file__).resolve().parent.parent / "templates"


def register(subparsers):
    p = subparsers.add_parser("init", help="write default config and flows (dry run unless --write)")
    p.add_argument("--dir", default=".", help="project folder (default: current folder)")
    p.add_argument("--write", action="store_true", help="write the files; without it nothing changes")
    p.set_defaults(func=run)


def planned_files(project: Path):
    """Return [(target path, content)] in write order."""
    base = project / config.CONFIG_DIR
    files = [(base / config.CONFIG_FILE, (TEMPLATES / "config.toml").read_text(encoding="utf-8"))]
    for tpl in sorted((TEMPLATES / "flows").glob("*.toml")):
        files.append((base / config.FLOWS_DIR / tpl.name, tpl.read_text(encoding="utf-8")))
    records = project / config.DEFAULTS["records"]["path"]
    files.append((records / ".gitignore", "\n".join(invariants.RECORDS_IGNORE) + "\n"))
    return files


def run(args) -> int:
    project = Path(args.dir).resolve()
    write = args.write
    print(("Writing" if write else "Dry run: would write") + f" into {project}")
    for target, content in planned_files(project):
        rel = target.relative_to(project)
        if target.exists():
            print(f"  exists, kept: {rel}")
            continue
        print(f"  {'wrote' if write else 'write'}: {rel}")
        if write:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(content, encoding="utf-8")
    records = project / config.DEFAULTS["records"]["path"]
    rel = records.relative_to(project)
    if (records / ".git").exists():
        print(f"  exists, kept: {rel} git repo")
    else:
        print(f"  {'made' if write else 'make'}: {rel} its own git repo")
        if write:
            done = subprocess.run(["git", "init", "-q", str(records)], capture_output=True, text=True)
            if done.returncode != 0:
                print(f"  error: git init failed: {done.stderr.strip()}")
                return 1
    staging = config.DEFAULTS["records"]["staging"]
    print("The project's .gitignore must list these folders (init does not change it):")
    print(f"  {rel}/\n  {staging}/")
    if not write:
        print("Nothing was written. Run again with --write.")
    return 0
