"""may_change globs follow git's :(glob) rules: defect 7 (fixture d7)."""
import unittest

from plantest import PlanTestCase, who_steps


class GlobSemantics(PlanTestCase):
    """d7: T-1 may change Assets/**/Foo.cs, T-2 may change **/Bar.cs."""

    def who(self, path):
        res = self.plan(self.fixture('d7'), 'who', path)
        self.assertEqual(res.code, 0, res.text)
        return who_steps(res.out), res

    @unittest.expectedFailure
    def test_double_star_does_not_reach_into_a_file_name(self):
        """Fixed in PT-6 (defect 7): Assets/**/Foo.cs does not cover Assets/BarFoo.cs."""
        steps, res = self.who('Assets/BarFoo.cs')
        self.assertNotIn('T-1', steps, res.text)

    @unittest.expectedFailure
    def test_leading_double_star_does_not_reach_into_a_file_name(self):
        """Fixed in PT-6 (defect 7): **/Bar.cs does not cover Lib/FooBar.cs."""
        steps, res = self.who('Lib/FooBar.cs')
        self.assertNotIn('T-2', steps, res.text)

    def test_double_star_matches_zero_or_more_folders(self):
        for path in ('Assets/Foo.cs', 'Assets/A/Foo.cs', 'Assets/A/B/Foo.cs'):
            with self.subTest(path=path):
                steps, res = self.who(path)
                self.assertIn('T-1', steps, res.text)

    def test_leading_double_star_matches_at_any_depth(self):
        for path in ('Bar.cs', 'Lib/Bar.cs', 'Lib/A/Bar.cs'):
            with self.subTest(path=path):
                steps, res = self.who(path)
                self.assertIn('T-2', steps, res.text)

    def test_a_path_no_glob_covers_is_listed_by_no_step(self):
        steps, res = self.who('Docs/Readme.md')
        self.assertEqual(steps, [], res.text)

