"""Readiness and schedule: defects 1, 5 and 6 (fixtures d1, d5, d6)."""
import unittest

from plantest import PlanTestCase, findings, naming, ready_marks


class OpenDecisionsAndNeeds(PlanTestCase):
    """d1: T-1 has no blocker; T-2 relies on the open decision Q2; T-3 needs the external parts-delivery (status
    open, mode start, in externals.toml); T-4 has a free-text need. All four are open and in run 1."""

    def ready(self, *args):
        res = self.plan(self.fixture('d1'), 'ready', *args)
        self.assertEqual(res.code, 0, res.text)
        return ready_marks(res.out), res

    def test_a_step_without_blockers_is_ready(self):
        marks, res = self.ready()
        self.assertEqual(marks.get('T-1'), 'READY', res.text)

    @unittest.expectedFailure
    def test_a_step_relying_on_an_open_decision_is_not_ready(self):
        """Fixed in PT-5 (defect 1)."""
        marks, res = self.ready()
        self.assertNotEqual(marks.get('T-2'), 'READY', res.text)

    @unittest.expectedFailure
    def test_a_step_needing_an_unmet_external_is_not_ready(self):
        """Fixed in PT-5 (defect 1)."""
        marks, res = self.ready()
        self.assertNotEqual(marks.get('T-3'), 'READY', res.text)

    @unittest.expectedFailure
    def test_a_step_with_a_free_text_need_is_not_ready(self):
        """Fixed in PT-5 (defect 1): a need without a status is a blocker."""
        marks, res = self.ready()
        self.assertNotEqual(marks.get('T-4'), 'READY', res.text)

    @unittest.expectedFailure
    def test_ready_all_lists_them_as_blocked_with_reasons(self):
        """Fixed in PT-5 (defect 1): --all marks T-2, T-3 and T-4 blocked and names the open decision Q2."""
        marks, res = self.ready('--all')
        for step in ('T-2', 'T-3', 'T-4'):
            with self.subTest(step=step):
                self.assertEqual(marks.get(step), 'blocked', res.text)
        self.assertTrue(naming(res.out.splitlines(), 'Q2'), res.text)


class DroppedDependencies(PlanTestCase):
    """d5: T-1 is dropped and T-2 depends on it; T-3 is dropped with replaced_by = T-4, and T-5 depends on T-3."""

    def check(self):
        res = self.plan(self.fixture('d5'), 'check')
        return findings(res.out)[0], res

    @unittest.expectedFailure
    def test_a_dependency_on_a_dropped_step_is_an_error(self):
        """Fixed in PT-5 (defect 5)."""
        errors, res = self.check()
        self.assertTrue(naming(errors, 'T-2', 'T-1'), res.text)
        self.assertEqual(res.code, 1, res.text)

    def test_a_dependency_on_a_dropped_step_that_names_its_replacement_is_no_error(self):
        errors, res = self.check()
        self.assertEqual(naming(errors, 'T-5'), [], res.text)

    def test_a_step_depending_on_a_dropped_step_is_not_ready(self):
        res = self.plan(self.fixture('d5'), 'ready')
        self.assertNotEqual(ready_marks(res.out).get('T-2'), 'READY', res.text)


class ScheduleOrder(PlanTestCase):
    """d6: run 1 holds T-1 (open, depends on T-2 of run 2) and T-5 (done, depends on T-6 of run 2); run 2 lists T-2,
    T-3, T-4, T-6, and T-3 depends on T-4, which comes after it."""

    def check(self):
        res = self.plan(self.fixture('d6'), 'check')
        return findings(res.out)[0], res

    @unittest.expectedFailure
    def test_a_dependency_in_a_later_run_is_an_error(self):
        """Fixed in PT-5 (defect 6)."""
        errors, res = self.check()
        self.assertTrue(naming(errors, 'T-1', 'T-2'), res.text)
        self.assertEqual(res.code, 1, res.text)

    @unittest.expectedFailure
    def test_a_dependency_later_in_the_same_run_is_an_error(self):
        """Fixed in PT-5 (defect 6)."""
        errors, res = self.check()
        self.assertTrue(naming(errors, 'T-3', 'T-4'), res.text)
        self.assertEqual(res.code, 1, res.text)

    def test_done_steps_are_exempt(self):
        errors, res = self.check()
        self.assertEqual(naming(errors, 'T-5'), [], res.text)

