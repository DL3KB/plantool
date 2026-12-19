"""start, events and actual times (PT-11): start refuses a blocked step (exit 3; --force with a reason), sets it in
progress and writes a start event; times gives per step the actual minutes (events: start to done; git: the gap from
the commit before, which includes waiting), the estimate and the ratio, per run the span, the gaps between runs, per
kind the median ratio and its range, and the remaining time of the open steps.

One scratch history per class (setUpClass): tests/replay.py replays LOG, an invented log in the '@@commit' format,
into <temporary folder>/repo with its work tree checked out; each test copies the fixture times (plan.toml: repo =
"../repo"; an events.jsonl with synthetic events) next to it, points it at that repository (plantest.link_plan) and
turns the invented shas it records into the replayed ones. Git runs only inside temporary folders, in plantest's clean
environment.

The fixture's numbers (minutes as the clock shows them; ratio: minutes against the midpoint of hours, in minutes):
run 1: T-0 (a done entry, the log's root commit: no time, no estimate), T-1 30 min by git (09:00 to 09:30, 1-2 h:
0.33), T-2 40 (0.5-1.5 h: 0.67), REV-1 50 (1-1 h: 0.83); run 2: T-3 46 by events (08:15 to 09:01; by git 1320, from
the evening before), T-4 20 (0.25-0.75 h: 0.67), T-5 30 by events (docs, done without a commit), REV-2 70 (1-2 h:
0.78); run 3 is open: T-6, T-9 (build), T-8 (build, in progress), T-7 (refresh: no reference), REV-3 (review)."""
import json
import shutil
import tempfile
from pathlib import Path

import replay
from plantest import PlanTestCase, link_plan, read_front_matter, requires_git, tree_bytes
from test_output import envelope

NOW = '2026-03-04T09:05:00+01:00'
LOG = """# An invented log in the format of tests/local/real-commits.txt.
@@commit 0000000000000000000000000000000000000000
@@parents
@@author-date 2026-03-02T09:00:00+01:00
@@commit-date 2026-03-02T09:00:00+01:00
@@subject The workshop
@@body
@@end-body

A\tdocs/workshop.md
@@commit 1111111111111111111111111111111111111111
@@parents 0000000000000000000000000000000000000000
@@author-date 2026-03-02T09:30:00+01:00
@@commit-date 2026-03-02T09:30:00+01:00
@@subject The first frame
@@body
Plan-Step: T-1
@@end-body

A\tsrc/frame1.cs
@@commit 2222222222222222222222222222222222222222
@@parents 1111111111111111111111111111111111111111
@@author-date 2026-03-02T10:10:40+01:00
@@commit-date 2026-03-02T10:10:40+01:00
@@subject The first glass
@@body
Plan-Step: T-2
@@end-body

A\tsrc/glass1.cs
@@commit 3333333333333333333333333333333333333333
@@parents 2222222222222222222222222222222222222222
@@author-date 2026-03-02T11:00:00+01:00
@@commit-date 2026-03-02T11:00:00+01:00
@@subject Run 1: review fixes
@@body
Plan-Step: REV-1
@@end-body

M\tsrc/frame1.cs
@@commit 4444444444444444444444444444444444444444
@@parents 3333333333333333333333333333333333333333
@@author-date 2026-03-03T09:00:00+01:00
@@commit-date 2026-03-03T09:00:00+01:00
@@subject The second frame
@@body
Plan-Step: T-3
@@end-body

A\tsrc/frame2.cs
@@commit 5555555555555555555555555555555555555555
@@parents 4444444444444444444444444444444444444444
@@author-date 2026-03-03T09:20:00+01:00
@@commit-date 2026-03-03T09:20:00+01:00
@@subject The second glass
@@body
Plan-Step: T-4
@@end-body

A\tsrc/glass2.cs
@@commit 6666666666666666666666666666666666666666
@@parents 5555555555555555555555555555555555555555
@@author-date 2026-03-03T10:30:00+01:00
@@commit-date 2026-03-03T10:30:00+01:00
@@subject Run 2: review fixes
@@body
Plan-Step: REV-2
@@end-body

M\tsrc/glass2.cs
@@commit 7777777777777777777777777777777777777777
@@parents 6666666666666666666666666666666666666666
@@author-date 2026-03-04T09:40:00+01:00
@@commit-date 2026-03-04T09:40:00+01:00
@@subject The third frame
@@body
Plan-Step: T-6
@@end-body

A\tsrc/frame3.cs
"""


@requires_git
class History(PlanTestCase):
    """The scratch history, built once for the class; self.plan_copy() gives a plan of one's own pointed at it."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix='plantest-times-'))
        cls.records = replay.parse_log(LOG)
        cls.shas = replay.replay(cls.records, cls.tmp / 'repo', checkout=True)
        cls.repo = cls.tmp / 'repo'
        cls.c = {r.sha[0]: cls.shas[r.sha] for r in cls.records}         # '1' -> the replayed c1, ...
        cls.s = {k: v[:7] for k, v in cls.c.items()}

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def plan_copy(self, edits=()):
        """A copy of the fixture times pointed at the class's repository; edits: (file, old, new) text changes."""
        plan = link_plan(self.fixture('times', dest_name='plan'), self.repo)
        replay.remap_recorded(plan, self.shas)
        for rel, old, new in edits:
            p = plan / rel
            text = p.read_text(encoding='utf-8')
            self.assertIn(old, text)
            p.write_text(text.replace(old, new), encoding='utf-8')
        return plan

    def run_t(self, plan, *args, now=NOW, env=None):
        return self.plan(plan, *args, env=dict({'PLAN_TEST_NOW': now}, **(env or {})))

    def data(self, plan, *args, env=None):
        return envelope(self.run_t(plan, '--json', 'times', *args, env=env), 'times')['data']

    def events(self, plan):
        return [json.loads(line) for line in (plan / 'events.jsonl').read_text(encoding='utf-8').splitlines()]

    def labels(self):
        out = {sha: f'<c{k}>' for k, sha in sorted(self.c.items())}
        out.update({sha[:7]: f'<c{k}>' for k, sha in sorted(self.c.items())})
        return out


class Times(History):
    def test_goldens(self):
        plan = self.plan_copy()
        before = tree_bytes(plan.parent)
        for args, name in ((('times',), 'times.txt'), (('times', '--by-kind', '--remaining'), 'times-kinds.txt'),
                           (('times', '--json'), 'times.json'), (('times', '--source', 'git'), 'times-git.txt'),
                           (('times', '--source', 'events', '--json'), 'times-events.json'),
                           (('times', '--run', '2', '--by-kind', '--remaining'), 'times-run2.txt')):
            with self.subTest(args=args):
                res = self.run_t(plan, *args)
                self.assertEqual((res.code, res.err), (0, ''), res.text)
                if '--json' in args:
                    envelope(res, 'times')
                self.assertGolden(f'times/{name}', res.out, replace=self.labels())
        self.assertEqual(tree_bytes(plan.parent), before, 'times is a pure read')

    def test_per_step_events_else_git(self):
        data = self.data(self.plan_copy())
        got = {x['id']: (x['minutes'], x['source'], x['includes_waiting'], x['ratio']) for x in data['steps']}
        self.assertEqual(got, {
            'T-0': (None, None, False, None), 'T-1': (30, 'git', True, 0.33), 'T-2': (40, 'git', True, 0.67),
            'REV-1': (50, 'git', True, 0.83), 'T-3': (46, 'events', False, 0.31), 'T-4': (20, 'git', True, 0.67),
            'T-5': (30, 'events', False, 0.67), 'REV-2': (70, 'git', True, 0.78)})
        self.assertEqual([x['id'] for x in data['steps']], ['T-0', 'T-1', 'T-2', 'REV-1', 'T-3', 'T-4', 'T-5',
                                                            'REV-2'], 'plan order')
        t0 = data['steps'][0]
        self.assertEqual((t0['hours'], t0['note']), (None, f'its commit {self.s["0"]} has no commit before it'))
        self.assertEqual(data['steps'][4]['start'], '2026-03-03T08:15:30+01:00')
        self.assertEqual([(r['id'], r['minutes'], r['includes_waiting'], r['steps']) for r in data['runs']],
                         [(1, 120, True, 3), (2, 135, True, 4)])
        self.assertEqual(data['gaps'], [{'from': 1, 'to': 2, 'minutes': 1275}])

    def test_kinds_and_the_remaining_time(self):
        """build: T-1 0.33, T-2 0.67, T-3 0.31, T-4 0.67 (median of four: the mean of the middle two, 0.5); review
        0.83 and 0.78; docs 0.67; refresh has no done step: no reference. Run 3: T-6 1.5 h × 0.5, T-8 2 h × 0.5, T-9
        0.75 h × 0.5, REV-3 1.25 h × 0.81; T-7 (refresh) has no reference."""
        data = self.data(self.plan_copy())
        self.assertEqual(data['kinds'], [
            {'kind': 'build', 'steps': 4, 'median': 0.5, 'low': 0.31, 'high': 0.67},
            {'kind': 'review', 'steps': 2, 'median': 0.81, 'low': 0.78, 'high': 0.83},
            {'kind': 'docs', 'steps': 1, 'median': 0.67, 'low': 0.67, 'high': 0.67},
            {'kind': 'refresh', 'steps': 0, 'median': None, 'low': None, 'high': None},
            {'kind': None, 'steps': 0, 'median': None, 'low': None, 'high': None}])
        build = sorted([30 / 90, 40 / 60, 46 / 150, 20 / 30])
        review = sorted([50 / 60, 70 / 90])
        med = (build[1] + build[2]) / 2 * (1.5 + 2.0 + 0.75) + (review[0] + review[1]) / 2 * 1.25
        low = build[0] * (1.5 + 2.0 + 0.75) + review[0] * 1.25
        high = build[-1] * (1.5 + 2.0 + 0.75) + review[-1] * 1.25
        run3 = data['remaining']['runs'][0]
        self.assertEqual(run3, {
            'id': 3, 'steps': ['T-6', 'T-7', 'T-8', 'T-9', 'REV-3'], 'hours': [4.5, 8.0],
            'remaining': {'median': round(med, 2), 'low': round(low, 2), 'high': round(high, 2)},
            'no_reference': [{'kind': 'refresh', 'steps': ['T-7'], 'hours': [0.5, 1.0]}], 'no_estimate': []})
        self.assertEqual(data['remaining']['total'], dict(run3, id=None))
        self.assertEqual(len(data['remaining']['runs']), 1, 'runs 1 and 2 have no open step')
        text = self.run_t(self.plan_copy(), 'times', '--remaining').out
        self.assertIn(f'  run 3    5 open steps, 4.5-8 h estimated: {round(med, 2)} h ({round(low, 2)}-'
                      f'{round(high, 2)} h); no reference: refresh (T-7, 0.5-1 h)\n', text)

    def test_the_git_source_includes_waiting(self):
        data = self.data(self.plan_copy(), '--source', 'git')
        got = {x['id']: (x['minutes'], x['note']) for x in data['steps']}
        self.assertEqual(got['T-3'], (1320, ''), 'from the evening before: the gap includes the night')
        self.assertEqual(got['T-5'], (None, 'it records no commit'))
        self.assertEqual(data['gaps'], [{'from': 1, 'to': 2, 'minutes': 0}], 'git: a run starts where one ends')
        self.assertTrue(all(x['includes_waiting'] for x in data['steps'] if x['minutes'] is not None))

    def test_the_events_source_needs_no_git_the_default_does(self):
        plan = self.plan_copy()
        nogit = {'PATH': str(self.tempdir())}
        res = self.run_t(plan, 'times', '--source', 'events', '--by-kind', env=nogit)
        self.assertEqual(res.code, 0, res.text)
        data = self.data(plan, '--source', 'events', env=nogit)
        self.assertEqual({x['id']: x['minutes'] for x in data['steps'] if x['minutes'] is not None},
                         {'T-3': 46, 'T-5': 30})
        self.assertEqual({x['id']: x['note'] for x in data['steps']}['T-1'], 'no done event')
        res = self.run_t(plan, 'times', env=nogit)
        self.assertEqual((res.code, res.out), (4, ''), res.text)
        self.assertIn('git not found on PATH', res.err)

    def test_a_shared_commit_or_one_the_repository_lacks_gives_no_time(self):
        plan = self.plan_copy()
        (plan / 'steps' / 'T-2.md').write_text((plan / 'steps' / 'T-2.md').read_text(encoding='utf-8').replace(
            f'commit = "{self.c["2"]}"', f'commit = "{self.s["1"]}"'), encoding='utf-8')
        (plan / 'steps' / 'T-4.md').write_text((plan / 'steps' / 'T-4.md').read_text(encoding='utf-8').replace(
            f'commit = "{self.c["5"]}"', 'commit = "deadbee"'), encoding='utf-8')
        notes = {x['id']: (x['minutes'], x['note']) for x in self.data(plan)['steps']}
        self.assertEqual(notes['T-1'], (None, f'it shares its commit {self.s["1"]} with T-2'))
        self.assertEqual(notes['T-2'], (None, f'it shares its commit {self.s["1"]} with T-1'))
        self.assertEqual(notes['T-4'], (None, 'its commit deadbee is not in the repository'))

    def test_one_run_and_the_usage_errors(self):
        plan = self.plan_copy()
        data = self.data(plan, '--run', '2')
        self.assertEqual([x['id'] for x in data['steps']], ['T-3', 'T-4', 'T-5', 'REV-2'])
        self.assertEqual((data['run'], [r['id'] for r in data['runs']], data['gaps']), (2, [2], []))
        self.assertEqual([k['kind'] for k in data['kinds']], ['build', 'review', 'docs'])
        self.assertEqual(data['remaining'], {'runs': [], 'total': {
            'id': None, 'steps': [], 'hours': [0.0, 0.0], 'remaining': {'median': 0.0, 'low': 0.0, 'high': 0.0},
            'no_reference': [], 'no_estimate': []}})
        for args in (('times', '--run', '9'), ('times', '--source', 'clock'), ('times', '--run', 'x')):
            with self.subTest(args=args):
                res = self.run_t(plan, *args)
                self.assertEqual((res.code, res.out), (2, ''), res.text)


class Start(History):
    def test_start_sets_in_progress_and_writes_one_event(self):
        plan = self.plan_copy()
        path = plan / 'steps' / 'T-6.md'
        old = path.read_text(encoding='utf-8')
        res = self.run_t(plan, 'start', 'T-6', '--by', 'agent')
        self.assertEqual((res.code, res.out, res.err), (0, 'T-6: in progress\n', ''), res.text)
        self.assertEqual(path.read_text(encoding='utf-8'), old.replace('status = "open"', 'status = "in_progress"'))
        self.assertEqual(self.events(plan)[-1], {'ts': NOW, 'event': 'start', 'step': 'T-6', 'sha': '', 'by': 'agent',
                                                 'note': ''})
        before = tree_bytes(plan)
        res = self.run_t(plan, 'start', 'T-6')
        self.assertEqual((res.code, res.out, res.err), (0, 'T-6: in progress already; nothing changed\n', ''))
        self.assertEqual(tree_bytes(plan), before)
        self.assertEqual(self.run_t(plan, 'start', 'T-8', '--quiet'), (0, '', ''), 'in progress already')

    def test_a_blocked_step_is_refused_unless_forced(self):
        plan = self.plan_copy()
        before = tree_bytes(plan)
        res = self.run_t(plan, 'start', 'T-9')
        self.assertEqual((res.code, res.out), (3, ''), res.text)
        self.assertEqual(res.err, 'ERROR: steps/T-9.md: T-9 is blocked (dep): dependency T-6 is open\n'
                                  'plan.py: start T-9: refused, nothing was written (--force REASON starts it '
                                  'anyway)\n')
        self.assertEqual(tree_bytes(plan), before)
        res = self.run_t(plan, 'start', 'T-9', '--force', 'the handle needs no frame', '--by', 'orchestrator')
        self.assertEqual((res.code, res.out, res.err), (0, 'T-9: in progress (forced: the handle needs no frame)\n',
                                                        ''), res.text)
        self.assertEqual(read_front_matter(plan / 'steps' / 'T-9.md')['status'], 'in_progress')
        self.assertEqual(self.events(plan)[-2:], [
            {'ts': NOW, 'event': 'force', 'step': 'T-9', 'sha': '', 'by': 'orchestrator',
             'note': 'the handle needs no frame; E-START-BLOCKED T-9 is blocked (dep): dependency T-6 is open'},
            {'ts': NOW, 'event': 'start', 'step': 'T-9', 'sha': '', 'by': 'orchestrator', 'note': ''}])

    def test_a_waiting_dependency_reads_as_a_wait(self):
        """A start refused for a waiting dependency is a wait, not a failure: the blocker's kind says so."""
        plan = self.plan_copy([('steps/T-6.md', 'status = "open"', 'status = "waits"\nwait = { on = "glass", note = '
                                                                    '"the glass is late" }')])
        res = self.run_t(plan, 'start', 'T-9')
        self.assertEqual(res.code, 3, res.text)
        self.assertIn('ERROR: steps/T-9.md: T-9 is blocked (waits): dependency T-6 waits (on glass)\n', res.err)
        res = self.run_t(plan, 'start', 'T-6')
        self.assertEqual(res.code, 3, res.text)
        self.assertIn('ERROR: steps/T-6.md: T-6 waits (on glass); only an open step starts\n', res.err)

    def test_done_and_dropped_steps_are_refused(self):
        plan = self.plan_copy([('steps/T-7.md', 'status = "open"', 'status = "dropped"')])
        before = tree_bytes(plan)
        for sid, msg in (('T-1', 'T-1 is done; only an open step starts'),
                         ('T-7', 'T-7 is dropped; only an open step starts')):
            with self.subTest(step=sid):
                res = self.run_t(plan, 'start', sid)
                self.assertEqual((res.code, res.out), (3, ''), res.text)
                self.assertIn(f'ERROR: steps/{sid}.md: {msg}\n', res.err)
        self.assertEqual(tree_bytes(plan), before)

    def test_usage_errors_and_a_bad_clock_write_nothing(self):
        plan = self.plan_copy()
        before = tree_bytes(plan)
        for args, now in ((('start', 'T-0'), NOW), (('start', 'T-99'), NOW), (('start', 'T-6', '--force', ''), NOW),
                          (('start', 'T-6', '--json'), NOW), (('start',), NOW), (('start', 'T-6'), 'tomorrow')):
            with self.subTest(args=args, now=now):
                res = self.run_t(plan, *args, now=now)
                self.assertEqual((res.code, res.out), (2, ''), res.text)
        self.assertEqual(tree_bytes(plan), before)

    def test_start_then_done_times_the_step_by_its_events(self):
        """start at 09:05, the commit at 09:40, done at 09:50:30: 45 minutes by events; by git the gap from REV-2's
        commit the day before (10:30 to 09:40) is 1390."""
        plan = self.plan_copy()
        self.assertEqual(self.run_t(plan, 'start', 'T-6').code, 0)
        res = self.run_t(plan, 'done', 'T-6', self.s['7'], now='2026-03-04T09:50:30+01:00')
        self.assertEqual((res.code, res.err), (0, ''), res.text)
        self.assertEqual([(e['event'], e['step']) for e in self.events(plan)[-2:]], [('start', 'T-6'),
                                                                                      ('done', 'T-6')])
        rows = {x['id']: x for x in self.data(plan)['steps']}
        self.assertEqual((rows['T-6']['minutes'], rows['T-6']['source'], rows['T-6']['ratio']), (45, 'events', 0.5))
        rows = {x['id']: x for x in self.data(plan, '--source', 'git')['steps']}
        self.assertEqual(rows['T-6']['minutes'], 1390)
