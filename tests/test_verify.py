"""done against git: defect 4 (fixture d4)."""
import unittest

from plantest import PlanTestCase, make_repo, requires_git, tree_bytes


class InventedSha(PlanTestCase):
    """d4: one open step, T-1. The test puts the plan into a scratch repository (plan.toml: repo = "..",
    branch = "main") that has one commit, none of whose sha starts with deadbee."""

    @requires_git
    @unittest.expectedFailure
    def test_done_refuses_a_sha_that_does_not_exist(self):
        """Fixed in PT-10 (defect 4): done T-1 deadbee is refused (exit 3, V-SHA) and the plan stays byte-identical."""
        repo = self.tempdir() / 'repo'
        sha = make_repo(repo, {'src/lamp.txt': 'lamp\n'}, 'Add the lamp body\n\nPlan-Step: T-1\n')
        self.assertFalse(sha.startswith('deadbee'))
        plan = self.fixture('d4', parent=repo, dest_name='plan')
        before = tree_bytes(plan)
        res = self.plan(plan, 'done', 'T-1', 'deadbee')
        self.assertEqual(res.code, 3, res.text)
        self.assertEqual(tree_bytes(plan), before)

