"""T09 outbox, the CLI kinds: `record draft` (under T08's verb) and `human post` (under T07's verb).

The verb modules are not in this task, so each test builds its own parser, as the layout contract
says. The human channel is T07: the test stands in for T07's verb by calling `human_action` with a
human context, which is what T07 hands over after its channel check.
"""

import argparse
import contextlib
import hashlib
import io
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(__file__))

import record_helpers as h  # noqa: E402
from flowbook import ops, project  # noqa: E402


def sha(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def parser():
    from flowbook.human_kinds import post
    from flowbook.record_kinds import draft
    p = argparse.ArgumentParser(prog="flowbook")
    verbs = p.add_subparsers(dest="verb", required=True)
    rec = verbs.add_parser("record").add_subparsers(dest="kind", required=True)
    draft.register(rec)
    hum = verbs.add_parser("human").add_subparsers(dest="kind", required=True)
    post.register(hum)
    return p


class Kinds(unittest.TestCase):
    def setUp(self):
        self.p = h.TempProject()
        self.p.__enter__()
        self.root, self.cfg, self.repos = self.p.root, self.p.cfg, self.p.repos
        patcher = mock.patch.object(project, "load_project",
                                    lambda cwd=None: (self.root, self.cfg))
        patcher.start()
        self.addCleanup(patcher.stop)
        self.m = h.ctx(self.root, self.cfg, h.MANAGER)
        self.hu = h.ctx(self.root, self.cfg, h.HUMAN, channel="tty")
        h.new_task(self.m, "T1", self.repos)

    def tearDown(self):
        self.p.__exit__(None, None, None)

    def call(self, fn, *a):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = fn(*a)
        return code, out.getvalue(), err.getvalue()

    def cli(self, actor, *argv):
        env = {"FLOWBOOK_ACTOR": actor} if actor else {}
        with mock.patch.dict(os.environ, env, clear=False):
            if not actor:
                os.environ.pop("FLOWBOOK_ACTOR", None)
            args = parser().parse_args(list(argv))
            return self.call(args.func, args)

    def human(self, ctx, *argv):
        """Stands in for T07's `human` verb: the channel check passed, `ctx` is the human."""
        args = parser().parse_args(["human", *argv])
        return self.call(args.human_action, ctx, args)

    def stage_draft(self, rel, text):
        p = os.path.join(self.root, ".flowbook", "staging", "T1", rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w") as f:
            f.write(text)

    def states(self):
        return {int(n): o["state"] for n, o in ops.load(self.m, "T1")["outbox"].items()}

    def three_drafts(self):
        for i, text in enumerate(["one\n", "two\n", "three\n"], 1):
            self.stage_draft(f"c{i}.md", text)
            code, out, err = self.cli("worker:fb-w1", "record", "draft", "T1", f"c{i}.md",
                                      "--target", "change-request-comment")
            self.assertEqual(code, 0, err)
            self.assertIn(f"draft {i}", out)

    # ---------------------------------------------------------------- record draft

    def test_record_draft_numbers_drafts(self):
        self.three_drafts()
        self.assertEqual(self.states(), {1: "drafted", 2: "drafted", 3: "drafted"})

    def test_record_draft_has_no_hash_or_path_option(self):
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            parser().parse_args(["record", "draft", "T1", "c.md", "--target", "x",
                                 "--sha256", "f" * 64])

    def test_record_draft_refused_path_exits_2(self):
        code, _, err = self.cli("worker:fb-w1", "record", "draft", "T1", "../x.md",
                                "--target", "c")
        self.assertEqual(code, 2)
        self.assertIn("refused", err)

    # ---------------------------------------------------------------- human post

    def test_human_post_1_3_approves_exactly_those_two(self):
        """AC1, word for word: `wf human post 1 3` approves exactly those two."""
        self.three_drafts()
        code, out, err = self.human(self.hu, "post", "T1", "1", "3")
        self.assertEqual(code, 0, err)
        self.assertEqual(self.states(), {1: "approved", 2: "drafted", 3: "approved"})
        ev = h.read_events(self.root, "T1")[-1]
        self.assertEqual(ev["data"]["drafts"], [{"n": 1, "sha256": sha("one\n")},
                                                {"n": 3, "sha256": sha("three\n")}])
        self.assertIn("approved drafts 1, 3", out)

    def test_human_post_without_numbers_is_refused(self):
        self.three_drafts()
        for argv in (["post", "T1"], ["post", "T1", "yes"], ["post", "T1", "y"],
                     ["post", "T1", "1", "yes"]):
            with self.subTest(argv=argv):
                code, _, err = self.human(self.hu, *argv)
                self.assertEqual(code, 2)
                self.assertIn("refused", err)
        self.assertEqual(self.states(), {1: "drafted", 2: "drafted", 3: "drafted"})

    def test_human_post_with_an_agent_context_is_refused(self):
        self.three_drafts()
        code, _, err = self.human(self.m, "post", "T1", "1")
        self.assertEqual(code, 2)
        self.assertEqual(self.states(), {1: "drafted", 2: "drafted", 3: "drafted"})

    def test_human_post_without_the_human_channel_refuses(self):
        """AC4: until T07 supplies the channel, the plain command approves nothing, whatever the
        environment says."""
        self.three_drafts()
        for actor in (None, "manager:mgr", "worker:fb-w1"):
            with self.subTest(actor=actor):
                code, _, err = self.cli(actor, "human", "post", "T1", "1")
                self.assertEqual(code, 2)
                self.assertIn("human channel", err)
        self.assertEqual(self.states(), {1: "drafted", 2: "drafted", 3: "drafted"})

    def test_human_post_has_no_flags(self):
        """AC4: no flag lets an agent approve. The only inputs are the task and the numbers."""
        from flowbook.human_kinds import post
        sub = argparse.ArgumentParser().add_subparsers()
        post.register(sub)
        p = sub.choices["post"]
        opts = [a.option_strings for a in p._actions if a.option_strings]
        self.assertEqual(opts, [["-h", "--help"]])
        with open(post.__file__) as f:
            self.assertNotIn("environ", f.read())


if __name__ == "__main__":
    unittest.main()
