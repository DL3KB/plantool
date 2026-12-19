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
                      requires_git, shared, tree_bytes)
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
    """The scratch history, built once for the module's classes (plantest.shared); self.plan_copy() gives a plan of
    one's own pointed at it."""

    @classmethod
    def setUpClass(cls):
        def build():
            tmp = Path(tempfile.mkdtemp(prefix='plantest-verify-'))
            records = replay.parse_log(LOG)
            return tmp, (tmp, records, replay.replay(records, tmp / 'repo', checkout=True))

        cls.tmp, cls.records, cls.shas = shared('test_verify.History', build)
        cls.repo = cls.tmp / 'repo'
        cls.c = {r.sha[0]: cls.shas[r.sha] for r in cls.records}         # '1' -> the replayed c1, ...
        cls.c['0'] = cls.shas['0' * 40]
        cls.s = {k: v[:7] for k, v in cls.c.items()}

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
            'verify --run 1: 3 commits: 2 scope checked, 1 scope not recorded, 0 naming no step; 1 error, 0 warnings'])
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
        """Run 2 starts after run 1's last step commit: c3 and c4 name no step yet (T-3 records no commit) and belong
        to it (orphans; c3's protected path is reported too); its open steps T-4 and REV-1 have trailer commits."""
        plan = self.plan_copy()
        data = envelope(self.run_v(plan, '--json', 'verify', '--run', '2'), 'verify')
        self.assertEqual([c['sha'] for c in data['data']['commits']], [self.c[k] for k in '3456'])
        self.assertEqual(sorted((e['code'], e['step'], e['where']) for e in data['errors']), sorted([
            ('V-ORPHAN', '', f'commit {self.s["3"]}'), ('V-SCOPE', '', f'commit {self.s["3"]}'),
            ('V-ORPHAN', '', f'commit {self.s["4"]}'), ('V-ORPHAN', 'REV-1', 'steps/REV-1.md'),
            ('V-ORPHAN', 'T-4', 'steps/T-4.md')]))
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
            'warning: V-LEFTOVER modified src/Lamp.cs: uncommitted, under the may_change of T-1',
            'verify T-1: 1 commit: 1 scope checked, 0 scope not recorded, 0 naming no step; 0 errors, 1 warning'])
        self.assertNotIn('LEFTOVER', self.run_v(plan, 'verify', '--range', f'{self.s["0"]}..{self.s["2"]}').out,
                         'a range is history: no leftover check')

    def test_a_range_and_a_step_with_another_sha(self):
        plan = self.plan_copy()
        data = envelope(self.run_v(plan, '--json', 'verify', '--range', f'{self.s["2"]}..main'), 'verify')['data']
        self.assertEqual([c['sha'] for c in data['commits']], [self.c[k] for k in '3456'])
        self.assertEqual([c['scope'] for c in data['commits']], ['no step', 'no step', 'checked', 'checked'])
        self.assertEqual(data['counts'], {'commits': 4, 'scope_checked': 2, 'scope_not_recorded': 0, 'no_step': 2,
                                          'plan_only': 0})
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
            'note': '--run 1: 3 commits: 2 scope checked, 1 scope not recorded, 0 naming no step; 1 error, 0 '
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



# The run 2 review's history (GIT-2, GIT-3, GIT-5, GIT-11): run 1 is c1 (T-1); c2 names no step and changes a protected
# path between the runs; c3 is run 2's T-3 on a line forked from the base before run 1, which c4 (no step) merges; c5
# is T-2; c6 is a side line (no step) with a protected path, a path outside T-2's scope and one inside, which c7 merges
# with T-2's trailer; c8 is a side line that c9 merges, an "evil" merge (no step) that adds a protected path and a
# path of its own (tests/replay.py gives a merge its first parent's tree and its own listed changes, each with new
# content: a merge that lists a side line's path changes it against both parents, so c4 and c9 list none of those);
# ca is run 3's T-4 and a fix of run 1's T-1 (two trailers); cb names no step after run 3's last step; cc's trailer
# names only an id the plan does not have.
RUNS_LOG = """# An invented log in the format of tests/local/real-commits.txt.
@@commit 0000000000000000000000000000000000000000
@@parents
@@author-date 2026-04-01T09:00:00+02:00
@@commit-date 2026-04-01T09:00:00+02:00
@@subject The base
@@body
@@end-body

A\tsrc/base.txt
@@commit 1111111111111111111111111111111111111111
@@parents 0000000000000000000000000000000000000000
@@author-date 2026-04-01T10:00:00+02:00
@@commit-date 2026-04-01T10:00:00+02:00
@@subject Run 1: the frame
@@body
Plan-Step: T-1
@@end-body

A\tsrc/a1.txt
@@commit 2222222222222222222222222222222222222222
@@parents 1111111111111111111111111111111111111111
@@author-date 2026-04-01T11:00:00+02:00
@@commit-date 2026-04-01T11:00:00+02:00
@@subject Between the runs: a hand edit
@@body
@@end-body

A\tSettings/hand.asset
@@commit 3333333333333333333333333333333333333333
@@parents 0000000000000000000000000000000000000000
@@author-date 2026-04-01T11:30:00+02:00
@@commit-date 2026-04-01T11:30:00+02:00
@@subject Run 2: the side part, on an old line
@@body
Plan-Step: T-3
@@end-body

A\tside/s1.txt
@@commit 4444444444444444444444444444444444444444
@@parents 2222222222222222222222222222222222222222 3333333333333333333333333333333333333333
@@author-date 2026-04-02T09:00:00+02:00
@@commit-date 2026-04-02T09:00:00+02:00
@@subject Merge the side part
@@body
@@end-body
@@commit 5555555555555555555555555555555555555555
@@parents 4444444444444444444444444444444444444444
@@author-date 2026-04-02T10:00:00+02:00
@@commit-date 2026-04-02T10:00:00+02:00
@@subject Run 2: the glass
@@body
Plan-Step: T-2
@@end-body

A\tsrc/a2.txt
@@commit 6666666666666666666666666666666666666666
@@parents 5555555555555555555555555555555555555555
@@author-date 2026-04-02T10:30:00+02:00
@@commit-date 2026-04-02T10:30:00+02:00
@@subject A feature line
@@body
@@end-body

A\tSettings/x.asset
A\tother/out.txt
A\tsrc/feat.txt
@@commit 7777777777777777777777777777777777777777
@@parents 5555555555555555555555555555555555555555 6666666666666666666666666666666666666666
@@author-date 2026-04-02T11:00:00+02:00
@@commit-date 2026-04-02T11:00:00+02:00
@@subject Merge the feature line
@@body
Plan-Step: T-2
@@end-body

A\tSettings/x.asset
A\tother/out.txt
A\tsrc/feat.txt
@@commit 8888888888888888888888888888888888888888
@@parents 7777777777777777777777777777777777777777
@@author-date 2026-04-03T09:00:00+02:00
@@commit-date 2026-04-03T09:00:00+02:00
@@subject Another line
@@body
@@end-body

A\tside/e.txt
@@commit 9999999999999999999999999999999999999999
@@parents 7777777777777777777777777777777777777777 8888888888888888888888888888888888888888
@@author-date 2026-04-03T10:00:00+02:00
@@commit-date 2026-04-03T10:00:00+02:00
@@subject Merge another line, with changes of its own
@@body
@@end-body

A\tzz/evil.txt
A\tSettings/evil.asset
@@commit aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa
@@parents 9999999999999999999999999999999999999999
@@author-date 2026-04-03T11:00:00+02:00
@@commit-date 2026-04-03T11:00:00+02:00
@@subject Run 3: the handle, and run 1's frame fixed
@@body
Plan-Step: T-4
Plan-Step: T-1
@@end-body

M\tsrc/a1.txt
@@commit bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb
@@parents aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa
@@author-date 2026-04-03T12:00:00+02:00
@@commit-date 2026-04-03T12:00:00+02:00
@@subject After run 3's last step
@@body
@@end-body

A\tother/late.txt
@@commit cccccccccccccccccccccccccccccccccccccccc
@@parents bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb
@@author-date 2026-04-03T12:30:00+02:00
@@commit-date 2026-04-03T12:30:00+02:00
@@subject A trailer that names no step of the plan
@@body
Plan-Step: T-1 T-2
@@end-body

M\tother/late.txt
"""
RUNS_STEPS = {    # id: (run, kind, status, commit, may_change)
    'T-1': (1, 'build', 'done', '1111111', ['src/**']), 'T-2': (2, 'build', 'done', '5555555', ['src/**']),
    'T-3': (2, 'build', 'done', '3333333', ['side/**']), 'T-5': (2, 'build', 'done', '', ['src/**']),
    'T-6': (2, 'docs', 'done', 'none', []), 'T-7': (2, 'build', 'done', 'none', ['src/**']),
    'T-4': (3, 'build', 'done', 'aaaaaaa', ['src/**']), 'T-8': (3, 'build', 'open', '', ['src/**'])}


@requires_git
class RunsAndMerges(PlanTestCase):
    """The commits of a run as an exact partition of the branch, merges in the scope check, and done steps that no
    commit names (the run 2 review's GIT-2, GIT-3, GIT-5 and GIT-11)."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix='plantest-runs-'))
        records = replay.parse_log(RUNS_LOG)
        shas = replay.replay(records, cls.tmp / 'repo', checkout=True)
        cls.c = {r.sha[0]: shas[r.sha] for r in records}
        cls.s = {k: v[:7] for k, v in cls.c.items()}
        cls.plan_dir = cls.tmp / 'plan'
        files = {'plan.toml': '[ids]\nstep = [\'T-\\d+\']\n\n[steps]\nkinds = ["build", "docs"]\n'
                              'close_without_commit = ["docs"]\n\n[project]\nrepo = "../repo"\nbranch = "main"\n\n'
                              '[git]\nprotected = ["Settings/**"]\n',
                 'decisions.toml': '', 'stages/order.toml': 'order = ["S1"]\n',
                 'stages/S1.toml': '[[stage]]\nid = "S1"\ntitle = "Lamps"\n' + ''.join(
                     f'\n[[run]]\nid = {n}\nstage = "S1"\ntitle = "Run {n}"\nsteps = {json.dumps(ids)}\n'
                     for n, ids in ((1, ['T-1']), (2, ['T-2', 'T-3', 'T-5', 'T-6', 'T-7']), (3, ['T-4', 'T-8']))),
                 'events.jsonl': json.dumps({'ts': '2026-04-02T12:00:00+02:00', 'event': 'force', 'step': 'T-7',
                                             'sha': 'none', 'by': '', 'note': 'built by hand'}) + '\n'}
        for sid, (run, kind, status, commit, scope) in RUNS_STEPS.items():
            files[f'steps/{sid}.md'] = (
                f'+++\nid = "{sid}"\ntitle = "{sid}"\nstage = "S1"\nrun = {run}\nkind = "{kind}"\nstatus = "{status}"\n'
                f'commit = "{commit}"\nhours = [0.5, 1.0]\ndepends_on = []\nneeds = []\ndecisions = []\n'
                f'may_change = {json.dumps(scope)}\ntests = []\nstop_rules = []\n+++\n{sid}.\n')
        for rel, text in files.items():
            (cls.plan_dir / rel).parent.mkdir(parents=True, exist_ok=True)
            (cls.plan_dir / rel).write_text(text, encoding='utf-8')
        replay.remap_recorded(cls.plan_dir, shas)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def run_json(self, *args):
        res = self.plan(self.plan_dir, '--json', *args, env={'PLAN_TEST_NOW': NOW})
        return envelope(res, args[0])

    def test_every_commit_after_the_first_belongs_to_exactly_one_run(self):
        runs = {n: [c['sha'] for c in self.run_json('log', '--run', str(n))['data']['commits']] for n in (1, 2, 3)}
        self.assertEqual(runs[1], [self.c['1']], 'run 3\'s fix commit of T-1 is run 3\'s, not run 1\'s')
        self.assertEqual(sorted(runs[2]), sorted(self.c[k] for k in '234567'),
                         'the commit between the runs, the old line of T-3 without run 1, the merges')
        self.assertEqual(sorted(runs[3]), sorted(self.c[k] for k in '89abc'), 'up to the tip')
        self.assertEqual(sorted(sum(runs.values(), [])), sorted(v for k, v in self.c.items() if k != '0'))

    def test_merges_no_step_commits_and_done_steps_no_commit_names(self):
        two = self.run_json('verify', '--run', '2')
        got = sorted((f['where'], f['code'], f['msg']) for f in two['errors'])
        w = {k: f'commit {v}' for k, v in self.s.items()}
        self.assertEqual(got, sorted([
            (w['2'], 'V-ORPHAN', 'names no step: no trailer, and no step records it'),
            (w['2'], 'V-SCOPE', 'Settings/hand.asset: a protected path ([git] protected)'),
            (w['6'], 'V-ORPHAN', 'names no step: no trailer, and no step records it'),
            (w['6'], 'V-SCOPE', 'Settings/x.asset: a protected path ([git] protected)'),
            (w['7'], 'V-SCOPE', 'Settings/x.asset: a protected path ([git] protected); outside the may_change of T-2'),
            (w['7'], 'V-SCOPE', 'other/out.txt: outside the may_change of T-2'),
            ('steps/T-5.md', 'V-ORPHAN', 'T-5 is done in the plan, but no commit names it: it records no commit, no '
                                         'commit of the run carries its trailer, and its kind does not close without '
                                         'a commit')]), 'T-6 (docs) and T-7 (forced) are no orphans')
        three = self.run_json('verify', '--run', '3')
        got = sorted((f['where'], f['code'], f['msg']) for f in three['errors'])
        self.assertEqual(got, sorted([
            (w['8'], 'V-ORPHAN', 'names no step: no trailer, and no step records it'),
            (w['9'], 'V-SCOPE', 'Settings/evil.asset: a protected path ([git] protected), changed by a merge that '
                                'names no step'),
            (w['9'], 'V-SCOPE', 'zz/evil.txt: changed by a merge that names no step (a change of its own, against '
                                'every parent)'),
            (w['b'], 'V-ORPHAN', 'names no step: no trailer, and no step records it'),
            (w['c'], 'V-TRAILER', 'names T-1 T-2, which is not in the plan')]),
            'the clean merge c4 has nothing of its own; cc gets one finding')
        self.assertEqual(three['data']['counts'], {'commits': 5, 'scope_checked': 1, 'scope_not_recorded': 0,
                                                   'no_step': 3, 'plan_only': 0})

    def test_done_at_a_merge_checks_what_it_brings_in(self):
        plan = self.fixture_copy()
        res = self.plan(plan, 'done', 'T-8', self.s['7'], env={'PLAN_TEST_NOW': NOW})
        self.assertEqual((res.code, res.out), (0, f'T-8: done at {self.s["7"]}\n'), res.text)
        warns = ['V-TRAILER carries no "Plan-Step: T-8" trailer',
                 'V-SCOPE Settings/x.asset: a protected path ([git] protected); outside the may_change of T-8',
                 'V-SCOPE other/out.txt: outside the may_change of T-8']
        self.assertEqual(res.err, ''.join(f'warning: commit {self.s["7"]}: {x}\n' for x in warns))
        self.assertTrue((plan / 'steps' / 'T-8.md').read_text(encoding='utf-8').endswith(
            f'- 2026-02-03: done at {self.s["7"]} [warnings: {"; ".join(warns)}]\n'))

    def fixture_copy(self):
        dst = self.tempdir()
        shutil.copytree(self.plan_dir, dst / 'plan')
        text = (dst / 'plan' / 'plan.toml').read_text(encoding='utf-8')
        repo = json.dumps(str(self.tmp / 'repo'))
        (dst / 'plan' / 'plan.toml').write_text(text.replace('repo = "../repo"', f'repo = {repo}'), encoding='utf-8')
        return dst / 'plan'


def invented_log(commits):
    """A log in the '@@commit' format (tests/replay.py) of [(key, parent keys, subject, trailer ids, changes)]: the
    commit <key> has the sha <key> * 40 and is dated an hour after the one before, from 08:00."""
    out = ['# An invented log in the format of tests/local/real-commits.txt.']
    for i, (key, parents, subject, ids, changes) in enumerate(commits):
        date = f'2026-05-01T{8 + i:02d}:00:00+02:00'
        out += [f'@@commit {key * 40}', ' '.join(['@@parents', *(p * 40 for p in parents)]), f'@@author-date {date}',
                f'@@commit-date {date}', f'@@subject {subject}', '@@body', *(f'Plan-Step: {s}' for s in ids),
                '@@end-body'] + (['', *changes] if changes else [])
    return '\n'.join(out) + '\n'


# A branch that the plan shares with another plan (README: the commits of a run, [git] run_commits). The other plan's
# commits name no step: c1 before the plan's first step commit, c4 between run 1 and run 2, c6 between two step commits
# of run 2, c8 after run 2's last step commit. c7 is the fix commit of run 2's review T-4 that also names run 1's T-1.
# Run 3 (T-5, open) has no commit.
SHARED_LOG = invented_log([
    ('0', '', 'The base', (), ['A\tsrc/base.txt']),
    ('1', '0', 'Another plan: before the first step', (), ['A\tother/one.txt']),
    ('2', '1', 'Run 1: the frame', ('T-1',), ['A\tsrc/a1.txt']),
    ('3', '2', 'Run 1: the glass', ('T-2',), ['A\tsrc/a2.txt']),
    ('4', '3', 'Another plan: between the runs', (), ['A\tother/two.txt']),
    ('5', '4', 'Run 2: the handle', ('T-3',), ['A\tsrc/a3.txt']),
    ('6', '5', 'Another plan: inside run 2', (), ['A\tother/three.txt']),
    ('7', '6', 'Run 2 review: the frame fixed', ('T-4', 'T-1'), ['M\tsrc/a1.txt']),
    ('8', '7', 'Another plan: after run 2', (), ['A\tother/four.txt'])])
SHARED_STEPS = {    # id: (run, kind, recorded commit (done) or '' (open), may_change)
    'T-1': (1, 'build', '2222222', ['src/**']), 'T-2': (1, 'build', '3333333', ['src/**']),
    'T-3': (2, 'build', '5555555', ['src/**']), 'T-4': (2, 'review', '7777777', ['src/**']),
    'T-5': (3, 'build', '', ['src/**'])}
# Run 2's first step commit (c3, T-3) sits on a side line that forks from the base before run 1 and is merged after it
# (c4, no step); c1 (before run 1) and c6 (after run 2) are the other plan's.
SIDE_LOG = invented_log([
    ('0', '', 'The base', (), ['A\tsrc/base.txt']),
    ('1', '0', 'Another plan: before the first step', (), ['A\tother/one.txt']),
    ('2', '1', 'Run 1: the frame', ('T-1',), ['A\tsrc/a1.txt']),
    ('3', '0', 'Run 2: the side part, forked before run 1', ('T-3',), ['A\tside/s1.txt']),
    ('4', '23', 'Merge the side part', (), []),
    ('5', '4', 'Run 2 review: the handle', ('T-4',), ['A\tsrc/a4.txt']),
    ('6', '5', 'Another plan: after run 2', (), ['A\tother/four.txt'])])
SIDE_STEPS = {'T-1': (1, 'build', '2222222', ['src/**']), 'T-3': (2, 'build', '3333333', ['side/**']),
              'T-4': (2, 'review', '5555555', ['src/**']), 'T-5': (3, 'build', '', ['src/**'])}
# Run 2's step commits c3 (after the other plan's c2) and c4 (on a side line forked from the base) do not reach each
# other; the merge c5 (no step) joins them, c6 is run 2's review, c7 the other plan's. MERGE_LOGS: the merge names c3's
# line first, or c4's (as a `git pull` names the local line first).
MERGE_LOGS = {order: invented_log([
    ('0', '', 'The base', (), ['A\tsrc/base.txt']),
    ('1', '0', 'Run 1: the frame', ('T-1',), ['A\tsrc/a1.txt']),
    ('2', '1', 'Another plan: between the runs', (), ['A\tother/two.txt']),
    ('3', '2', 'Run 2: the handle', ('T-3',), ['A\tsrc/a3.txt']),
    ('4', '0', 'Run 2: the side part', ('T-4',), ['A\tside/s4.txt']),
    ('5', order, 'Merge the side part', (), []),
    ('6', '5', 'Run 2 review: the hinge', ('T-5',), ['A\tsrc/a6.txt']),
    ('7', '6', 'Another plan: after run 2', (), ['A\tother/seven.txt'])]) for order in ('34', '43')}
MERGE_STEPS = {'T-1': (1, 'build', '1111111', ['src/**']), 'T-3': (2, 'build', '3333333', ['src/**']),
               'T-4': (2, 'build', '4444444', ['side/**']), 'T-5': (2, 'review', '6666666', ['src/**'])}


def runs_plan(folder, repo, steps, run_commits=None):
    """A plan folder for steps ({id: (run, kind, recorded commit, may_change)}: done when it records a commit, else
    open) on the branch main of repo; run_commits: the value of [git] run_commits, None for no such line."""
    runs = {}
    for sid, (run, *_) in steps.items():
        runs.setdefault(run, []).append(sid)
    files = {'plan.toml': '[ids]\nstep = [\'T-\\d+\']\n\n[steps]\nkinds = ["build", "review"]\n\n[project]\n'
                          f'repo = {json.dumps(str(repo))}\nbranch = "main"\n' +
                          ('' if run_commits is None else f'\n[git]\nrun_commits = {json.dumps(run_commits)}\n'),
             'decisions.toml': '', 'stages/order.toml': 'order = ["S1"]\n',
             'stages/S1.toml': '[[stage]]\nid = "S1"\ntitle = "Lamps"\n' + ''.join(
                 f'\n[[run]]\nid = {n}\nstage = "S1"\ntitle = "Run {n}"\nsteps = {json.dumps(ids)}\n'
                 for n, ids in runs.items())}
    for sid, (run, kind, commit, scope) in steps.items():
        files[f'steps/{sid}.md'] = (
            f'+++\nid = "{sid}"\ntitle = "{sid}"\nstage = "S1"\nrun = {run}\nkind = "{kind}"\n'
            f'status = "{"done" if commit else "open"}"\ncommit = "{commit}"\nhours = [0.5, 1.0]\ndepends_on = []\n'
            f'needs = []\ndecisions = []\nmay_change = {json.dumps(scope)}\ntests = []\nstop_rules = []\n+++\n{sid}.\n')
    for rel, text in files.items():
        (Path(folder) / rel).parent.mkdir(parents=True, exist_ok=True)
        (Path(folder) / rel).write_text(text, encoding='utf-8')
    return Path(folder)


@requires_git
class SharedBranch(PlanTestCase):
    """[git] run_commits (1.0.1) on a branch that the plan shares with another plan's commits: "branch", the default,
    gives 1.0.0's commits of a run (every commit after the plan's first belongs to one run, the newest run's up to the
    tip); "steps" gives each run its own span, from its first step commits (one per line that a merge joins, whichever
    parent the merge names first) to its last, and the commits outside every span to no run."""

    # repository: (its log, the steps of its plans); plan: (its repository, [git] run_commits or None for no line)
    REPOS = {'shared': (SHARED_LOG, SHARED_STEPS), 'side': (SIDE_LOG, SIDE_STEPS),
             'merge-34': (MERGE_LOGS['34'], MERGE_STEPS), 'merge-43': (MERGE_LOGS['43'], MERGE_STEPS)}
    PLANS = {'default': ('shared', None), 'branch': ('shared', 'branch'), 'steps': ('shared', 'steps'),
             'side': ('side', 'steps'), 'merge-34': ('merge-34', 'steps'), 'merge-43': ('merge-43', 'steps')}

    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix='plantest-shared-'))
        cls.shas, cls.plans = {}, {}
        for repo, (log, _) in cls.REPOS.items():
            records = replay.parse_log(log)
            shas = replay.replay(records, cls.tmp / f'{repo}-repo', checkout=True)
            cls.shas[repo] = {r.sha[0]: shas[r.sha] for r in records}
        for name, (repo, value) in cls.PLANS.items():
            plan = runs_plan(cls.tmp / name, cls.tmp / f'{repo}-repo', cls.REPOS[repo][1], value)
            replay.remap_recorded(plan, {k * 40: v for k, v in cls.shas[repo].items()})
            cls.plans[name] = plan
        cls.c, cls.side = cls.shas['shared'], cls.shas['side']

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def doc(self, name, *args, code=0):
        """The JSON envelope of a command on the plan name, with no warning of its own (no W-CONFIG-KEY)."""
        res = self.plan(self.plans[name], '--json', *args, env={'PLAN_TEST_NOW': NOW})
        self.assertEqual(res.code, code, res.text)
        doc = envelope(res, args[0])
        self.assertEqual(doc['warnings'], [], res.out)
        return doc

    def keys(self, name, commits):
        """The commits of a JSON result as the keys of the log of the plan's repository (PLANS, REPOS)."""
        back = {v: k for k, v in self.shas[self.PLANS[name][0]].items()}
        return ''.join(back[c['sha']] for c in commits)

    def run_keys(self, name, *runs):
        """[the commits of log --run n as keys for each n of runs] on the plan name."""
        return [self.keys(name, self.doc(name, 'log', '--run', str(n))['data']['commits']) for n in runs]

    def test_branch_is_the_default_and_gives_1_0_0s_commits(self):
        """The other plan's commits after run 1 belong to run 2, the newest run with step commits, the last one (c8)
        too, and each of them is a V-ORPHAN of run 2; c1, before the plan's first step commit, belongs to no run.
        "branch" says the same as no run_commits line, in JSON and in text."""
        docs = {name: [self.doc(name, 'log', '--run', str(n)) for n in (1, 2, 3)] +
                [self.doc(name, 'verify', '--run', '2', code=1)] for name in ('default', 'branch')}
        self.assertEqual(docs['branch'], docs['default'])
        *runs, two = docs['branch']
        self.assertEqual([self.keys('branch', r['data']['commits']) for r in runs], ['23', '45678', ''])
        self.assertEqual(sorted((f['where'], f['code']) for f in two['errors']),
                         sorted((f'commit {self.c[k][:7]}', 'V-ORPHAN') for k in '468'))
        self.assertEqual(two['data']['counts'], {'commits': 5, 'scope_checked': 2, 'scope_not_recorded': 0,
                                                 'no_step': 3, 'plan_only': 0})
        self.assertEqual(*(self.plan(self.plans[name], 'verify', '--run', '2') for name in ('default', 'branch')))

    def test_steps_gives_each_run_its_own_span(self):
        """Run 1 is c2 and c3, run 2 c5 to c7 (only c6, inside its span, names no step: V-ORPHAN), run 3 none; c1, c4
        and c8 belong to no run. Text and JSON agree on the commits and the counts."""
        self.assertEqual(self.run_keys('steps', 1, 3), ['23', ''])
        one = self.doc('steps', 'verify', '--run', '1')
        self.assertEqual((one['errors'], one['data']['counts']), ([], {
            'commits': 2, 'scope_checked': 2, 'scope_not_recorded': 0, 'no_step': 0, 'plan_only': 0}))
        two = self.doc('steps', 'verify', '--run', '2', code=1)
        s = {k: v[:7] for k, v in self.c.items()}
        self.assertEqual([(f['where'], f['code'], f['msg']) for f in two['errors']],
                         [(f'commit {s["6"]}', 'V-ORPHAN', 'names no step: no trailer, and no step records it')])
        self.assertEqual(two['data']['counts'], {'commits': 3, 'scope_checked': 2, 'scope_not_recorded': 0,
                                                 'no_step': 1, 'plan_only': 0})
        self.assertEqual(self.keys('steps', two['data']['commits']), '567')
        self.assertEqual(self.doc('steps', 'log', '--run', '2')['data']['commits'],
                         [{k: v for k, v in c.items() if k != 'scope'} for c in two['data']['commits']])
        rows = [f'{s["5"]}  2026-05-01 13:00  T-3  Run 2: the handle',
                f'{s["6"]}  2026-05-01 14:00  no step  Another plan: inside run 2',
                f'{s["7"]}  2026-05-01 15:00  T-4, T-1  Run 2 review: the frame fixed']
        text = self.plan(self.plans['steps'], 'verify', '--run', '2')
        self.assertEqual((text.code, text.err), (1, ''), text.text)
        self.assertEqual(text.out.splitlines(), rows[:2] + [
            f'ERROR: commit {s["6"]}: V-ORPHAN names no step: no trailer, and no step records it', rows[2],
            'verify --run 2: 3 commits: 2 scope checked, 0 scope not recorded, 1 naming no step; 1 error, 0 warnings'])
        log = self.plan(self.plans['steps'], 'log', '--run', '2')
        self.assertEqual((log.code, log.err), (0, ''), log.text)
        self.assertEqual(log.out.splitlines(), rows + ['3 commits: 2 with a trailer, 0 by a recorded commit, 1 naming '
                                                       'no step'])

    def test_steps_leaves_plain_log_ranges_and_check_git_as_they_are(self):
        """Plain log still runs from the plan's first step commit to the tip, a range is what git log gives, and
        check --git (its V-ORPHAN is about steps, not commits) says what it says with "branch"."""
        self.assertEqual(self.keys('steps', self.doc('steps', 'log')['data']['commits']), '2345678')
        rng = f'{self.c["0"]}..main'
        docs = [self.doc(name, 'verify', '--range', rng, code=1) for name in ('steps', 'branch')]
        self.assertEqual(docs[0], docs[1])
        self.assertEqual(sorted(f['where'] for f in docs[0]['errors']),
                         sorted(f'commit {self.c[k][:7]}' for k in '1468'))
        self.assertEqual(*(self.plan(self.plans[name], 'check', '--git') for name in ('steps', 'branch')))

    def test_a_fix_that_also_names_a_step_of_run_1_is_run_2s(self):
        """c7 names run 2's review T-4 and run 1's T-1: a step commit of run 2, the latest of them (as in 1.0.0), so
        run 1 still ends at c3, and run 2, from its first step commit c5, ends at c7."""
        one, two = (self.doc('steps', 'log', '--run', n)['data']['commits'] for n in ('1', '2'))
        self.assertEqual(self.keys('steps', one), '23')
        self.assertEqual([(c['sha'], [x['id'] for x in c['steps']]) for c in two],
                         [(self.c['5'], ['T-3']), (self.c['6'], []), (self.c['7'], ['T-4', 'T-1'])])

    def test_a_side_line_forked_before_run_1_does_not_pull_run_1_in(self):
        """Run 2's first step commit (c3) forks from the base: run 2 is c3, the merge and c5, without run 1's c2, the
        other plan's c1 (which run 1's step commits reach) and c6 (after its last step commit)."""
        self.assertEqual(self.run_keys('side', 1), ['2'])
        two = self.doc('side', 'verify', '--run', '2')
        self.assertEqual(two['errors'], [])
        self.assertEqual(self.keys('side', two['data']['commits']), '345')
        self.assertEqual(two['data']['counts'], {'commits': 3, 'scope_checked': 2, 'scope_not_recorded': 0,
                                                 'no_step': 0, 'plan_only': 0})
        self.assertEqual([c['scope'] for c in two['data']['commits']], ['checked', 'merge', 'checked'])

    def test_a_runs_span_does_not_depend_on_the_order_of_a_merges_parents(self):
        """c3 and c4 are both first step commits of run 2 (neither reaches another one of the run), so the parents of
        both bound it: run 2 is c3 to c6 whichever line the merge c5 names first, and the other plan's c2 (before c3)
        and c7 (after c6) are in no run."""
        for name in ('merge-34', 'merge-43'):
            with self.subTest(name):
                two = self.doc(name, 'verify', '--run', '2')
                self.assertEqual((two['errors'], sorted(self.keys(name, two['data']['commits']))), ([], list('3456')))
                self.assertEqual(two['data']['counts'], {'commits': 4, 'scope_checked': 3, 'scope_not_recorded': 0,
                                                         'no_step': 0, 'plan_only': 0})
                self.assertEqual(self.run_keys(name, 1), ['1'])

    def test_a_run_without_step_commits_has_none_and_the_tip_is_in_no_run(self):
        """Run 3 has no step commit: no commits, also as the run after the newest run with step commits, whose span
        still ends at its last step commit (c8 is in no run)."""
        three = self.doc('steps', 'verify', '--run', '3')
        self.assertEqual((three['errors'], three['data']['commits'], three['data']['counts']['commits']), ([], [], 0))
        self.assertEqual(self.run_keys('steps', 2, 3), ['567', ''])

    def test_an_unknown_value_exits_2_with_one_line_naming_both(self):
        """Any other value, of any type, gets the one line that names both values (not "must be a string")."""
        plan = self.tempdir() / 'plan'
        shutil.copytree(self.plans['steps'], plan)
        toml = plan / 'plan.toml'
        text = toml.read_text(encoding='utf-8')
        for value in ('"tip"', '"Steps"', '""', '1', '["steps"]'):
            toml.write_text(text.replace('run_commits = "steps"', f'run_commits = {value}'), encoding='utf-8')
            for args in (('check',), ('log', '--run', '2'), ('verify', '--run', '2')):
                with self.subTest(value=value, args=args):
                    res = self.plan(plan, *args)
                    self.assertEqual((res.code, res.out, len(res.err.splitlines())), (2, '', 1), res.text)
                    self.assertIn('[git] run_commits = ', res.err)
                    self.assertIn('must be "branch" (', res.err)
                    self.assertIn(' or "steps" (', res.err)


@requires_git
class OddRepositories(PlanTestCase):
    """Paths with line breaks or bytes that are not UTF-8 (the run 2 review's GIT-8 and SAF-7), and a filter program
    that git status cannot run (SAF-10). The plan (fixture d4: T-1, open, may_change src/**) sits inside a scratch
    repository whose last commit carries T-1's trailer."""

    def repo_with(self, paths, files=None):
        repo = self.tempdir() / 'repo'
        make_repo(repo, dict({'src/lamp.txt': 'lamp\n'}, **(files or {})), 'Start\n')
        if paths:
            blob = subprocess.run(['git', 'hash-object', '-w', '--stdin'], input=b'odd\n', cwd=repo, env=clean_env(),
                                  capture_output=True, check=True).stdout.decode().strip()
            subprocess.run(['git', 'update-index', '-z', '--add', '--index-info'], cwd=repo, env=clean_env(),
                           input=b''.join(b'100644 %s\t%s\0' % (blob.encode(), p) for p in paths), check=True)
            subprocess.run(['git', 'commit', '-q', '-m', 'Odd paths\n\nPlan-Step: T-1'], cwd=repo, env=clean_env(),
                           capture_output=True, check=True)
        sha = subprocess.run(['git', 'rev-parse', 'HEAD'], cwd=repo, env=clean_env(), capture_output=True,
                             text=True, check=True).stdout.strip()
        return repo, sha, self.fixture('d4', parent=repo, dest_name='plan')

    def test_paths_are_quoted_and_every_line_stays_one_line(self):
        repo, sha, plan = self.repo_with([b'docs/x\n## Forged heading\n- 2026-01-01: done at deadbee.md',
                                          b'docs/bad\xff\xfe.md', b'out/tab\there.txt'])
        res = self.plan(plan, '--json', 'verify', 'T-1', '--sha', sha[:7])
        self.assertEqual(res.code, 1, res.text)
        res.out.encode('utf-8')                                  # no lone surrogate: the output is UTF-8
        msgs = sorted(f['msg'] for f in json.loads(res.out)['errors'])
        self.assertEqual(msgs, ['"docs/bad\\377\\376.md": outside the may_change of T-1',
                                '"docs/x\\n## Forged heading\\n- 2026-01-01: done at deadbee.md": outside the '
                                'may_change of T-1', '"out/tab\\there.txt": outside the may_change of T-1'])
        text = self.plan(plan, 'verify', 'T-1', '--sha', sha[:7]).out.splitlines()
        self.assertEqual(len(text), 1 + 3 + 1, text)
        step = plan / 'steps' / 'T-1.md'
        old = step.read_text(encoding='utf-8')
        res = self.plan(plan, 'done', 'T-1', sha[:7])
        self.assertEqual(res.code, 0, res.text)
        new = step.read_text(encoding='utf-8')
        self.assertEqual(new.splitlines()[:-3], old.replace('status = "open"\ncommit = ""',
                                                          f'status = "done"\ncommit = "{sha[:7]}"').splitlines())
        self.assertEqual(new.splitlines()[-3:-1], ['', '## Change log'])
        self.assertTrue(new.splitlines()[-1].startswith(f'- '), new)
        self.assertEqual([x for x in new.splitlines() if x.startswith('#')], ['## Change log'])
        self.assertEqual(read_front_matter(step)['status'], 'done')

    def test_a_filter_git_status_cannot_run_leaves_a_warning(self):
        repo, sha, plan = self.repo_with([], {'src/Lamp.cs': 'lamp\n', '.gitattributes': '*.cs filter=gone\n'})
        subprocess.run(['git', 'commit', '-q', '--allow-empty', '-m', 'Wire\n\nPlan-Step: T-1'], cwd=repo,
                       env=clean_env(), check=True)
        sha = subprocess.run(['git', 'rev-parse', 'HEAD'], cwd=repo, env=clean_env(), capture_output=True, text=True,
                             check=True).stdout.strip()
        for key, value in (('filter.gone.process', str(repo / 'no-such-program')), ('filter.gone.required', 'true')):
            subprocess.run(['git', 'config', key, value], cwd=repo, env=clean_env(), check=True)
        later = os.stat(repo / 'src' / 'Lamp.cs').st_mtime + 120
        os.utime(repo / 'src' / 'Lamp.cs', (later, later))     # stale stat data: status runs the filter
        res = self.plan(plan, 'verify', 'T-1', '--sha', sha[:7])
        self.assertEqual(res.code, 0, res.text)
        self.assertRegex(res.out, r'(?m)^warning: V-LEFTOVER not checked: git status failed in \S+: .+$')
        res = self.plan(plan, 'done', 'T-1', sha[:7])
        self.assertEqual((res.code, res.out), (0, f'T-1: done at {sha[:7]}\n'), res.text)
        self.assertIn('warning: V-LEFTOVER not checked: git status failed', res.err)



@requires_git
class PlanFolderInTheRepository(PlanTestCase):
    """The run 3 review's decision: when the plan folder lies inside the project repository's work tree and the
    repository tracks it, the paths inside the plan folder are the plan's own files. V-SCOPE (done and verify) and
    V-LEFTOVER never flag them, and a commit that changes only them and names no step is no V-ORPHAN: verify and log
    count it as "plan only". A product file outside may_change is still flagged. The plan (fixture d4: T-1, open,
    may_change src/**, repo "..") is committed in <repo>/plan."""

    def scenario(self):
        repo = self.tempdir() / 'repo'
        make_repo(repo, {'src/lamp.txt': 'lamp\n'}, 'Start')
        plan = self.fixture('d4', parent=repo, dest_name='plan')
        env = {'PLAN_TEST_NOW': NOW}

        def git(*a, when=None):
            dates = {'GIT_AUTHOR_DATE': when, 'GIT_COMMITTER_DATE': when} if when else None
            return subprocess.run(['git', *a], cwd=repo, env=clean_env(dates), capture_output=True, text=True,
                                  check=True).stdout.strip()
        git('add', '--', 'plan')
        git('commit', '-q', '-m', 'Add the plan', when='2026-01-01T12:10:00+00:00')
        self.assertEqual(self.plan(plan, 'start', 'T-1', env=env).code, 0)
        (repo / 'src' / 'lamp.txt').write_text('a round lamp\n', encoding='utf-8')
        (repo / 'docs').mkdir()
        (repo / 'docs' / 'notes.md').write_text('notes\n', encoding='utf-8')
        git('add', '--', 'src/lamp.txt', 'docs/notes.md', 'plan')
        git('commit', '-q', '-m', 'Lamp body\n\nPlan-Step: T-1', when='2026-01-01T12:40:00+00:00')
        sha = git('rev-parse', 'HEAD')
        done = self.plan(plan, 'done', 'T-1', sha[:7], env=env)
        git('add', '--', 'plan')
        git('commit', '-q', '-m', 'Record T-1 in the plan', when='2026-01-01T12:41:00+00:00')
        return repo, plan, sha, done

    def test_plan_files_are_the_plans_own(self):
        repo, plan, sha, done = self.scenario()
        self.assertEqual(done.code, 0, done.text)
        self.assertIn('V-SCOPE docs/notes.md: outside the may_change of T-1', done.err)
        self.assertNotIn('plan/', done.err, 'done: no V-SCOPE and no V-LEFTOVER for the plan\'s own files')
        res = self.plan(plan, '--json', 'verify', '--run', '1')
        data = envelope(res, 'verify')['data']
        self.assertEqual(res.code, 1, res.text)
        self.assertEqual([(f['code'], f['msg']) for f in json.loads(res.out)['errors']],
                         [('V-SCOPE', 'docs/notes.md: outside the may_change of T-1')])
        self.assertEqual(data['counts'], {'commits': 2, 'scope_checked': 1, 'scope_not_recorded': 0, 'no_step': 0,
                                          'plan_only': 1})
        self.assertEqual([c['scope'] for c in data['commits']], ['checked', 'plan only'])
        text = self.plan(plan, 'verify', '--run', '1').out.splitlines()
        self.assertTrue(text[-2].endswith('plan only  Record T-1 in the plan'), text)
        self.assertEqual(text[-1], 'verify --run 1: 2 commits: 1 scope checked, 0 scope not recorded, 0 naming no '
                                   'step, 1 plan only; 1 error, 0 warnings')
        log = self.plan(plan, 'log', '--run', '1').out.splitlines()
        self.assertEqual(log[-1], '2 commits: 1 with a trailer, 0 by a recorded commit, 0 naming no step, 1 plan only')
        times = envelope(self.plan(plan, '--json', 'times', '--source', 'git'), 'times')['data']['steps']
        self.assertEqual([(x['id'], x['start'], x['minutes']) for x in times], [
            ('T-1', '2026-01-01T12:00:00+00:00', 40)], 'git times skip the plan-only commit before T-1\'s commit')
        # V-LEFTOVER: an uncommitted file under may_change is flagged, a plan file never
        step = plan / 'steps' / 'T-1.md'
        step.write_text(step.read_text(encoding='utf-8').replace('may_change = ["src/**"]', 'may_change = ["**"]'),
                        encoding='utf-8')
        (repo / 'src' / 'new.txt').write_text('new\n', encoding='utf-8')
        res = self.plan(plan, 'verify', 'T-1')
        self.assertIn('warning: V-LEFTOVER untracked src/new.txt: uncommitted, under the may_change of T-1', res.out)
        self.assertNotIn('V-LEFTOVER modified plan/', res.out)
        self.assertNotIn('plan/steps', res.out)
        (repo / 'src' / 'new.txt').unlink()
        step.write_text(step.read_text(encoding='utf-8').replace('may_change = ["**"]', 'may_change = ["src/**"]'),
                        encoding='utf-8')
        # a commit that changes a product file and names no step is still an orphan
        (repo / 'src' / 'lamp.txt').write_text('a brighter lamp\n', encoding='utf-8')
        subprocess.run(['git', 'commit', '-q', '-am', 'Brighter'], cwd=repo, env=clean_env(), check=True)
        res = self.plan(plan, 'verify', '--run', '1')
        self.assertEqual(res.code, 1, res.text)
        self.assertIn('V-ORPHAN names no step', res.out)
        self.assertIn('1 naming no step, 1 plan only; 2 errors, 0 warnings', res.out)

    def test_a_plan_folder_outside_the_work_tree_changes_nothing(self):
        repo = self.tempdir() / 'repo'
        make_repo(repo, {'src/lamp.txt': 'lamp\n'}, 'Start')
        plan = self.fixture('d4', dest_name='plan')
        V1_git = V1.Git(str(repo))
        V1_git.plan_rel = None
        self.assertFalse(V1_git.is_plan_path('plan/steps/T-1.md'))
        self.assertFalse(V1_git.plan_only([V1.Change('M', 'plan/steps/T-1.md', '')]))
        V1_git.plan_rel = 'plan'
        self.assertTrue(V1_git.is_plan_path('plan'))
        self.assertTrue(V1_git.is_plan_path('plan/steps/T-1.md'))
        self.assertFalse(V1_git.is_plan_path('planet/x.md'))
        self.assertTrue(V1_git.plan_only([V1.Change('R', 'plan/b.md', 'plan/a.md')]))
        self.assertFalse(V1_git.plan_only([V1.Change('R', 'src/b.md', 'plan/a.md')]))
        self.assertFalse(V1_git.plan_only([]))
        self.assertTrue(plan.is_dir())


if __name__ == '__main__':
    unittest.main()
