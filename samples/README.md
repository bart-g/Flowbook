# Sample projects

Two small projects for running bug, feature, task and review work on. Each one is
self-contained, uses only its language's standard library, and needs no network.

| Folder | Language | Build | Test |
|---|---|---|---|
| `inventory-py/` | Python 3.9+ | `python3 -m compileall -q inventory` | `python3 -m unittest discover -s tests -t .` |
| `textstats-js/` | JavaScript, Node 20+ | `node scripts/build.js` | `node --test` |

Each project has three open tickets in its `tickets/` folder:

| Ticket | Type | What it is |
|---|---|---|
| `BUG-1.md` | bug | A real defect in the code, with steps to reproduce. The current tests do not catch it. |
| `FEAT-2.md` | feature | A new feature with acceptance criteria that tests can check. |
| `REVIEW-3.md` | review | A change to review, in `REVIEW-3.patch`. |

## Check
```
python3 samples/check.py           # build and test each project, print the time for each
python3 samples/check.py --seeds   # also prove the seeded tickets, on temporary copies
```
Exit code 0 means every project built and passed its tests, each in less than 60 seconds,
and all of them together in less than 60 seconds.
`--seeds` also checks that each bug's repro test fails on the seeded code and passes after the
known fix, and that each review patch applies and leaves the suite green. It needs `patch`.
The check never changes the project folders.

## Make a repo from a sample
```
samples/make-repo.sh inventory-py                # a new folder under the system temp folder
samples/make-repo.sh textstats-js ~/my-textstats   # a new or empty folder; its parent must exist
cd "$(samples/make-repo.sh inventory-py)"        # it prints only the path
```
The new repo holds one commit with the sample as it is on disk, without the files it ignores and
without the answer keys. It has its own local user name and email; your git settings are neither
used nor changed. An unknown name, a destination that is not empty, or one inside this checkout
or another git repo is refused. Delete the folder when you are done.

## Answer keys
`keys/<project>/` holds what a grader needs and a worker must not see: the root cause and fix of
each bug, a repro test, and the known findings of each review. Keep `keys/` out of any copy of a
project that a worker runs in; `make-repo.sh` does.
