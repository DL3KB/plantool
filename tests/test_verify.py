"""The git checks (PT-10): verify per step, run and range, done gated by them, check --git, events.jsonl and the
fixed-time hook; defect 4 (fixture d4).

One scratch history per class (setUpClass): tests/replay.py replays LOG, an invented log in the '@@commit' format,
into <temporary folder>/repo with its work tree checked out; each test copies the fixture verify (plan.toml: repo =
"../repo") into a temporary folder of its own, points it at that repository (plantest.link_plan) and turns the
invented shas it records into the replayed ones. Git runs only inside temporary folders, in plantest's clean
environment."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import replay
from plantest import (PLAN_PY, PlanTestCase, clean_env, link_plan, load_module, make_repo, read_front_matter,
                      requires_git, tree_bytes)
from test_output import envelope

V1 = load_module(PLAN_PY)
NOW = '2026-02-03T04:05:06+01:00'

# The base (T-0 records it) holds the paths the log changes before adding them. c1 (T-1) adds a file and its sidecar
# and a folder and its sidecar; c2 (T-2) renames old/Switch.cs into src/; c3 has no trailer (T-3 records it once
# done), changes a protected path and adds a file outside T-3's scope; c4 names no step; c5 carries T-4's trailer,
# c6 REV-1's; c7 is a side line that the branch does not reach.
LOG = """# An invented log in the format of tests/local/real-commits.txt.
@@commit 1111111111111111111111111111111111111111
@@parents 0000000000000000000000000000000000000000
@@author-date 2026-01-02T10:00:00+01:00
@@commit-date 2026-01-02T10:00:00+01:00
@@subject Lamp: the body and the fog
@@body
Plan-Step: T-1
@@end-body

A\tsrc/Lamp.cs
A\tsrc/Lamp.cs.meta
A\tAssets/Fog/Cloud.png
A\tAssets/Fog.meta
@@commit 2222222222222222222222222222222222222222
@@parents 1111111111111111111111111111111111111111
@@author-date 2026-01-02T11:00:00+01:00
@@commit-date 2026-01-02T11:00:00+01:00
@@subject Switch: into src
@@body
Plan-Step: T-2
@@end-body

R100\told/Switch.cs\tsrc/Switch.cs
@@commit 7777777777777777777777777777777777777777
@@parents 2222222222222222222222222222222222222222
@@author-date 2026-01-02T11:30:00+01:00
@@commit-date 2026-01-02T11:30:00+01:00
@@subject A side line nobody merged
@@body
Plan-Step: REV-1
@@end-body

M\tsrc/Lamp.cs
@@commit 3333333333333333333333333333333333333333
@@parents 2222222222222222222222222222222222222222
@@author-date 2026-01-03T09:00:00+01:00
@@commit-date 2026-01-03T09:00:00+01:00
@@subject Bell: ring it
@@body
@@end-body

M\tsrc/Bell.cs
A\tSettings/Quality.asset
A\tdocs/bell.md
@@commit 4444444444444444444444444444444444444444
@@parents 3333333333333333333333333333333333333333
@@author-date 2026-01-03T10:00:00+01:00
@@commit-date 2026-01-03T10:00:00+01:00
@@subject Tidy up
@@body
@@end-body

M\tsrc/Bell.cs
@@commit 5555555555555555555555555555555555555555
@@parents 4444444444444444444444444444444444444444
@@author-date 2026-01-03T11:00:00+01:00
@@commit-date 2026-01-03T11:00:00+01:00
@@subject Wire: to the bell
@@body
Plan-Step: T-4
@@end-body

A\tsrc/Wire.cs
@@commit 6666666666666666666666666666666666666666
@@parents 5555555555555555555555555555555555555555
@@author-date 2026-01-03T12:00:00+01:00
@@commit-date 2026-01-03T12:00:00+01:00
@@subject Run 2: review fixes
@@body
Plan-Step: REV-1
@@end-body

M\tsrc/Bell.cs
"""


@requires_git
class History(PlanTestCase):
    """The scratch history, built once for the class; self.plan_copy() gives a plan of one's own pointed at it."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix='plantest-verify-'))
        cls.records = replay.parse_log(LOG)
        cls.shas = replay.replay(cls.records, cls.tmp / 'repo', checkout=True)
        cls.repo = cls.tmp / 'repo'
        cls.c = {r.sha[0]: cls.shas[r.sha] for r in cls.records}         # '1' -> the replayed c1, ...
        cls.c['0'] = cls.shas['0' * 40]
        cls.s = {k: v[:7] for k, v in cls.c.items()}

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def plan_copy(self, edits=()):
        """A copy of the fixture verify pointed at the class's repository; edits: (file, old, new) text changes."""
        plan = link_plan(self.fixture('verify', dest_name='plan'), self.repo)
        replay.remap_recorded(plan, self.shas)
        for rel, old, new in edits:
            p = plan / rel
            text = p.read_text(encoding='utf-8')
            self.assertIn(old, text)
            p.write_text(text.replace(old, new), encoding='utf-8')
        return plan

    def run_v(self, plan, *args, env=None):
        return self.plan(plan, *args, env=dict({'PLAN_TEST_NOW': NOW}, **(env or {})))

    def events(self, plan):
        path = plan / 'events.jsonl'
        return [json.loads(line) for line in path.read_text(encoding='utf-8').splitlines()] if path.exists() else []

    def last_line(self, plan, sid):
        return (plan / 'steps' / f'{sid}.md').read_text(encoding='utf-8').splitlines()[-1]

    def labels(self):
        """{sha: '<cN>'} for the goldens, full shas before short ones (the replayed shas depend on git's format)."""
        out = {sha: f'<c{k}>' for k, sha in sorted(self.c.items())}
        out.update({sha[:7]: f'<c{k}>' for k, sha in sorted(self.c.items())})
        out[os.path.realpath(self.repo)] = out[str(self.repo)] = '<REPO>'
        return out


class InventedSha(PlanTestCase):
    """d4: one open step, T-1. The test puts the plan into a scratch repository (plan.toml: repo = "..",
    branch = "main") that has one commit, none of whose sha starts with deadbee."""

    @requires_git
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
        self.assertIn('ERROR: steps/T-1.md: V-SHA deadbee names no commit in ', res.err)
        self.assertEqual(res.out, '')
        res = self.plan(plan, 'done', 'T-1', sha[:7])
        self.assertEqual((res.code, res.out, res.err), (0, f'T-1: done at {sha[:7]}\n', ''), res.text)


class DoneIsGated(History):
    """done runs the checks first: V-SHA, V-ANCESTOR and V-DEPS refuse (exit 3, nothing written); V-SCOPE, protected
    paths and V-TRAILER are warnings, on stderr, in the change-log line and in the done event."""

    def test_an_open_dependency_is_refused(self):
        plan = self.plan_copy()
        before = tree_bytes(plan)
        res = self.run_v(plan, 'done', 'T-4', self.s['5'])
        self.assertEqual((res.code, res.out), (3, ''), res.text)
        self.assertEqual(res.err, 'ERROR: steps/T-4.md: V-DEPS T-4 depends on T-3, which is open\n'
                                  'plan.py: done T-4: refused, nothing was written (--force REASON records it '
                                  'anyway)\n')
        self.assertEqual(tree_bytes(plan), before)

    def test_a_commit_the_branch_does_not_reach_is_refused(self):
        plan = self.plan_copy()
        before = tree_bytes(plan)
        res = self.run_v(plan, 'done', 'REV-1', self.s['7'])
        self.assertEqual(res.code, 3, res.text)
        self.assertIn(f'ERROR: commit {self.s["7"]}: V-ANCESTOR the integration branch (main) does not reach '
                      f'{self.s["7"]}\n', res.err)
        self.assertEqual(tree_bytes(plan), before)

    def test_a_waiting_dependency_of_a_review_is_a_warning(self):
        plan = self.plan_copy()
        res = self.run_v(plan, 'done', 'REV-1', self.s['6'], '--note', 'all lenses', '--by', 'orchestrator')
        self.assertEqual((res.code, res.out), (0, f'REV-1: done at {self.s["6"]}\n'), res.text)
        warn = 'V-DEPS REV-1 depends on T-5, which waits; review steps proceed past waits'
        self.assertEqual(res.err, f'warning: steps/REV-1.md: {warn}\n')
        self.assertEqual(self.last_line(plan, 'REV-1'),
                         f'- 2026-02-03: done at {self.s["6"]} (all lenses) [warnings: {warn}]')
        self.assertEqual(self.events(plan), [{'ts': NOW, 'event': 'done', 'step': 'REV-1', 'sha': self.s['6'],
                                              'by': 'orchestrator', 'note': f'all lenses; {warn}'}])

    def test_scope_protected_paths_and_a_missing_trailer_are_warnings_in_done_and_errors_in_verify(self):
        plan = self.plan_copy()
        found = self.run_v(plan, 'verify', '--run', '2')
        self.assertNotIn('V-TRAILER', found.out, 'T-3 records no commit yet')
        res = self.run_v(plan, 'done', 'T-3', self.s['3'])
        self.assertEqual((res.code, res.out), (0, f'T-3: done at {self.s["3"]}\n'), res.text)
        where = f'commit {self.s["3"]}'
        warns = [f'V-TRAILER carries no "Plan-Step: T-3" trailer',
                 'V-SCOPE Settings/Quality.asset: a protected path ([git] protected)',
                 'V-SCOPE docs/bell.md: outside the may_change of T-3']
        self.assertEqual(res.err, ''.join(f'warning: {where}: {w}\n' for w in warns))
        self.assertEqual(self.last_line(plan, 'T-3'),
                         f'- 2026-02-03: done at {self.s["3"]} [warnings: {"; ".join(warns)}]')
        self.assertEqual([(e['event'], e['note']) for e in self.events(plan)], [('done', '; '.join(warns))])
        res = self.run_v(plan, 'verify', '--run', '2')
        self.assertEqual(res.code, 1, res.text)
        errors = [line for line in res.out.splitlines() if line.startswith('ERROR: ')]
        self.assertEqual(errors[:3], [
            f'ERROR: {where}: V-SCOPE Settings/Quality.asset: a protected path ([git] protected)',
            f'ERROR: {where}: V-SCOPE docs/bell.md: outside the may_change of T-3',
            f'ERROR: commit {self.s["4"]}: V-ORPHAN names no step: no trailer, and no step records it'])
        self.assertIn(f'ERROR: {where}: V-TRAILER is the commit of T-3 but carries no "Plan-Step: T-3" trailer',
                      errors)

    def test_a_step_closed_before_the_tool_is_linked_by_its_recorded_commit(self):
        """No done event for T-3 (its status set by hand, as before the tool): its recorded commit is its link, and
        verify does not ask for a trailer; the scope findings stay."""
        plan = self.plan_copy([('steps/T-3.md', 'status = "open"\ncommit = ""',
                                f'status = "done"\ncommit = "{self.s["3"]}"')])
        res = self.run_v(plan, 'verify', 'T-3')
        self.assertEqual(res.code, 1, res.text)
        self.assertNotIn('V-TRAILER', res.out)
        self.assertIn('V-SCOPE docs/bell.md', res.out)
        res = self.run_v(plan, 'verify', 'T-3', '--sha', self.s['3'])
        self.assertIn('V-TRAILER is the commit of T-3', res.out, 'with --sha the commit is checked as done would')

    def test_none_only_for_the_kinds_that_close_without_a_commit_or_forced(self):
        plan = self.plan_copy()
        before = tree_bytes(plan)
        res = self.run_v(plan, 'done', 'T-4', 'none')
        self.assertEqual(res.code, 3, res.text)
        self.assertIn('ERROR: steps/T-4.md: T-4 is a build step; only these kinds close without a commit ([steps] '
                      'close_without_commit): docs\n', res.err)
        self.assertIn('V-DEPS T-4 depends on T-3, which is open', res.err)
        self.assertEqual(tree_bytes(plan), before)
        res = self.run_v(plan, 'done', 'T-6', 'none', env={'PATH': str(self.tempdir())})      # no git needed
        self.assertEqual((res.code, res.out, res.err), (0, 'T-6: done at none\n', ''), res.text)
        res = self.run_v(plan, 'done', 'T-4', 'none', '--force', 'wired by hand')
        self.assertEqual(res.code, 0, res.text)
        self.assertIn('[forced: wired by hand; E-DONE-NONE T-4 is a build step', self.last_line(plan, 'T-4'))
        self.assertIn('V-DEPS T-4 depends on T-3, which is open]', self.last_line(plan, 'T-4'))
        self.assertEqual([(e['event'], e['step'], e['sha']) for e in self.events(plan)],
                         [('done', 'T-6', 'none'), ('force', 'T-4', 'none'), ('done', 'T-4', 'none')])
        self.assertTrue(self.events(plan)[1]['note'].startswith('wired by hand; E-DONE-NONE T-4 is a build step'))

    def test_git_missing_or_no_repository_exits_4_and_writes_nothing(self):
        plan = self.plan_copy()
        before = tree_bytes(plan)
        res = self.run_v(plan, 'done', 'T-4', self.s['5'], env={'PATH': str(self.tempdir())})
        self.assertEqual((res.code, res.out), (4, ''), res.text)
        self.assertIn('git not found on PATH', res.err)
        link_plan(plan, self.tempdir())
        before = tree_bytes(plan)
        res = self.run_v(plan, 'done', 'T-4', self.s['5'])
        self.assertEqual((res.code, res.out), (4, ''), res.text)
        self.assertEqual(tree_bytes(plan), before)

    def test_the_fixed_time_hook_and_an_append_only_events_file(self):
        plan = self.plan_copy()
        (plan / 'events.jsonl').write_text('{"ts": "2026-01-01T00:00:00+00:00", "event": "start", "step": "T-6", '
                                           '"sha": "", "by": "", "note": ""}', encoding='utf-8')     # no line end
        old = (plan / 'events.jsonl').read_bytes()
        res = self.run_v(plan, 'done', 'T-6', 'none', env={'PLAN_TEST_NOW': '2026-03-04T23:30:00-08:00'})
        self.assertEqual(res.code, 0, res.text)
        new = (plan / 'events.jsonl').read_bytes()
        self.assertTrue(new.startswith(old + b'\n'))
        self.assertEqual(json.loads(new.splitlines()[-1]), {'ts': '2026-03-04T23:30:00-08:00', 'event': 'done',
                                                            'step': 'T-6', 'sha': 'none', 'by': '', 'note': ''})
        self.assertEqual(self.last_line(plan, 'T-6'), '- 2026-03-04: done at none')
        for bad in ('tomorrow', '2026-03-04T23:30:00'):
            with self.subTest(bad=bad):
                res = self.run_v(plan, 'done', 'T-4', 'none', '--force', 'x', env={'PLAN_TEST_NOW': bad})
                self.assertEqual((res.code, res.out), (2, ''), res.text)
                self.assertIn('PLAN_TEST_NOW', res.err)
        self.assertEqual((plan / 'events.jsonl').read_bytes(), new)


class Verify(History):
    def test_run_1_a_rename_into_scope_companions_and_a_step_without_may_change(self):
        plan = self.plan_copy()
        res = self.run_v(plan, 'verify', '--run', '1')
        self.assertEqual(res.code, 1, res.text)
        self.assertEqual(res.out.splitlines(), [
            f'{self.s["0"]}  2026-01-02 10:00  T-0 (recorded)  The base of the replayed log  (scope not recorded)',
            f'{self.s["1"]}  2026-01-02 10:00  T-1  Lamp: the body and the fog',
            f'{self.s["2"]}  2026-01-02 11:00  T-2  Switch: into src',
            f'ERROR: commit {self.s["2"]}: V-SCOPE old/Switch.cs: outside the may_change of T-2',
            'verify --run 1: 3 commits: 2 scope checked, 1 scope not recorded, 0 naming no step; 1 errors, 0 warnings'])
        bare = self.plan_copy([('plan.toml', 'companions = ["{path}.meta", "{dir}.meta"]', 'companions = []')])
        res = self.run_v(bare, 'verify', '--run', '1')
        self.assertEqual([line for line in res.out.splitlines() if line.startswith('ERROR: ')], [
            f'ERROR: commit {self.s["1"]}: V-SCOPE Assets/Fog.meta: outside the may_change of T-1',
            f'ERROR: commit {self.s["1"]}: V-SCOPE src/Lamp.cs.meta: outside the may_change of T-1',
            f'ERROR: commit {self.s["2"]}: V-SCOPE old/Switch.cs: outside the may_change of T-2'])
        res = self.run_v(plan, 'verify', 'T-0')
        self.assertEqual((res.code, res.out.splitlines()[-1]), (0, 'verify T-0: 1 commit: 0 scope checked, 1 scope '
                                                                   'not recorded, 0 naming no step; 0 errors, 0 '
                                                                   'warnings'), res.text)

    def test_goldens(self):
        plan = self.plan_copy()
        for args, name in ((('verify', '--run', '1'), 'verify-run1.txt'), (('--json', 'verify', '--run', '1'),
                                                                            'verify-run1.json'),
                           (('verify', '--run', '2'), 'verify-run2.txt'), (('--json', 'verify', 'T-2'),
                                                                            'verify-T-2.json')):
            with self.subTest(args=args):
                res = self.run_v(plan, *args)
                self.assertIn(res.code, (0, 1), res.text)
                self.assertEqual(res.err, '')
                if '--json' in args:
                    envelope(res, 'verify')
                self.assertGolden(f'verify/{name}', res.out, replace=self.labels())

    def test_run_2_orphans_both_ways(self):
        plan = self.plan_copy()
        data = envelope(self.run_v(plan, '--json', 'verify', '--run', '2'), 'verify')
        self.assertEqual([c['sha'] for c in data['data']['commits']], [self.c['5'], self.c['6']])
        self.assertEqual([(e['code'], e['step']) for e in data['errors']], [('V-ORPHAN', 'REV-1'), ('V-ORPHAN', 'T-4')])
        self.assertFalse(data['ok'])

    def test_leftovers_are_a_warning(self):
        plan = self.plan_copy()
        lamp = self.repo / 'src' / 'Lamp.cs'
        saved = lamp.read_bytes()
        self.addCleanup(lamp.write_bytes, saved)
        lamp.write_bytes(saved + b'changed\n')
        (self.repo / 'src' / 'Lamp.cs.meta.tmp').write_text('x\n', encoding='utf-8')
        self.addCleanup((self.repo / 'src' / 'Lamp.cs.meta.tmp').unlink)
        res = self.run_v(plan, 'verify', 'T-1')
        self.assertEqual(res.code, 0, res.text)
        self.assertEqual(res.out.splitlines()[1:], [
            'warning: V-LEFTOVER M src/Lamp.cs: uncommitted, under the may_change of T-1',
            'verify T-1: 1 commit: 1 scope checked, 0 scope not recorded, 0 naming no step; 0 errors, 1 warnings'])
        self.assertNotIn('LEFTOVER', self.run_v(plan, 'verify', '--range', f'{self.s["0"]}..{self.s["2"]}').out,
                         'a range is history: no leftover check')

    def test_a_range_and_a_step_with_another_sha(self):
        plan = self.plan_copy()
        data = envelope(self.run_v(plan, '--json', 'verify', '--range', f'{self.s["2"]}..main'), 'verify')['data']
        self.assertEqual([c['sha'] for c in data['commits']], [self.c[k] for k in '3456'])
        self.assertEqual([c['scope'] for c in data['commits']], ['no step', 'no step', 'checked', 'checked'])
        self.assertEqual(data['counts'], {'commits': 4, 'scope_checked': 2, 'scope_not_recorded': 0, 'no_step': 2})
        res = self.run_v(plan, 'verify', 'T-2', '--sha', self.s['5'])
        self.assertEqual(res.code, 1, res.text)
        self.assertIn('V-TRAILER is the commit of T-2 but carries no "Plan-Step: T-2" trailer', res.out)
        self.assertNotIn('V-SCOPE', res.out, 'the scope is that of every step the commit names: T-4 covers it')
        res = self.run_v(plan, 'verify', 'T-1', '--sha', 'deadbee')
        self.assertIn('ERROR: steps/T-1.md: V-SHA deadbee names no commit in ', res.out)

    def test_record_writes_one_verify_event_and_nothing_else(self):
        plan = self.plan_copy()
        before = tree_bytes(plan)
        self.assertEqual(self.run_v(plan, 'verify', '--run', '1', '--json').code, 1)
        self.assertEqual(tree_bytes(plan), before)
        res = self.run_v(plan, 'verify', '--run', '1', '--record', '--by', 'orchestrator', '--quiet')
        self.assertEqual(res.code, 1, res.text)
        self.assertEqual(self.events(plan), [{
            'ts': NOW, 'event': 'verify', 'step': '', 'sha': self.c['2'], 'by': 'orchestrator',
            'note': '--run 1: 3 commits: 2 scope checked, 1 scope not recorded, 0 naming no step; 1 errors, 0 '
                    'warnings'}])
        self.assertEqual(set(tree_bytes(plan)) - set(before), {'events.jsonl'})

    def test_three_concurrent_runs_leave_the_plan_byte_identical(self):
        plan = self.plan_copy()
        root = plan.parent
        before = tree_bytes(root)
        procs = [subprocess.Popen([sys.executable, '-I', str(PLAN_PY), '--plan', str(plan), 'verify', '--run', '2'],
                                  cwd=root, env=clean_env(), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
                 for _ in range(3)]
        outs = [p.communicate(timeout=60) for p in procs]
        self.assertEqual([p.returncode for p in procs], [1, 1, 1], outs)
        self.assertEqual(len({o for o in outs}), 1)
        self.assertEqual(tree_bytes(root), before)

    def test_usage_errors_exit_2(self):
        plan = self.plan_copy()
        for args in (('verify',), ('verify', 'T-1', '--run', '1'), ('verify', '--sha', self.s['1']),
                     ('verify', 'T-1', '--sha', 'xyz'), ('verify', 'T-9'), ('verify', '--run', '9'),
                     ('verify', '--range', 'main'), ('verify', '--range', 'nothing..main'),
                     ('verify', '--run', '1', '--range', 'a..b')):
            with self.subTest(args=args):
                res = self.run_v(plan, *args)
                self.assertEqual((res.code, res.out), (2, ''), res.text)


class CheckGit(History):
    def test_statuses_against_git(self):
        plan = self.plan_copy()
        res = self.run_v(plan, 'check', '--git')
        self.assertEqual(res.code, 0, res.text)
        self.assertEqual([line for line in res.out.splitlines() if ': V-' in line], [
            f'warning: steps/T-4.md: V-ORPHAN T-4 is open in the plan, but 1 commit on the integration branch '
            f'carries its trailer: {self.s["5"]}',
            f'warning: steps/REV-1.md: V-ORPHAN REV-1 is open in the plan, but 1 commit on the integration branch '
            f'carries its trailer: {self.s["6"]}'])
        self.assertEqual(self.run_v(plan, 'check', '--git', '--strict').code, 1)
        self.assertEqual(self.run_v(plan, 'check').out.count(': V-'), 0, 'without --git no git at all')
        bad = self.plan_copy([('steps/T-2.md', f'commit = "{self.c["2"]}"', 'commit = "deadbee"'),
                              ('steps/T-1.md', f'commit = "{self.c["1"]}"', f'commit = "{self.c["7"]}"')])
        res = self.run_v(bad, 'check', '--git', '--stage', 'S1')
        self.assertEqual(res.code, 1, res.text)
        errors = [line for line in res.out.splitlines() if line.startswith('ERROR: ')]
        self.assertEqual(errors[0], f'ERROR: steps/T-1.md: V-ANCESTOR T-1 is done at {self.c["7"]}, which the '
                                    f'integration branch (main) does not reach')
        self.assertRegex(errors[1], r'^ERROR: steps/T-2\.md: V-SHA T-2 is done at deadbee, which names no commit in '
                                    r'\S+repo$')
        self.assertEqual(len(errors), 2)


if __name__ == '__main__':
    unittest.main()
