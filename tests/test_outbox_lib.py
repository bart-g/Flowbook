"""T09 outbox, the library: numbered drafts, approval by numbers, hashes the CLI computes itself."""

import ast
import hashlib
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(__file__))

import record_helpers as h  # noqa: E402
from flowbook import events as E  # noqa: E402
from flowbook import ops  # noqa: E402
from flowbook.machine import Refused  # noqa: E402

FLOWBOOK = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "flowbook")


def sha(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


class OutboxBase(unittest.TestCase):
    def setUp(self):
        from flowbook import outbox
        self.ob = outbox
        self.p = h.TempProject()
        self.p.__enter__()
        self.root, self.cfg, self.repos = self.p.root, self.p.cfg, self.p.repos
        self.m = h.ctx(self.root, self.cfg, h.MANAGER)
        self.w = h.ctx(self.root, self.cfg, h.WORKER)
        self.hu = h.ctx(self.root, self.cfg, h.HUMAN, channel="tty")
        self.cli = h.ctx(self.root, self.cfg, E.CLI_ACTOR)
        h.new_task(self.m, "T1", self.repos)

    def tearDown(self):
        self.p.__exit__(None, None, None)

    def staging(self):
        return os.path.join(self.root, ".flowbook", "staging", "T1")

    def write_draft(self, rel, text):
        p = os.path.join(self.staging(), rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w") as f:
            f.write(text)
        return p

    def draft(self, text, rel=None, ctx=None, target="change-request-comment"):
        rel = rel or f"draft-{sha(text)[:8]}.md"
        self.write_draft(rel, text)
        return self.ob.add(ctx or self.w, "T1", rel, target)

    def outbox_file(self, n):
        return os.path.join(self.root, ".flowbook", "records", "tasks", "T1", "outbox", f"{n}.md")

    def states(self):
        return {int(n): o["state"] for n, o in ops.load(self.m, "T1")["outbox"].items()}

    def events(self):
        return h.read_events(self.root, "T1")


class NumberedDrafts(OutboxBase):
    """AC2 numbered drafts; AC3.1 the CLI reads, hashes, scans and copies the draft itself."""

    def test_drafts_are_numbered_from_one_and_copied(self):
        texts = ["first comment\n", "second comment\n", "third comment\n"]
        for i, text in enumerate(texts, 1):
            ev = self.draft(text)
            self.assertEqual(ev["type"], "outbox.drafted")
            self.assertEqual(ev["data"], {"n": i, "path": f"outbox/{i}.md", "sha256": sha(text),
                                          "target": "change-request-comment"})
            with open(self.outbox_file(i), "rb") as f:
                self.assertEqual(f.read(), text.encode("utf-8"))
        self.assertEqual(self.states(), {1: "drafted", 2: "drafted", 3: "drafted"})

    def test_numbers_are_never_reused_after_withdraw(self):
        self.draft("a\n")
        ops.append(self.w, "T1", "outbox.withdrawn", {"n": 1, "reason": "wrong"})
        self.assertEqual(self.draft("a again\n")["data"]["n"], 2)

    def test_same_file_twice_is_two_numbers(self):
        self.draft("same\n", rel="c.md")
        self.write_draft("c.md", "changed\n")
        ev = self.ob.add(self.w, "T1", "c.md", "comment")
        self.assertEqual((ev["data"]["n"], ev["data"]["sha256"]), (2, sha("changed\n")))

    def test_draft_in_a_stage_attempt_subfolder(self):
        ev = self.draft("x\n", rel="review-1/comment.md")
        self.assertEqual(ev["data"]["path"], "outbox/1.md")

    def test_append_refuses_outbox_drafted(self):
        """AC3.2 (T06 N4): a caller cannot write outbox.drafted with its own sha256 or path."""
        with self.assertRaises(Refused):
            ops.append(self.w, "T1", "outbox.drafted",
                       {"n": 1, "path": "outbox/1.md", "sha256": "f" * 64, "target": "c"})
        self.assertNotIn("outbox.drafted", [e["type"] for e in self.events()])

    def test_add_takes_no_hash_or_path_from_the_caller(self):
        import inspect
        params = set(inspect.signature(self.ob.add).parameters)
        self.assertEqual(params, {"ctx", "task", "file", "target"})

    def test_scan_hit_refuses_and_leaves_no_trace(self):
        self.cfg["data_rules"] = [{"name": "ticket", "pattern": r"PAT-\d+"}]
        c = h.ctx(self.root, self.cfg, h.WORKER)
        self.write_draft("c.md", "see PAT-123\n")
        n_before = len(self.events())
        with self.assertRaises(Refused):
            self.ob.add(c, "T1", "c.md", "comment")
        self.assertEqual(len(self.events()), n_before)
        self.assertFalse(os.path.exists(self.outbox_file(1)))

    def test_bad_paths_are_refused(self):
        """AC3.4: absolute, `..`, a link file, a linked folder on the way."""
        self.write_draft("ok.md", "ok\n")
        outside = os.path.join(self.root, "outside.md")
        with open(outside, "w") as f:
            f.write("outside\n")
        os.symlink(outside, os.path.join(self.staging(), "link.md"))
        os.makedirs(os.path.join(self.root, "elsewhere"))
        with open(os.path.join(self.root, "elsewhere", "d.md"), "w") as f:
            f.write("d\n")
        os.symlink(os.path.join(self.root, "elsewhere"), os.path.join(self.staging(), "dir"))
        for bad in (os.path.join(self.staging(), "ok.md"), "../T1/ok.md", "sub/../ok.md",
                    "link.md", "dir/d.md", "missing.md", "", "."):
            with self.subTest(path=bad), self.assertRaises(Refused):
                self.ob.add(self.w, "T1", bad, "comment")
        self.assertEqual(self.states(), {})

    def test_linked_task_staging_folder_is_refused(self):
        os.makedirs(os.path.join(self.root, "fake"))
        with open(os.path.join(self.root, "fake", "c.md"), "w") as f:
            f.write("c\n")
        os.makedirs(os.path.dirname(self.staging()), exist_ok=True)
        os.symlink(os.path.join(self.root, "fake"), self.staging())
        with self.assertRaises(Refused):
            self.ob.add(self.w, "T1", "c.md", "comment")

    def test_empty_draft_is_refused(self):
        self.write_draft("e.md", "")
        with self.assertRaises(Refused):
            self.ob.add(self.w, "T1", "e.md", "comment")

    def test_target_is_required(self):
        self.write_draft("c.md", "c\n")
        with self.assertRaises(Refused):
            self.ob.add(self.w, "T1", "c.md", "")

    def test_other_worker_is_refused(self):
        other = h.ctx(self.root, self.cfg, {"kind": "worker", "id": "fb-other"})
        self.write_draft("c.md", "c\n")
        with self.assertRaises(Refused):
            self.ob.add(other, "T1", "c.md", "comment")

    def test_unknown_task_is_refused(self):
        with self.assertRaises(Refused):
            self.ob.add(self.w, "T9", "c.md", "comment")


class ApprovalByNumbers(OutboxBase):
    """AC1, AC2: the human names the numbers; exactly those are approved."""

    def setUp(self):
        super().setUp()
        self.texts = {1: "one\n", 2: "two\n", 3: "three\n"}
        for n in (1, 2, 3):
            self.draft(self.texts[n])

    def test_approve_1_3_approves_exactly_those_two(self):
        ev = self.ob.approve(self.hu, "T1", ["1", "3"])
        self.assertEqual(ev["type"], "outbox.approved")
        self.assertEqual(ev["channel"], "tty")
        self.assertEqual(ev["actor"], h.HUMAN)
        self.assertEqual(ev["data"], {"drafts": [{"n": 1, "sha256": sha("one\n")},
                                                 {"n": 3, "sha256": sha("three\n")}]})
        self.assertEqual(self.states(), {1: "approved", 2: "drafted", 3: "approved"})

    def test_numbers_are_sorted(self):
        ev = self.ob.approve(self.hu, "T1", ["3", "1"])
        self.assertEqual([d["n"] for d in ev["data"]["drafts"]], [1, 3])

    def test_a_yes_without_numbers_is_refused(self):
        for tokens in ([], ["yes"], ["y"], ["all"], ["1", "yes"], ["1,3"], ["0"], ["-1"],
                       ["1.0"], [" "], ["1", "1"]):
            with self.subTest(tokens=tokens), self.assertRaises(Refused):
                self.ob.approve(self.hu, "T1", tokens)
        self.assertNotIn("outbox.approved", [e["type"] for e in self.events()])

    def test_unknown_number_refuses_the_whole_approval(self):
        with self.assertRaises(Refused):
            self.ob.approve(self.hu, "T1", ["1", "9"])
        self.assertEqual(self.states(), {1: "drafted", 2: "drafted", 3: "drafted"})

    def test_already_approved_or_withdrawn_is_refused(self):
        self.ob.approve(self.hu, "T1", ["1"])
        with self.assertRaises(Refused):
            self.ob.approve(self.hu, "T1", ["1", "2"])
        ops.append(self.w, "T1", "outbox.withdrawn", {"n": 3, "reason": "no"})
        with self.assertRaises(Refused):
            self.ob.approve(self.hu, "T1", ["3"])
        self.assertEqual(self.states(), {1: "approved", 2: "drafted", 3: "withdrawn"})


class HumanOnly(OutboxBase):
    """AC4: approval is reached only with a human actor on a human channel."""

    def setUp(self):
        super().setUp()
        self.draft("one\n")

    def test_agents_cannot_approve(self):
        for c in (self.w, self.m, self.cli,
                  h.ctx(self.root, self.cfg, h.MANAGER, channel="tty"),
                  h.ctx(self.root, self.cfg, h.HUMAN, channel="agent")):
            with self.subTest(actor=c.actor, channel=c.channel), self.assertRaises(Refused):
                self.ob.approve(c, "T1", ["1"])
        self.assertEqual(self.states(), {1: "drafted"})

    def test_append_by_an_agent_cannot_approve(self):
        for c in (self.w, self.m):
            with self.assertRaises(Refused):
                ops.append(c, "T1", "outbox.approved",
                           {"drafts": [{"n": 1, "sha256": sha("one\n")}]})

    def test_code_channel_is_a_human_channel(self):
        c = h.ctx(self.root, self.cfg, h.HUMAN, channel="code")
        self.ob.approve(c, "T1", ["1"])
        self.assertEqual(self.states(), {1: "approved"})


class ChangedAfterDraftOrApproval(OutboxBase):
    """AC3.3 and AC5: the on-disk SHA-256 of outbox/<n>.md is compared with the drafted one."""

    def setUp(self):
        super().setUp()
        self.draft("one\n")
        self.draft("two\n")

    def tamper(self, n, text="tampered\n"):
        with open(self.outbox_file(n), "w") as f:
            f.write(text)

    def test_changed_before_approval_refuses_approval(self):
        self.tamper(1)
        with self.assertRaises(Refused):
            self.ob.approve(self.hu, "T1", ["1", "2"])
        self.assertEqual(self.states(), {1: "drafted", 2: "drafted"})

    def test_append_approval_with_drafted_sha_but_changed_file_is_refused(self):
        self.tamper(1)
        with self.assertRaises(Refused):
            ops.append(self.hu, "T1", "outbox.approved",
                       {"drafts": [{"n": 1, "sha256": sha("one\n")}]})

    def test_deleted_file_refuses_approval(self):
        os.remove(self.outbox_file(2))
        with self.assertRaises(Refused):
            self.ob.approve(self.hu, "T1", ["2"])

    def test_changed_after_approval_is_no_longer_approved(self):
        self.ob.approve(self.hu, "T1", ["1", "2"])
        self.tamper(1)
        rows = {r["n"]: r["state"] for r in self.ob.status(self.m, "T1")}
        self.assertEqual(rows, {1: "changed", 2: "approved"})
        with self.assertRaises(Refused):      # the post is refused (§8.9)
            ops.append(self.cli, "T1", "outbox.posted",
                       {"n": 1, "sha256": sha("one\n"), "ref": "x"})
        with self.assertRaises(Refused):
            ops.append(self.cli, "T1", "outbox.posted",
                       {"n": 1, "sha256": sha("tampered\n"), "ref": "x"})
        ops.append(self.cli, "T1", "outbox.posted", {"n": 2, "sha256": sha("two\n"), "ref": "x"})
        self.assertEqual(self.states(), {1: "approved", 2: "posted"})

    def test_restored_file_is_approved_again(self):
        self.ob.approve(self.hu, "T1", ["1"])
        self.tamper(1)
        self.tamper(1, "one\n")
        self.assertEqual(self.ob.status(self.m, "T1")[0]["state"], "approved")

    def test_status_lists_every_draft(self):
        rows = self.ob.status(self.m, "T1")
        self.assertEqual(rows, [
            {"n": 1, "target": "change-request-comment", "state": "drafted",
             "path": "outbox/1.md", "sha256": sha("one\n")},
            {"n": 2, "target": "change-request-comment", "state": "drafted",
             "path": "outbox/2.md", "sha256": sha("two\n")}])


class NothingPosts(unittest.TestCase):
    """AC6 and AC7: the outbox code posts nothing and imports only the standard library."""

    FILES = ["outbox.py", "record_kinds/draft.py", "human_kinds/post.py"]

    def imports(self, rel):
        with open(os.path.join(FLOWBOOK, rel)) as f:
            tree = ast.parse(f.read())
        out = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                out |= {a.name.split(".")[0] for a in node.names}
            elif isinstance(node, ast.ImportFrom) and node.level == 0:
                out.add(node.module.split(".")[0])
        return out

    def test_no_network_or_process_modules(self):
        banned = {"socket", "urllib", "http", "subprocess", "smtplib", "ftplib", "requests"}
        for rel in self.FILES:
            with self.subTest(file=rel):
                self.assertFalse(self.imports(rel) & banned)

    def test_standard_library_only(self):
        for rel in self.FILES:
            with self.subTest(file=rel):
                for name in self.imports(rel) - {"flowbook"}:
                    self.assertIn(name, sys.stdlib_module_names)

    def test_no_outbox_posted_written_by_the_outbox_code(self):
        for rel in self.FILES:
            with open(os.path.join(FLOWBOOK, rel)) as f:
                self.assertNotIn("outbox.posted", f.read(), rel)


if __name__ == "__main__":
    unittest.main()
