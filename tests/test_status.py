"""status, the decision queue and the run hand-off (PT-12). status gives per run its steps by status, its estimate, the
actual time of its done steps against their estimates and the remaining time of its open ones; the next run (the
first run in plan order with a step that is open, in progress or waits; --run N names another), its ready steps, its
steps in progress and what holds it back (open decisions with their age, start externals not met, waiting steps,
dependencies outside the run), its gates; the question queue (the open decisions, oldest first, with their age and
the steps they block); the last recorded verify; the remaining time. decisions [--open] gives the register and the
queue; run N --json gives each step's commit too, for a run script that resumes a run.

The fixture status is invented. Every done step is timed by its events, or records no commit, so status needs no git
there (the clock: PLAN_TEST_NOW = NOW, today 2026-03-05):
- run 1: T-1 45 min (1-2 h), T-2 24 (0.5-1.5 h), REV-1 45 (1-1 h): 114 minutes against 3.5 h, ratio 0.54;
- run 2: T-3 60 (2-3 h), T-4 15 (docs, done without a commit, 0.5-0.5 h), REV-2 60 (1-2 h): 135 against 4.5 h, 0.5;
- run 3, the next run: T-5 done (30 min, 1-1 h); T-6 ready, with the open gate glass-ok; T-7 named Q1 (open since
  2026-03-01: 4 days); T-8 in progress (started 2026-03-04 09:40); T-9 waits on Q1 and names it; T-10 needs the
  open start external paint and depends on T-6 (in the run: no blocker of the run) and on the waiting T-9; REV-3, a
  review, proceeds past T-9;
- run 4, stage S2, which needs the open start external shop-open: T-11 names Q1 and depends on T-7 (run 3), T-12 is a
  refresh step (no done step of its kind: no reference), REV-4;
- Q2 (open since 2026-03-04) blocks no step; the last verify event is run 2's, recorded on 2026-03-03 at 11:45.
The kinds' ratios: build 0.5, 0.4, 0.4, 0.5 (median 0.45), review 0.75 and 0.67, docs 0.5."""
import random
import shutil
import tomllib

import test_output
import test_times
from plantest import FIXTURES, PlanTestCase, tree_bytes
from test_output import envelope

NOW = '2026-03-05T09:00:00+01:00'
LAST_VERIFY = {'ts': '2026-03-03T11:45:00+01:00', 'event': 'verify', 'step': '', 'sha': '5555555',
               'by': 'orchestrator', 'note': '--run 2: 2 commits: 2 scope checked, 0 scope not recorded, 0 naming no '
                                             'step; 0 errors, 0 warnings'}


class StatusCase(PlanTestCase):
    def run_s(self, plan, *args, now=NOW, env=None):
        return self.plan(plan, *args, env=dict({'PLAN_TEST_NOW': now}, **(env or {})))

    def data(self, plan, *args, now=NOW, env=None):
        return envelope(self.run_s(plan, '--json', *args, now=now, env=env), args[0])['data']

    def edit(self, plan, rel, *pairs):
        p = plan / rel
        text = p.read_text(encoding='utf-8')
        for old, new in pairs:
            self.assertIn(old, text, rel)
            text = text.replace(old, new)
        p.write_text(text, encoding='utf-8')


class Status(StatusCase):
    def test_goldens(self):
        """status, decisions and the run hand-off as text and JSON on the fixtures status, gates and rich-sample; each
        JSON golden passes the validator; nothing in the plans changes (pure reads)."""
        cases = [('status', ('status',), 'status.txt'), ('status', ('status', '--json'), 'status.json'),
                 ('status', ('status', '--run', '4'), 'status-run4.txt'), ('status', ('decisions',), 'decisions.txt'),
                 ('status', ('decisions', '--open', '--json'), 'decisions-open.json'),
                 ('status', ('run', '3', '--json'), 'run-3.json'),
                 ('gates', ('status', '--source', 'events'), 'status.txt'),
                 ('gates', ('decisions', '--open'), 'decisions-open.txt'),
                 ('rich-sample', ('decisions',), 'decisions.txt'), ('rich-sample', ('decisions', '--json'),
                                                                    'decisions.json')]
        copies = {name: self.fixture(name) for name in ('status', 'gates', 'rich-sample')}
        before = {name: tree_bytes(p) for name, p in copies.items()}
        for fixture, args, golden in cases:
            with self.subTest(fixture=fixture, args=args):
                res = self.run_s(copies[fixture], *args)
                self.assertEqual((res.code, res.err), (0, ''), res.text)
                if '--json' in args:
                    envelope(res, args[0])
                self.assertGolden(f'{fixture}/{golden}', res.out)
        for name, p in copies.items():
            self.assertEqual(tree_bytes(p), before[name], f'{name}: a read command wrote')

    def test_the_next_run_and_what_holds_it_back(self):
        """Run 3: a dependency inside the run only orders it (T-10 on T-6, REV-3 on the others), a review's waiting
        dependency is a note, the met kiln holds nothing."""
        n = self.data(self.fixture('status'), 'status')['next']
        self.assertEqual((n['id'], n['stage'], n['title'], n['ready']), (3, 'S1', 'The third lantern', ['T-6']))
        self.assertEqual(n['in_progress'], [{'id': 'T-8', 'since': '2026-03-04T09:40:00+01:00'}])
        self.assertEqual(n['decisions'], [{'id': 'Q1', 'since': '2026-03-01', 'age': 4, 'steps': ['T-7', 'T-9']}])
        self.assertEqual(n['externals'], [{'id': 'paint', 'title': 'The paint delivery', 'status': 'open',
                                           'steps': ['T-10']}])
        self.assertEqual(n['waiting'], [{'id': 'T-9', 'on': 'Q1', 'note': 'the hinge waits for the handle\'s metal',
                                         'steps': ['T-10']}])
        self.assertEqual(n['dependencies'], [])
        self.assertEqual(n['gates'], [{'id': 'glass-ok', 'title': 'Approval of the frosted glass', 'status': 'open',
                                       'steps': ['T-6']}])

    def test_another_run_names_its_dependencies_outside_the_run(self):
        plan = self.fixture('status')
        data = self.data(plan, 'status', '--run', '4')
        n = data['next']
        self.assertEqual((data['run'], n['id'], n['ready'], n['in_progress']), (4, 4, [], []))
        self.assertEqual(n['decisions'], [{'id': 'Q1', 'since': '2026-03-01', 'age': 4, 'steps': ['T-11']}])
        self.assertEqual(n['externals'], [{'id': 'shop-open', 'title': 'The shop\'s own plan: its counter',
                                           'status': 'open', 'steps': ['T-11', 'T-12', 'REV-4']}])
        self.assertEqual(n['dependencies'], [{'id': 'T-7', 'status': 'open', 'run': 3, 'steps': ['T-11']}])
        text = self.run_s(plan, 'status', '--run', '4').out
        self.assertIn('\nrun 4 (S2): Lanterns for the shop\n  ready: none\n', text)
        self.assertIn('\n  dependency T-7 (run 3) is open: T-11\n', text)

    def test_the_next_run_moves_on_and_ends(self):
        """With run 3's open steps dropped, run 4 is next, and T-11's dependency on the dropped T-7 (no replaced_by)
        holds it for good; with run 4's dropped too, no run is next."""
        plan = self.fixture('status')
        for sid, status in (('T-6', 'open'), ('T-7', 'open'), ('T-8', 'in_progress'), ('T-9', 'waits'),
                            ('T-10', 'open'), ('REV-3', 'open')):
            self.edit(plan, f'steps/{sid}.md', (f'status = "{status}"', 'status = "dropped"'))
        data = self.data(plan, 'status')
        self.assertEqual(data['next']['id'], 4)
        self.assertEqual(data['next']['dependencies'], [{'id': 'T-7', 'status': 'dropped', 'run': 3,
                                                         'steps': ['T-11']}])
        self.assertEqual(data['runs'][2]['counts'], {'open': 0, 'in_progress': 0, 'waits': 0, 'done': 1,
                                                     'dropped': 6, 'other': 0})
        self.assertEqual(data['decisions'][0]['steps'], ['T-11'], 'a dropped step is held back by nothing')
        for sid in ('T-11', 'T-12', 'REV-4'):
            self.edit(plan, f'steps/{sid}.md', ('status = "open"', 'status = "dropped"'))
        data = self.data(plan, 'status')
        self.assertIsNone(data['next'])
        text = self.run_s(plan, 'status').out
        self.assertIn('\n  run 3  S1  1 done, 6 dropped  7-9.5 h  actual 30 min against 1 h: ratio 0.5\n', text)
        self.assertIn('\nnext run: none (no run has a step that is open, in progress or waits)\n', text)

    def test_the_queue_oldest_first_with_ages_and_the_steps_it_blocks(self):
        plan = self.fixture('status')
        queue = self.data(plan, 'decisions', '--open')['queue']
        self.assertEqual([(q['id'], q['since'], q['age'], q['steps']) for q in queue],
                         [('Q1', '2026-03-01', 4, ['T-7', 'T-9', 'T-11']), ('Q2', '2026-03-04', 1, [])])
        self.assertEqual(self.data(plan, 'status')['decisions'], queue)
        later = self.data(plan, 'decisions', now='2026-03-10T23:59:59+01:00')['queue']
        self.assertEqual([q['age'] for q in later], [9, 6], 'the age counts from the clock\'s date')
        self.edit(plan, 'decisions.toml', ('date = "2026-03-04"', 'date = 2026-02-20'))
        self.edit(plan, 'steps/T-12.md', ('decisions = []', 'decisions = ["Q2"]'))
        self.edit(plan, 'steps/T-9.md', ('decisions = ["Q1"]', 'decisions = []'))
        queue = self.data(plan, 'decisions', '--open')['queue']
        self.assertEqual([(q['id'], q['since'], q['age'], q['steps']) for q in queue],
                         [('Q2', '2026-02-20', 13, ['T-12']), ('Q1', '2026-03-01', 4, ['T-7', 'T-9', 'T-11'])],
                         'a TOML date reads too; a waiting step holds by its wait on the decision alone')
        self.assertEqual(self.data(plan, 'status')['next']['decisions'][0]['steps'], ['T-7', 'T-9'],
                         'the next run counts the wait as the queue does')
        self.edit(plan, 'decisions.toml', ('date = "2026-03-01"', 'date = "soon"'))
        queue = self.data(plan, 'decisions', '--open')['queue']
        self.assertEqual([(q['id'], q['since'], q['age']) for q in queue], [('Q2', '2026-02-20', 13),
                                                                           ('Q1', None, None)])
        self.assertIn('\n  Q1  no date  blocks T-7, T-9, T-11\n', self.run_s(plan, 'decisions', '--open').out)
        self.edit(plan, 'decisions.toml', ('date = 2026-02-20', 'date = 2026-03-07'))
        text = self.run_s(plan, 'decisions', '--open').out
        self.assertIn('\n  Q2  since 2026-03-07 (dated 2 days ahead)  blocks T-12\n', text,
                      'the run 2 review\'s NUM-8: a date after today is no negative age')

    def test_a_next_run_that_cannot_go_on_shows_the_run_after_it(self):
        """The run 2 review's NUM-11: run 3 stays the next run while a step of it is open, but when none of its
        steps is ready or in progress (T-6 named by the open Q1, T-8 waiting on it), status also describes run 4, the
        first run after it with an open step; with a ready step it does not."""
        plan = self.fixture('status')
        self.assertIsNone(self.data(plan, 'status')['then'])
        self.edit(plan, 'steps/T-6.md', ('decisions = []', 'decisions = ["Q1"]'))
        self.edit(plan, 'steps/T-8.md', ('status = "in_progress"', 'status = "waits"\nwait = { on = "Q1", note = '
                                                                      '"the metal" }'))
        data = self.data(plan, 'status')
        self.assertEqual((data['next']['id'], data['next']['ready'], data['next']['in_progress']), (3, [], []))
        self.assertEqual((data['then']['id'], data['then']['stage']), (4, 'S2'))
        text = self.run_s(plan, 'status').out
        self.assertIn('\nthen run 4 (S2): ', text)
        self.assertLess(text.index('\nnext run 3 (S1): '), text.index('\nthen run 4 (S2): '))
        self.assertIsNone(self.data(plan, 'status', '--run', '3')['then'], '--run N describes that run only')

    def test_run_json_hours_are_null_without_an_estimate(self):
        """The run 2 review's NUM-13: run --json gives no hours [0.0, 0.0] for a run none of whose steps has an
        estimate (status says no estimate too); the text keeps the baseline's line."""
        plan = self.fixture('status')
        self.assertIsNotNone(self.data(plan, 'run', '2')['hours'])
        for sid in ('T-3', 'T-4', 'REV-2'):
            step = plan / 'steps' / f'{sid}.md'
            step.write_text('\n'.join(x for x in step.read_text(encoding='utf-8').split('\n')
                                      if not x.startswith('hours = ')), encoding='utf-8')
        self.assertIsNone(self.data(plan, 'run', '2')['hours'])
        self.assertIsNone(self.data(plan, 'status')['runs'][1]['hours'])
        self.assertIn('  hours 0-0\n', self.run_s(plan, 'run', '2').out)

    def test_the_register(self):
        data = self.data(self.fixture('status'), 'decisions')
        self.assertFalse(data['open'])
        self.assertEqual([d['id'] for d in data['decisions']], ['D1', 'D2', 'D3', 'Q1', 'Q2', 'X1'])
        by = {d['id']: d for d in data['decisions']}
        self.assertEqual((by['D2']['means'], by['D2']['superseded_by']), ('replaced', 'D3'))
        self.assertEqual((by['X1']['status'], by['X1']['means'], by['X1']['decided_by']),
                         ('orchestrator', 'in_force', 'orchestrator'))
        self.assertEqual((by['D1']['aliases'], by['Q1']['means'], by['Q1']['decided_by']),
                         (['W1'], 'open', 'developer'))
        opened = self.data(self.fixture('status'), 'decisions', '--open')
        self.assertEqual((opened['open'], [d['id'] for d in opened['decisions']]), (True, ['Q1', 'Q2']))

    def test_actual_against_estimate_per_run_and_the_remaining_time(self):
        """The actual time of a run: the minutes of its done steps with a time and an estimate, against the midpoints
        of their hours; the remaining time is the one times gives."""
        plan = self.fixture('status')
        data = self.data(plan, 'status')
        self.assertEqual([(r['id'], r['hours'], r['actual']) for r in data['runs']], [
            (1, [2.5, 4.5], {'steps': 3, 'minutes': 114, 'estimate': 3.5, 'ratio': round(114 / 210, 2),
                             'includes_waiting': False}),
            (2, [3.5, 5.5], {'steps': 3, 'minutes': 135, 'estimate': 4.5, 'ratio': 0.5, 'includes_waiting': False}),
            (3, [7.0, 9.5], {'steps': 1, 'minutes': 30, 'estimate': 1.0, 'ratio': 0.5, 'includes_waiting': False}),
            (4, [2.0, 5.5], None)])
        self.assertEqual(data['runs'][2]['counts'], {'open': 4, 'in_progress': 1, 'waits': 1, 'done': 1, 'dropped': 0,
                                                     'other': 0})
        self.assertEqual(data['remaining'], self.data(plan, 'times')['remaining'])
        build, review = 0.45, (60 / 90 + 0.75) / 2
        run3 = build * (1.5 + 1.0 + 2.0 + 0.5 + 1.0) + review * 1.25
        total = data['remaining']['total']
        self.assertEqual((total['steps'], total['hours']), (['T-6', 'T-7', 'T-8', 'T-9', 'T-10', 'REV-3', 'T-11',
                                                            'T-12', 'REV-4'], [8.0, 14.0]))
        self.assertEqual(data['remaining']['runs'][0]['remaining']['median'], round(run3, 2))
        self.assertEqual(total['remaining']['median'], round(run3 + build * 2.0 + review * 1.0, 2))
        self.assertEqual(total['no_reference'], [{'kind': 'refresh', 'steps': ['T-12'], 'hours': [0.5, 1.0]}])
        text = self.run_s(plan, 'status').out
        self.assertIn(f'\n  run 3  S1  1 done, 6 open (1 in progress, 1 waits)  7-9.5 h  actual 30 min against 1 h: '
                      f'ratio 0.5  remaining {round(run3, 2)} h (', text)
        self.assertIn(', no reference for T-12\n', text)

    def test_the_last_recorded_verify(self):
        plan = self.fixture('status')
        self.assertEqual(self.data(plan, 'status')['last_verify'], LAST_VERIFY)
        self.assertIn('\nlast recorded verify: 2026-03-03 11:45  --run 2: 2 commits: 2 scope checked, 0 scope not '
                      'recorded, 0 naming no step; 0 errors, 0 warnings (by orchestrator)\n',
                      self.run_s(plan, 'status').out)
        events = plan / 'events.jsonl'
        events.write_text(''.join(line + '\n' for line in events.read_text(encoding='utf-8').splitlines()
                                  if '"verify"' not in line), encoding='utf-8')
        self.assertIsNone(self.data(plan, 'status')['last_verify'])
        self.assertIn('\nlast recorded verify: none\n', self.run_s(plan, 'status').out)

    def test_git_only_when_a_time_needs_it(self):
        """Every done step of the fixture has its events or no commit: status runs without git. A done step without
        events that records a commit needs git, as in times; --source events never does."""
        plan = self.fixture('status')
        nogit = {'PATH': str(self.tempdir())}
        self.assertEqual(self.run_s(plan, 'status', env=nogit), self.run_s(plan, 'status'))
        self.edit(plan, 'events.jsonl', ('{"ts": "2026-03-02T09:00:00+01:00", "event": "start", "step": "T-1", "sha": '
                                         '"", "by": "agent", "note": ""}\n', ''))
        res = self.run_s(plan, 'status', env=nogit)
        self.assertEqual((res.code, res.out), (4, ''), res.text)
        self.assertIn('git not found on PATH', res.err)
        data = self.data(plan, 'status', '--source', 'events', env=nogit)
        self.assertEqual(data['runs'][0]['actual']['steps'], 2, 'T-1 has no start event: no time')

    def test_a_plan_without_runs(self):
        plan = self.fixture('two-step')
        shutil.rmtree(plan / 'stages')
        data = self.data(plan, 'status', '--source', 'events')
        self.assertEqual((data['runs'], data['next'], data['last_verify']), ([], None, None))
        text = self.run_s(plan, 'status', '--source', 'events').out
        self.assertIn('\n  no runs\nnext run: none', text)
        self.assertEqual(self.run_s(plan, 'decisions').code, 0)

    def test_usage_errors_write_nothing(self):
        plan = self.fixture('status')
        before = tree_bytes(plan)
        res = self.run_s(plan, 'status', '--run', '9')
        self.assertEqual((res.code, res.out, res.err), (2, '', 'plan.py: status --run 9: no run 9 (the runs: 1, 2, 3, '
                                                               '4)\n'))
        for args, now in ((('status', '--source', 'clock'), NOW), (('status', '--run', 'x'), NOW),
                          (('decisions', 'Q1'), NOW), (('decisions', '--json', '--all'), NOW),
                          (('status',), 'tomorrow'), (('decisions',), 'tomorrow')):
            with self.subTest(args=args, now=now):
                res = self.run_s(plan, *args, now=now)
                self.assertEqual((res.code, res.out), (2, ''), res.text)
        self.assertEqual(tree_bytes(plan), before)

    def test_run_json_gives_each_steps_commit(self):
        """For a run script that resumes a run: the done steps' commits (none for a step closed without one)."""
        plan = self.fixture('status')
        steps = self.data(plan, 'run', '2')['steps']
        self.assertEqual([(s['id'], s['commit']) for s in steps], [('T-3', '4444444'), ('T-4', 'none'),
                                                                    ('REV-2', '5555555')])
        steps = self.data(plan, 'run', '3')['steps']
        self.assertEqual([(s['id'], s['commit'], s['ready']) for s in steps][:3],
                         [('T-5', '6666666', False), ('T-6', None, True), ('T-7', None, False)])

    def test_shuffled_files_give_identical_bytes(self):
        """status and decisions, text and JSON, on copies whose files were written in another order and whose tables
        and front-matter lines are shuffled (events.jsonl keeps its order: it is a log)."""
        calls = [('status',), ('status', '--run', '4'), ('decisions',), ('decisions', '--open')]
        calls += [args + ('--json',) for args in calls]
        for name in ('status', 'gates'):
            plain = self.fixture(name)
            source = () if name == 'status' else ('--source', 'events')
            want = {args: self.run_s(plain, *args, *(source if args[0] == 'status' else ())) for args in calls
                    if name == 'status' or '--run' not in args}
            for seed in (1, 2):
                rng, dst = random.Random(seed), self.tempdir() / name
                files = sorted(p for p in (FIXTURES / name).rglob('*') if p.is_file())
                rng.shuffle(files)
                for p in files:
                    rel = p.relative_to(FIXTURES / name)
                    text = p.read_text(encoding='utf-8')
                    if rel.parts[0] == 'steps':
                        text = test_output.shuffle_front_matter(text, rng)
                    elif p.suffix == '.toml' and rel.name != 'plan.toml':
                        text = test_output.shuffle_tables(text, rng)
                        self.assertEqual(tomllib.loads(text).keys(),
                                         tomllib.loads(p.read_text(encoding='utf-8')).keys())
                    (dst / rel).parent.mkdir(parents=True, exist_ok=True)
                    (dst / rel).write_text(text, encoding='utf-8')
                self.assertNotEqual(tree_bytes(dst), tree_bytes(FIXTURES / name))
                for args, res in want.items():
                    with self.subTest(fixture=name, seed=seed, args=args):
                        self.assertEqual(res.code, 0, res.text)
                        self.assertEqual(self.run_s(dst, *args, *(source if args[0] == 'status' else ())), res)


class OnGit(test_times.History):
    """status on the replayed history of test_times: the actual times come from git where a done step has no events,
    and the remaining time is the one times gives."""

    def test_status_takes_its_times_as_times_does(self):
        plan = self.plan_copy()
        data = envelope(self.run_t(plan, '--json', 'status'), 'status')['data']
        self.assertEqual(data['remaining'], self.data(plan)['remaining'])
        self.assertEqual(data['runs'][0]['actual'], {'steps': 3, 'minutes': 120, 'estimate': 3.5,
                                                     'ratio': round(120 / 210, 2), 'includes_waiting': True},
                         'run 1: T-1 30, T-2 40 and REV-1 50 minutes by git; T-0 has no estimate')
        self.assertEqual(data['runs'][1]['actual']['minutes'], 46 + 20 + 30 + 70, 'run 2: T-3 and T-5 by events')
        n = data['next']
        self.assertEqual((n['id'], n['ready'], n['in_progress']),
                         (3, ['T-6', 'T-7'], [{'id': 'T-8', 'since': '2026-03-03T10:40:00+01:00'}]))
        text = self.run_t(plan, 'status').out
        self.assertIn('  run 1  S1  4 done  2.5-4.5 h  actual 120 min against 3.5 h: ratio 0.57 (includes waiting)\n',
                      text)
        self.assertIn('  in progress: T-8 (since 2026-03-03 10:40)\n', text)
