"""T28: the watcher's screen classifier on recorded screens and on the worker report forms.

tests/fixtures/screens holds the 74 screens recorded in the T02 spike (Herdr 0.9.0, Claude Code
2.1.337) and two screen tails from the T14 live runs (Claude Code 2.1.351), user and host masked.
labels.tsv gives the truth for each, from the T02 trial tables (dialog on screen yes or no) and the
T02 long-tool-call samples (working, background, idle). No recorded screen shows a worker report,
so the gate and question forms are written here from the worker protocol (skills/worker/SKILL.md).
"""

import csv
import os
import unittest
from collections import Counter

from flowbook.adapters.watch import CLASSES, classify

HERE = os.path.dirname(__file__)
SCREENS = os.path.join(HERE, "fixtures", "screens")


def recorded():
    with open(os.path.join(SCREENS, "labels.tsv"), encoding="utf-8") as f:
        rows = list(csv.DictReader(f, delimiter="\t"))
    for row in rows:
        with open(os.path.join(SCREENS, row["file"]), encoding="utf-8") as f:
            yield row["file"], row["label"], f.read()


def idle_screen():
    with open(os.path.join(SCREENS, "r2-quiet-end.txt"), encoding="utf-8") as f:
        return f.read()


BOX = ("─" * 40 + "\n❯ \n" + "─" * 40 + "\n  Haiku 5.5  repo  ⎇ main\n  ⏸ manual mode on\n")


def turn(*lines):
    """A screen whose last turn printed `lines`, then the empty input box."""
    return ("❯ Run the stage.\n\n⏺ Bash(flowbook stage done T1)\n  ⎿  T1: stage done\n\n"
            + "\n".join(lines) + "\n\n✻ Worked for 12s · done 9:30 AM\n" + BOX)


class Recorded(unittest.TestCase):
    def test_every_recorded_screen(self):
        hits, misses = Counter(), []
        rows = list(recorded())
        for name, label, text in rows:
            got = classify(text)
            if got == label:
                hits[label] += 1
            else:
                misses.append((name, label, got))
        print(f"\n[T28 classifier] {len(rows)} recorded screens: {sum(hits.values())} hit, "
              f"{len(misses)} miss; by class {dict(sorted(hits.items()))}; misses {misses}")
        self.assertEqual(len(rows), 76)
        self.assertEqual(misses, [])

    def test_labels_cover_the_classes_seen(self):
        labels = {label for _, label, _ in recorded()}
        self.assertEqual(labels, {"permission", "survey", "working", "background", "idle", "unknown"})
        self.assertLessEqual(labels, set(CLASSES))


class Forms(unittest.TestCase):
    def test_gate_by_status_waiting(self):
        self.assertEqual(classify(turn("STATUS: waiting", "DONE: plan written", "NEXT: the plan gate")),
                         "gate")

    def test_gate_by_cli_line(self):
        self.assertEqual(classify(turn("T1: stage done; gate requested: plan", "STATUS: done",
                                       "DONE: x", "NEXT: y")), "gate")

    def test_gate_by_gate_line(self):
        self.assertEqual(classify(turn("STATUS: Waiting", "GATE: PLAN (Plan)", "DONE: x",
                                       "NEXT: y")), "gate")

    def test_question_by_status_blocked(self):
        self.assertEqual(classify(turn("STATUS: blocked", "DONE: question 1 recorded",
                                       "NEXT: answer question 1")), "question")

    def test_done_report_is_plain_idle(self):
        self.assertEqual(classify(turn("STATUS: done", "DONE: tests pass", "NEXT: review")), "idle")

    def test_an_unknown_status_value_is_unknown(self):
        for value in ("frobbed", "waitingish", "", "???", "**"):
            self.assertEqual(classify(turn("STATUS: " + value, "DONE: x", "NEXT: y")), "unknown",
                             repr(value))
        self.assertEqual(classify(turn("STATUS: waiting (plan)", "DONE: x")), "gate")

    def test_only_the_last_turn_counts(self):
        old = turn("STATUS: waiting", "GATE: plan", "DONE: x", "NEXT: y").replace(BOX, "")
        screen = old + "\n❯ The gate is approved. Go on.\n\n⏺ ok\n\n" + turn("STATUS: done",
                                                                            "DONE: a", "NEXT: b")
        self.assertEqual(classify(screen), "idle")

    def test_report_with_the_output_bullet(self):
        screen = ("❯ Run the stage.\n\n⏺ STATUS: waiting\n  DONE: plan\n  NEXT: gate\n\n"
                  "✻ Worked for 3s\n" + BOX)
        self.assertEqual(classify(screen), "gate")

    def test_a_report_inside_the_prompt_is_not_the_agent_s(self):
        screen = ("❯ Go on. End with the report, for example:\n  STATUS: waiting\n  GATE: plan\n\n"
                  "⏺ Done.\n\n✻ Worked for 3s\n" + BOX)
        self.assertEqual(classify(screen), "idle")

    def test_a_turn_with_no_output_is_idle(self):
        self.assertEqual(classify("❯ STATUS: blocked\n  STATUS: blocked\n" + BOX), "idle")

    def test_a_gate_line_quoted_in_tool_output_is_not_a_gate(self):
        screen = ("❯ Go on.\n\n⏺ Read(T1.md)\n  ⎿  STATUS: waiting\n     GATE: plan\n\n"
                  "⏺ STATUS: done\n  DONE: read it\n  NEXT: review\n\n✻ Worked for 3s\n" + BOX)
        self.assertEqual(classify(screen), "idle")

    def test_trust_dialog(self):
        from flowbook.adapters.herdr_fake import SCREENS as FAKE
        self.assertEqual(classify(FAKE["trust"]), "trust")

    def test_unnamed_dialog(self):
        self.assertEqual(classify("Pick one\n❯ 1. A\n  2. B\nEnter to confirm · Esc to cancel"),
                         "dialog")

    def test_background_wins_over_a_report(self):
        screen = turn("STATUS: done", "DONE: x", "NEXT: y").replace(
            "⏸ manual mode on", "⏸ manual mode on · 2 shells · ↓ to manage")
        self.assertEqual(classify(screen), "background")

    def test_unknown_is_never_guessed(self):
        for text in (None, "", "   \n", "% ", "user@host a % ls\nfoo bar\n",
                     "─" * 20 + "\n❯ zsh: killed     claude\nuser@host a %\n"):
            self.assertEqual(classify(text), "unknown", repr(text))

    def test_report_in_the_input_box_is_not_a_report(self):
        screen = idle_screen().replace("❯\n", "❯ STATUS: waiting\n", 1)
        self.assertNotEqual(classify(screen), "gate")


if __name__ == "__main__":
    unittest.main()
