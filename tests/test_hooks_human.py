"""T16 AC6 and decision M2-1: the `human` rule. Built variant: a `human` call that carries
`--code <value>` passes, every other `human` call is denied. The other variant (deny the whole
verb, spec §11.2 before M2-1) is tested too, so either answer is a one-line change."""

import unittest
from unittest import mock

from flowbook.hooks import rule_human
from hooks_fixture import HookBase


class BuiltVariant(HookBase):
    def test_constant_is_the_m2_1_answer(self):
        self.assertTrue(rule_human.ALLOW_RELAYED_CODE)

    def test_human_without_code_denied(self):
        for cmd in ("flowbook human approve T1 plan", "flowbook human lower T1 L1",
                    "flowbook human post T1 1", "flowbook human cancel T1 --reason x",
                    "python3 -m flowbook human approve T1 plan", "wf human approve T1 plan",
                    "/opt/flowbook/bin/flowbook human approve T1 plan"):
            with self.subTest(cmd=cmd):
                self.assertDenied(cmd, "human")

    def test_human_with_code_allowed(self):
        self.assertAllowed("flowbook human approve T1 plan --code ABCD-EFGH-JKLM-NPQR")
        self.assertAllowed("flowbook human approve T1 plan --code=ABCD-EFGH-JKLM-NPQR")
        self.assertAllowed("flowbook human --code ABCD approve T1 plan")

    def test_edge_empty_value(self):
        self.assertDenied("flowbook human approve T1 plan --code ''")
        self.assertDenied("flowbook human approve T1 plan --code=")
        self.assertDenied("flowbook human approve T1 plan --code")
        self.assertDenied('flowbook human approve T1 plan --code ""')

    def test_edge_value_that_is_an_option(self):
        self.assertDenied("flowbook human approve T1 plan --code --reason x")

    def test_edge_code_after_double_dash(self):
        self.assertDenied("flowbook human approve T1 plan -- --code ABCD")
        self.assertDenied("flowbook human approve T1 -- plan --code=ABCD")

    def test_edge_code_hidden_in_another_value(self):
        self.assertDenied("flowbook human cancel T1 --reason '--code ABCD'")
        self.assertDenied("flowbook human cancel T1 --reason=--code=ABCD")
        self.assertDenied("flowbook human cancel T1 '--code ABCD'")

    def test_edge_chain_where_one_part_has_code(self):
        self.assertDenied("flowbook human approve T1 plan --code ABCD && "
                          "flowbook human approve T1 impl")
        self.assertDenied("flowbook human approve T1 impl; "
                          "flowbook human approve T1 plan --code ABCD")
        self.assertAllowed("flowbook human approve T1 plan --code ABCD && "
                           "flowbook task status T1")

    def test_edge_dynamic_code_value_denied(self):
        """Review B5: the code must be a plain word; `$(true)` gives the CLI an empty code."""
        self.assertDenied('flowbook human approve T1 plan --code "$CODE"')
        self.assertDenied('flowbook human approve T1 plan --code "$(true)"')

    def test_code_in_interpreter_code_still_denied(self):
        self.assertDenied("python3 -c \"import os; os.system('flowbook human approve T1 plan "
                          "--code X')\"")

    def test_dynamic_program_with_human_denied(self):
        self.assertDenied("fb=flowbook; $fb human approve T1 plan")

    def test_nearest_allowed(self):
        for cmd in ("flowbook task status T1 --json", "flowbook record note T1 hi",
                    "flowbook record approval T1 gate.answered plan yes",
                    "flowbook stage done T1", "flowbook human --help", "flowbook --help",
                    "grep -rn 'flowbook human' docs"):
            with self.subTest(cmd=cmd):
                self.assertAllowed(cmd)


class OtherVariant(HookBase):
    """ALLOW_RELAYED_CODE = False: the whole `human` verb is denied, `--code` or not."""

    def setUp(self):
        super().setUp()
        p = mock.patch.object(rule_human, "ALLOW_RELAYED_CODE", False)
        p.start()
        self.addCleanup(p.stop)

    def test_code_denied_too(self):
        self.assertDenied("flowbook human approve T1 plan --code ABCD-EFGH-JKLM-NPQR", "human")
        self.assertDenied("flowbook human approve T1 plan --code=ABCD")

    def test_without_code_denied(self):
        self.assertDenied("flowbook human approve T1 plan")

    def test_help_and_other_verbs_allowed(self):
        self.assertAllowed("flowbook human --help")
        self.assertAllowed("flowbook task status T1")


if __name__ == "__main__":
    unittest.main()
