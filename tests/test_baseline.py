"""The baseline's pinned output on the two-step fixture, the rich sample, and the sanity of every fixture."""
import tomllib
import unittest

from plantest import FIXTURES, PlanTestCase, counts

FIXTURE_NAMES = sorted(p.name for p in FIXTURES.iterdir() if p.is_dir())


class TwoStep(PlanTestCase):
    """two-step: a valid plan of two steps (T-1 done in done.toml, T-2 open and depending on it). T-2 has a step kind
    of its own and none of v0's Unity-style fields; the plan has no rules, own-calls, data or mockups file, and T-2's
    text mentions C-5, which is no step id under the configured T-<n> ids. Its plan.toml is the two-line minimum."""

    def test_check_output_is_pinned(self):
        """Pinned on the v0 baseline: 5 errors (four missing Unity-style fields, the kind) and 5 warnings (the C-5
        mention, four missing files) on a valid plan. PT-3 re-pins this golden to v1's 0 errors and 0 warnings
        (planned there)."""
        res = self.plan(self.fixture('two-step'), 'check')
        self.assertEqual(counts(res.out), (5, 5), res.text)
        self.assertEqual(res.code, 1, res.text)
        self.assertGolden('two-step/check.txt', res.out)

    @unittest.expectedFailure
    def test_valid_plan_checks_clean(self):
        """Fixed in PT-3 (reuse blockers): with its two-line plan.toml the valid plan gives 0 errors, 0 warnings,
        exit 0."""
        res = self.plan(self.fixture('two-step'), 'check')
        self.assertEqual(counts(res.out), (0, 0), res.text)
        self.assertEqual(res.code, 0, res.text)


class RichSample(PlanTestCase):
    """rich-sample: five steps (three done, two open), eight decisions (every status, an alias, a supersession,
    labelled sub-answers, a text value), one stage with two runs, project fields (a text field, a bool, numbers
    that refer to own-calls.md sections, a look note), scanned files and a checklist. Invented content."""

    def test_checks_clean(self):
        res = self.plan(self.fixture('rich-sample'), 'check')
        self.assertEqual(counts(res.out), (0, 0), res.text)
        self.assertEqual(res.code, 0, res.text)


class Fixtures(PlanTestCase):
    """Every fixture is a plan folder the tool can load; its plan.toml is valid TOML."""

    def test_every_fixture_has_a_plan_toml(self):
        for name in FIXTURE_NAMES:
            with self.subTest(fixture=name):
                with open(FIXTURES / name / 'plan.toml', 'rb') as f:
                    tomllib.load(f)

    def test_every_fixture_loads_without_a_traceback(self):
        for name in FIXTURE_NAMES:
            if name == 'minor-notes':          # its malformed notes.json is the point (test_writes.py)
                continue
            with self.subTest(fixture=name):
                res = self.plan(self.fixture(name), 'check')
                self.assertNoTraceback(res)
                self.assertIn(res.code, (0, 1), res.text)
                self.assertIsNotNone(counts(res.out), res.text)

