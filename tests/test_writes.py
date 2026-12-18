"""Safe writes and malformed files: defect 9, the single-quote defect D10 and a malformed notes.json (fixtures d9,
d10, minor-notes)."""
import datetime
import json
import os
import re
import unittest

from plantest import CONVERT_NOTES, PlanTestCase, make_repo, read_front_matter, requires_git, run_plan


class Snapshots(PlanTestCase):
    """d9: a plan whose plan.toml keeps snapshots as folder copies (history vcs = "none")."""

    @unittest.expectedFailure
    def test_two_snapshots_in_one_second_both_succeed(self):
        """Fixed in PT-7 (defect 9): snapshot names are unique. To make the clash certain, the names a
        second-resolution stamp gives for the next half minute exist already (empty folders), so both calls fall
        into a taken second; both must still succeed, each with a new snapshot, the taken folders untouched."""
        plan = self.fixture('d9')
        history = plan / '.history'
        now = datetime.datetime.now()
        taken = set()
        for k in range(-2, 31):
            name = (now + datetime.timedelta(seconds=k)).strftime('%Y%m%d-%H%M%S') + '-probe'
            (history / name).mkdir(parents=True)
            taken.add(name)
        first = self.plan(plan, 'snapshot', 'probe')
        second = self.plan(plan, 'snapshot', 'probe')
        self.assertEqual((first.code, second.code), (0, 0), first.text + '\n' + second.text)
        new = sorted(set(os.listdir(history)) - taken)
        self.assertEqual(len(new), 2, new)
        for name in taken:
            self.assertEqual(os.listdir(history / name), [], name)


class SingleQuotedFrontMatter(PlanTestCase):
    """d10: T-1's front matter writes its strings in single quotes (status = 'open', commit = '')."""

    @requires_git
    @unittest.expectedFailure
    def test_done_leaves_a_parseable_step_with_the_new_values(self):
        """Fixed in PT-7 (D10): v0 appends a second status key and reports success; the file no longer parses.
        The plan sits in a scratch repository whose commit carries the trailer, so the git checks of a later
        done pass too."""
        repo = self.tempdir() / 'repo'
        sha = make_repo(repo, {'src/lamp.txt': 'lamp\n'}, 'Add the lamp body\n\nPlan-Step: T-1\n')
        plan = self.fixture('d10', parent=repo, dest_name='plan')
        res = self.plan(plan, 'done', 'T-1', sha)
        self.assertEqual(res.code, 0, res.text)
        try:
            fm = read_front_matter(plan / 'steps' / 'T-1.md')
        except ValueError as e:
            self.fail(f'{e}\n{res.text}')
        self.assertEqual((fm['status'], fm['commit']), ('done', sha))


class MalformedNotes(PlanTestCase):
    """minor-notes: a valid plan whose notes.json is cut short. From PT-3 on only convert/notes.py reads notes.json
    (plan.py's core knows no notes), so the test runs its check."""

    def test_the_fixture_is_malformed(self):
        with self.assertRaises(json.JSONDecodeError):
            json.loads((self.fixture('minor-notes') / 'notes.json').read_text(encoding='utf-8'))

    def test_plan_py_no_longer_reads_notes_json(self):
        """PT-3: the core knows no notes, so the malformed notes.json does not stop plan.py check."""
        res = self.plan(self.fixture('minor-notes'), 'check')
        self.assertNoTraceback(res)
        self.assertEqual(res.code, 0, res.text)

    @unittest.expectedFailure
    def test_a_malformed_notes_json_gives_one_line_with_file_line_and_column(self):
        """Fixed in PT-7 (malformed files give one line with file, line and column, and exit 2; v0 crashed with a
        traceback in every command). PT-3 moved the reading of notes.json, unchanged, to convert/notes.py; the
        assertions are the same as before."""
        plan = self.fixture('minor-notes')
        try:
            json.loads((plan / 'notes.json').read_text(encoding='utf-8'))
            line = col = 0                   # test_the_fixture_is_malformed reports this case
        except json.JSONDecodeError as e:
            line, col = e.lineno, e.colno
        res = run_plan(plan, 'check', tool=CONVERT_NOTES)
        self.assertNoTraceback(res)
        self.assertEqual(res.code, 2, res.text)
        rx = re.compile(r'notes\.json\D.*\b%d\b.*\b%d\b' % (line, col))
        self.assertEqual(len([s for s in res.text.splitlines() if rx.search(s)]), 1, res.text)

