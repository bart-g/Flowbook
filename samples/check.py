#!/usr/bin/env python3
"""Build and test every sample project and print the time for each.

Usage:
    python3 samples/check.py           # build + test each sample, timed
    python3 samples/check.py --seeds   # also prove the seeded tickets (not timed against the limit)

Exit code 0 when every sample builds and passes its tests in less than LIMIT_SECONDS, and all
samples together also take less than LIMIT_SECONDS (and, with --seeds, every seed check
holds). Exit code 1 otherwise.

Standard library only. No network. The samples are never changed: --seeds works on temporary
copies, and Python byte-code goes to a temporary folder.
"""

import argparse
import os
import shutil
import subprocess
import sys
import tempfile
import time

LIMIT_SECONDS = 60
STEP_TIMEOUT = 120
HERE = os.path.dirname(os.path.abspath(__file__))
KEYS = os.path.join(HERE, "keys")


def python_cmd(*args):
    return [sys.executable, *args]


def node_cmd(*args):
    return ["node", *args]


SAMPLES = [
    {
        "name": "inventory-py",
        "language": "Python",
        "tool": sys.executable,
        "build": python_cmd("-m", "compileall", "-q", "inventory"),
        "test": python_cmd("-m", "unittest", "discover", "-s", "tests", "-t", "."),
        # Seed checks. {sample} is the path of a temporary copy of the sample.
        "repro": python_cmd(os.path.join(KEYS, "inventory-py", "bug_repro_test.py")),
        "repro_env": {"PYTHONPATH": "{sample}"},
        "fix_patch": os.path.join(KEYS, "inventory-py", "BUG-1-fix.patch"),
        "assert_marker": "AssertionError",
    },
    {
        "name": "textstats-js",
        "language": "JavaScript (Node)",
        "tool": "node",
        "build": node_cmd("scripts/build.js"),
        "test": node_cmd("--test"),
        "repro": node_cmd("--test", os.path.join(KEYS, "textstats-js", "bug-repro.test.js")),
        "repro_env": {"TEXTSTATS_SRC": os.path.join("{sample}", "src", "textstats.js")},
        "fix_patch": os.path.join(KEYS, "textstats-js", "BUG-1-fix.patch"),
        "assert_marker": "ERR_ASSERTION",
    },
]


def run(cmd, cwd, env):
    """Run a command. Return (ok, seconds, output)."""
    start = time.monotonic()
    try:
        result = subprocess.run(
            cmd, cwd=cwd, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, timeout=STEP_TIMEOUT,
        )
        ok, output = result.returncode == 0, result.stdout
    except subprocess.TimeoutExpired:
        ok, output = False, f"timed out after {STEP_TIMEOUT} s"
    except OSError as exc:
        ok, output = False, str(exc)
    return ok, time.monotonic() - start, output


def base_env(cache_dir):
    env = dict(os.environ)
    env["PYTHONPYCACHEPREFIX"] = cache_dir
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["NODE_DISABLE_COLORS"] = "1"
    env["NO_COLOR"] = "1"
    return env


def show_failure(output):
    for line in output.rstrip().splitlines()[-20:]:
        print(f"    | {line}")


def check_sample(sample, env):
    """Build and test one sample in place. Return (passed, seconds)."""
    cwd = os.path.join(HERE, sample["name"])
    if shutil.which(sample["tool"]) is None:
        print(f"{sample['name']:<14} FAIL  {sample['tool']} not found on PATH")
        return False, 0.0
    build_ok, build_s, build_out = run(sample["build"], cwd, env)
    test_ok, test_s, test_out = (False, 0.0, "") if not build_ok else run(sample["test"], cwd, env)
    total = build_s + test_s
    in_time = total < LIMIT_SECONDS
    ok = build_ok and test_ok and in_time
    print(
        f"{sample['name']:<14} {'PASS' if ok else 'FAIL'}  "
        f"build {build_s:6.2f} s  test {test_s:6.2f} s  total {total:6.2f} s  "
        f"({sample['language']})"
    )
    if not build_ok:
        print("  build failed:")
        show_failure(build_out)
    elif not test_ok:
        print("  tests failed:")
        show_failure(test_out)
    elif not in_time:
        print(f"  took {total:.2f} s, limit is under {LIMIT_SECONDS} s")
    return ok, total


def copy_sample(sample, tmp, label):
    dest = os.path.join(tmp, f"{sample['name']}-{label}")
    shutil.copytree(os.path.join(HERE, sample["name"]), dest)
    return dest


def apply_patch(patch_file, cwd, env):
    return run(["patch", "-p1", "--forward", "--batch", "--fuzz=0", "-i", patch_file], cwd, env)


def expect(label, ok, wanted, output):
    good = ok == wanted
    print(f"  {'ok  ' if good else 'FAIL'}  {label}")
    if not good:
        show_failure(output)
    return good


def check_seeds(sample, env, tmp):
    """Prove the seeded tickets on temporary copies. Return True when every check holds."""
    print(f"{sample['name']}:")
    results = []

    def repro(copy):
        extra = {k: v.format(sample=copy) for k, v in sample["repro_env"].items()}
        return run(sample["repro"], copy, {**env, **extra})

    # BUG-1: the repro test fails on the seeded code and passes after the known fix.
    seeded = copy_sample(sample, tmp, "seeded")
    ok, _, out = repro(seeded)
    # It must fail on an assertion, not on an import error or a missing tool.
    failed_on_assert = not ok and sample["assert_marker"] in out
    results.append(expect("BUG-1 repro test fails on an assertion on the seeded code",
                          failed_on_assert, True, out))
    fixed = copy_sample(sample, tmp, "fixed")
    ok, _, out = apply_patch(sample["fix_patch"], fixed, env)
    results.append(expect("BUG-1 known fix applies", ok, True, out))
    ok, _, out = repro(fixed)
    results.append(expect("BUG-1 repro test passes after the fix", ok, True, out))
    ok, _, out = run(sample["test"], fixed, env)
    results.append(expect("suite still passes after the fix", ok, True, out))

    # REVIEW-3: the patch applies to a clean copy, and the patched copy builds and tests green
    # (the findings are for a reviewer to catch, not for the suite).
    reviewed = copy_sample(sample, tmp, "review")
    patch_file = os.path.join(reviewed, "tickets", "REVIEW-3.patch")
    ok, _, out = apply_patch(patch_file, reviewed, env)
    results.append(expect("REVIEW-3 patch applies cleanly", ok, True, out))
    ok, _, out = run(sample["build"], reviewed, env)
    if ok:
        ok, _, out = run(sample["test"], reviewed, env)
    results.append(expect("patched copy builds and passes its suite", ok, True, out))

    # Each sample has exactly the three seeded tickets.
    tickets = sorted(
        f for f in os.listdir(os.path.join(HERE, sample["name"], "tickets")) if f.endswith(".md")
    )
    wanted = ["BUG-1.md", "FEAT-2.md", "REVIEW-3.md"]
    results.append(expect(f"tickets are {', '.join(wanted)}", tickets == wanted, True, str(tickets)))
    return all(results)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--seeds", action="store_true", help="also prove the seeded tickets")
    args = parser.parse_args(argv)

    with tempfile.TemporaryDirectory(prefix="sample-check-") as tmp:
        env = base_env(os.path.join(tmp, "pycache"))
        print(f"Build and test, limit under {LIMIT_SECONDS} s per sample and for all together")
        results = [check_sample(sample, env) for sample in SAMPLES]
        combined = sum(seconds for _, seconds in results)
        combined_ok = combined < LIMIT_SECONDS
        print(f"{'all samples':<14} {'PASS' if combined_ok else 'FAIL'}  total {combined:6.2f} s")
        ok = all(passed for passed, _ in results) and combined_ok
        if args.seeds:
            if shutil.which("patch") is None:
                print("seed checks need the 'patch' command, not found on PATH")
                ok = False
            else:
                print("\nSeed checks (on temporary copies)")
                ok = all([check_seeds(sample, env, tmp) for sample in SAMPLES]) and ok
    print(f"\nRESULT: {'PASS' if ok else 'FAIL'}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
