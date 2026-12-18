"""Decision mentions, aliases and step mentions: defects 2 and 3 and the minor ones (fixtures d2, d3, minor-ids,
minor-look)."""
import unittest

from plantest import PlanTestCase, findings, naming


class MentionForms(PlanTestCase):
    """d2: D8 = b+c and LC2 = "Q1 a, Q2 a". T-1 to T-5 each say a wrong value after one separator form, T-6 says
    "D8 a short clip", T-7 says "LC2 Q1 b"; T-8 says every form with a right value and holds an ignore line."""
    FORMS = {'T-1': 'D8 = a', 'T-2': 'D8: a', 'T-3': 'D8 (a)', 'T-4': 'D8 „a“', 'T-5': 'D8 → a'}

    def errors(self):
        res = self.plan(self.fixture('d2'), 'check')
        self.assertEqual(res.code, 1, res.text)
        return findings(res.out)[0], res

    @unittest.expectedFailure
    def test_every_separator_form_with_a_wrong_value_is_an_error(self):
        """Fixed in PT-4 (defect 2): '=', ':', '( )', '„ “' and '→' between the id and a wrong value are errors."""
        errors, res = self.errors()
        for step, form in self.FORMS.items():
            with self.subTest(form=form):
                self.assertTrue(naming(errors, step, 'D8'), f'{form} in {step} not reported:\n{res.text}')

    def test_a_letter_followed_by_a_word_is_an_error(self):
        """Already so on v0 and kept: "D8 a short clip" is a wrong answer (a true article needs an ignore line)."""
        errors, res = self.errors()
        self.assertTrue(naming(errors, 'T-6', 'D8'), res.text)

    @unittest.expectedFailure
    def test_a_wrong_labelled_sub_answer_is_an_error(self):
        """Fixed in PT-4 (defect 2): "LC2 Q1 b" against LC2 = "Q1 a, Q2 a" is an error."""
        errors, res = self.errors()
        self.assertTrue(naming(errors, 'T-7', 'LC2'), res.text)

    def test_right_values_and_ignore_lines_are_no_error(self):
        """Every form with a right value, right sub-answers, and a line with "plan-check: ignore D8: <reason>"."""
        errors, res = self.errors()
        self.assertEqual(naming(errors, 'T-8'), [], res.text)


class AliasCollisions(PlanTestCase):
    """d3: D2's alias is D1, which is also a decision id; D3 and D4 both claim the alias W3. T-1 names D1, T-2
    names W3."""

    @unittest.expectedFailure
    def test_an_alias_equal_to_another_id_is_an_error(self):
        """Fixed in PT-4 (defect 3): check reports the alias D1."""
        res = self.plan(self.fixture('d3'), 'check')
        errors = findings(res.out)[0]
        self.assertTrue([e for e in naming(errors, 'D1') if 'alias' in e.lower()], res.text)
        self.assertEqual(res.code, 1, res.text)

    @unittest.expectedFailure
    def test_an_alias_used_twice_is_an_error(self):
        """Fixed in PT-4 (defect 3): check reports the alias W3."""
        res = self.plan(self.fixture('d3'), 'check')
        errors = findings(res.out)[0]
        self.assertTrue([e for e in naming(errors, 'W3') if 'alias' in e.lower()], res.text)
        self.assertEqual(res.code, 1, res.text)

    @unittest.expectedFailure
    def test_brief_of_a_step_naming_the_colliding_alias_exits_1(self):
        """Fixed in PT-4 (defect 3): v0 prints D2's value for D1; v1's brief stops with exit 1 and the message."""
        res = self.plan(self.fixture('d3'), 'brief', 'T-1')
        self.assertEqual(res.code, 1, res.text)
        self.assertIn('alias', res.text.lower())

    @unittest.expectedFailure
    def test_brief_of_a_step_naming_the_twice_used_alias_exits_1(self):
        """Fixed in PT-4 (defect 3): W3 means D3 or D4; brief stops with exit 1 and the message."""
        res = self.plan(self.fixture('d3'), 'brief', 'T-2')
        self.assertEqual(res.code, 1, res.text)
        self.assertIn('alias', res.text.lower())


class StepIds(PlanTestCase):
    """minor-ids: step ids T-<n> (configured in plan.toml); T-2's text mentions T-1 and the missing T-7."""

    @unittest.expectedFailure
    def test_a_mention_of_a_missing_step_is_reported(self):
        """Fixed in PT-3 or PT-4 (minor: v0 knows only C-<n> step ids): the mention of T-7 is reported."""
        res = self.plan(self.fixture('minor-ids'), 'check')
        errors, warnings = findings(res.out)
        self.assertTrue(naming(errors + warnings, 'T-7'), res.text)

    def test_a_mention_of_an_existing_step_is_not_reported(self):
        res = self.plan(self.fixture('minor-ids'), 'check')
        errors, warnings = findings(res.out)
        self.assertEqual(naming(errors + warnings, 'T-1'), [], res.text)


class TextFields(PlanTestCase):
    """minor-look: D2 = b. T-1's look, T-2's scenes and T-3's stop_rules each say "D2 a"."""

    def errors(self):
        res = self.plan(self.fixture('minor-look'), 'check')
        return findings(res.out)[0], res

    @unittest.expectedFailure
    def test_a_wrong_value_inside_look_is_an_error(self):
        """Fixed in PT-4 (minor: look not scanned): every text field is scanned."""
        errors, res = self.errors()
        self.assertTrue(naming(errors, 'T-1', 'D2'), res.text)

    @unittest.expectedFailure
    def test_a_wrong_value_inside_scenes_is_an_error(self):
        """Fixed in PT-4 (minor: every field the schema marks as text is scanned, scenes included)."""
        errors, res = self.errors()
        self.assertTrue(naming(errors, 'T-2', 'D2'), res.text)

    def test_a_wrong_value_inside_stop_rules_is_an_error(self):
        """Already so on v0 and kept."""
        errors, res = self.errors()
        self.assertTrue(naming(errors, 'T-3', 'D2'), res.text)

