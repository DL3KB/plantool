"""tests-for, wait and resume (PT-14). tests-for <path ...> gives the union of the tests of every step whose may_change
covers one of the paths (read as who reads it; a companion counts for the file or folder it goes with) and that is
done, in progress or waits (--all: any step), with those steps. wait <step> --on <decision or external> [--note]
sets status waits and the wait table {on, note, was} and writes a wait event; resume sets the status it was and takes
the table out, with a resume event; brief prints the wait, or after a resume the resume event's note, before
everything else.

The fixtures are invented: rich-sample for tests-for (its [git] companions are {path}.meta and {dir}.meta), status for
wait and resume (T-7 is open and names the open Q1, T-8 is in progress, T-9 waits on Q1 with a note and no was, T-1 is
done; Q2 is open, D1 has the alias W1; the external paint is open). No git: wait and resume never start it."""
import json

from plantest import PlanTestCase, read_front_matter, tree_bytes
from test_output import envelope

NOW = '2026-03-05T09:00:00+01:00'
LATER = '2026-03-05T10:30:00+01:00'
HARBOR = 'Assets/Scenes/Harbor.unity'
MIST = 'Assets/Beacon/Fog/Mist.cs'
NOTE = 'the handle\'s paint decides "brass or tin" \\ go on with the grip'


class TestsFor(PlanTestCase):
    def test_the_union_of_the_tests_with_their_steps(self):
        """Two paths: the scene (the done T-2 and REV-1 and the open T-3 list it) and a file under T-2's Fog/** and
        REV-1's Beacon/**. Each test once, in natural order, with the steps that list it in plan order; the steps in
        plan order with the paths they cover and the entry that covers each; the open T-3 is left out (its tests
        are not written yet) unless --all, and counts once it waits or is in progress. Goldens in text and JSON."""
        plan = self.fixture('rich-sample')
        before = tree_bytes(plan)
        res = self.plan(plan, 'tests-for', HARBOR, MIST)
        self.assertEqual((res.code, res.err), (0, ''), res.text)
        self.assertGolden('rich-sample/tests-for.txt', res.out)
        res = self.plan(plan, 'tests-for', HARBOR, MIST, '--json')
        self.assertGolden('rich-sample/tests-for.json', res.out)
        data = envelope(res, 'tests-for')['data']
        self.assertEqual([(t['name'], t['steps']) for t in data['tests']],
                         [('FogTests', ['T-2']), ('HarborSceneTests', ['T-2']), ('all EditMode tests', ['REV-1']),
                          ('all PlayMode tests', ['REV-1'])])
        self.assertEqual([(s['id'], [(c['path'], c['via']) for c in s['covers']]) for s in data['steps']],
                         [('T-2', [(HARBOR, HARBOR), (MIST, 'Assets/Beacon/Fog/**')]),
                          ('REV-1', [(HARBOR, HARBOR), (MIST, 'Assets/Beacon/**')])])
        self.assertEqual((data['all'], data['paths'], data['left_out'], data['unmatched']),
                         (False, [HARBOR, MIST], ['T-3'], []))
        res = self.plan(plan, 'tests-for', HARBOR, MIST, '--all')
        self.assertGolden('rich-sample/tests-for-all.txt', res.out)
        data = envelope(self.plan(plan, 'tests-for', '--all', HARBOR, MIST, '--json'), 'tests-for')['data']
        self.assertEqual([(t['name'], t['steps']) for t in data['tests']],
                         [('FogTests', ['T-2']), ('GullTests', ['T-3']), ('HarborSceneTests', ['T-2', 'T-3']),
                          ('all EditMode tests', ['REV-1']), ('all PlayMode tests', ['REV-1'])])
        self.assertEqual(([s['id'] for s in data['steps']], data['all'], data['left_out']),
                         (['T-2', 'REV-1', 'T-3'], True, []))
        self.assertEqual(tree_bytes(plan), before)
        for status in ('in_progress', 'waits'):
            with self.subTest(status=status):
                step = plan / 'steps' / 'T-3.md'
                step.write_text(step.read_text(encoding='utf-8').replace('status = "open"', f'status = "{status}"')
                                .replace(f'status = "{"waits" if status == "in_progress" else "in_progress"}"',
                                         f'status = "{status}"'), encoding='utf-8')
                data = envelope(self.plan(plan, 'tests-for', HARBOR, '--json'), 'tests-for')['data']
                self.assertEqual(([s['id'] for s in data['steps']], data['left_out']), (['T-2', 'REV-1', 'T-3'], []))

    def test_a_path_as_find_prints_it(self):
        """The run 2 review's NUM-14: './' before a path changes nothing, in tests-for and who."""
        plan = self.fixture('rich-sample')
        plain = self.plan(plan, 'tests-for', HARBOR, MIST, '--json')
        dotted = self.plan(plan, 'tests-for', f'./{HARBOR}', f'././{MIST}', '--json')
        self.assertEqual(dotted.out, plain.out)
        self.assertEqual(self.plan(plan, 'who', f'./{HARBOR}').out, self.plan(plan, 'who', HARBOR).out)

    def test_the_steps_are_whos(self):
        """With --all and no companion in play, tests-for names exactly the steps who names, path by path."""
        plan = self.fixture('rich-sample')
        for path in (HARBOR, MIST, 'Assets/Beacon/Lamps/Lamp.cs', 'Docs/Harbor.md', 'Assets/Beacon/Tests/EditMode/'
                     'LampTests.cs', 'Docs/x.md'):
            with self.subTest(path=path):
                who = [s['id'] for s in envelope(self.plan(plan, 'who', path, '--json'), 'who')['data']['steps']]
                data = envelope(self.plan(plan, 'tests-for', path, '--all', '--json'), 'tests-for')['data']
                self.assertEqual([s['id'] for s in data['steps']], who)
                self.assertEqual(sorted({t for s in data['steps'] for t in s['tests']}),
                                 sorted(t['name'] for t in data['tests']))
                data = envelope(self.plan(plan, 'tests-for', path, '--json'), 'tests-for')['data']
                self.assertEqual(([s['id'] for s in data['steps']], data['left_out']),
                                 ([s for s in who if s in ('T-1', 'T-2', 'REV-1')],
                                  [s for s in who if s in ('T-3', 'T-4')]))

    def test_a_companion_maps_to_its_owners_tests(self):
        """The scene's .meta file ({path}.meta) and the Fog folder's ({dir}.meta of Assets/Beacon/Fog/**) bring the
        tests of the steps that cover the scene and the folder; who lists no step for the scene's .meta file."""
        plan = self.fixture('rich-sample')
        meta = HARBOR + '.meta'
        self.assertEqual(self.plan(plan, 'who', meta).out, 'no step lists it\n')
        data = envelope(self.plan(plan, 'tests-for', meta, 'Assets/Beacon/Fog.meta', '--all', '--json'),
                        'tests-for')['data']
        self.assertEqual([s['id'] for s in data['steps']], ['T-2', 'REV-1', 'T-3'])
        covers = {s['id']: [(c['path'], c['via'], c['companion']) for c in s['covers']] for s in data['steps']}
        self.assertEqual(covers, {'T-2': [(meta, HARBOR, '{path}.meta'),
                                          ('Assets/Beacon/Fog.meta', 'Assets/Beacon/Fog/**', '{dir}.meta')],
                                  'REV-1': [(meta, HARBOR, '{path}.meta'),
                                            ('Assets/Beacon/Fog.meta', 'Assets/Beacon/**', None)],
                                  'T-3': [(meta, HARBOR, '{path}.meta')]})
        self.assertEqual([t['name'] for t in data['tests']], ['FogTests', 'GullTests', 'HarborSceneTests',
                                                              'all EditMode tests', 'all PlayMode tests'])
        text = self.plan(plan, 'tests-for', meta, '--all').out
        self.assertIn(f'  T-3          open     run 2  {meta} via {HARBOR} (companion {{path}}.meta)\n', text)

    def test_an_unknown_path_gives_an_empty_union(self):
        plan = self.fixture('rich-sample')
        res = self.plan(plan, 'tests-for', 'Docs/x.md', 'Docs/x.md')
        self.assertEqual((res.code, res.out, res.err),
                         (0, 'tests: none\nsteps: none\nno step lists: Docs/x.md\n', ''))
        data = envelope(self.plan(plan, 'tests-for', 'Docs/x.md', '--json'), 'tests-for')['data']
        self.assertEqual(data, {'all': False, 'paths': ['Docs/x.md'], 'tests': [], 'steps': [], 'left_out': [],
                                'unmatched': ['Docs/x.md']})
        res = self.plan(plan, 'tests-for', 'Docs/Harbor.md')
        self.assertEqual(res.out, 'tests: none\nsteps: none\nleft out (open or dropped; --all adds them): T-4\n')
        res = self.plan(plan, 'tests-for', 'Docs/Harbor.md', '--all')
        self.assertEqual(res.out, 'tests: none\nsteps:\n  T-4          open     run 2  Docs/Harbor.md via '
                                  'Docs/Harbor.md  (no tests)\n')

    def test_an_absolute_path_under_the_repository_and_usage_errors(self):
        plan = self.fixture('rich-sample')
        toml = plan / 'plan.toml'
        toml.write_text(toml.read_text(encoding='utf-8').replace('[project]\n', '[project]\nrepo = ".."\n', 1),
                        encoding='utf-8')
        data = envelope(self.plan(plan, 'tests-for', str(plan.parent / HARBOR), '--json'), 'tests-for')['data']
        self.assertEqual((data['paths'], [s['id'] for s in data['steps']]), ([HARBOR], ['T-2', 'REV-1']))
        res = self.plan(plan, 'tests-for')
        self.assertEqual((res.code, res.out), (2, ''), res.text)


class WaitCase(PlanTestCase):
    def run_w(self, plan, *args, now=NOW):
        return self.plan(plan, *args, env={'PLAN_TEST_NOW': now})

    def events(self, plan):
        p = plan / 'events.jsonl'
        return [json.loads(line) for line in p.read_text(encoding='utf-8').splitlines()] if p.exists() else []

    def edit(self, plan, rel, old, new):
        p = plan / rel
        text = p.read_text(encoding='utf-8')
        self.assertIn(old, text)
        p.write_text(text.replace(old, new), encoding='utf-8')


class WaitAndResume(WaitCase):
    def test_a_round_trip(self):
        """T-7 (open) waits on Q2 with a note, then resumes: status waits and the wait table, a wait event, brief's
        first line; then status open again, the step file byte for byte as it was, a resume event with the wait's
        note, and brief's first line names the resume while the step's round of work is open (also after start);
        a done event closes the round."""
        plan = self.fixture('status')
        step = plan / 'steps' / 'T-7.md'
        before, events = step.read_bytes(), self.events(plan)
        res = self.run_w(plan, 'wait', 'T-7', '--on', 'Q2', '--note', NOTE, '--by', 'orchestrator')
        self.assertEqual((res.code, res.out, res.err), (0, 'T-7: waits on Q2 (decision)\n', ''))
        fm = read_front_matter(step)
        self.assertEqual((fm['status'], fm['wait']), ('waits', {'on': 'Q2', 'note': NOTE, 'was': 'open'}))
        self.assertEqual(self.events(plan), events + [{'ts': NOW, 'event': 'wait', 'step': 'T-7', 'sha': '',
                                                       'by': 'orchestrator', 'note': f'on Q2: {NOTE}'}])
        brief = self.run_w(plan, 'brief', 'T-7').out
        self.assertTrue(brief.startswith(f'Waits on Q2 (decision, open): {NOTE}\n\n# Brief for T-7: The handle  '
                                         f'(stage S1, run 3, build, status waits)\n'), brief)
        data = envelope(self.run_w(plan, 'brief', 'T-7', '--json'), 'brief')['data']
        self.assertEqual((data['wait'], data['resumed']),
                         ({'on': 'Q2', 'kind': 'decision', 'status': 'open', 'note': NOTE}, None))
        res = self.run_w(plan, 'resume', 'T-7', now=LATER)
        self.assertEqual((res.code, res.out, res.err), (0, 'T-7: resumed, open; decision Q2 is still open\n', ''))
        self.assertEqual(step.read_bytes(), before)
        self.assertEqual(self.events(plan)[-1], {'ts': LATER, 'event': 'resume', 'step': 'T-7', 'sha': '', 'by': '',
                                                 'note': f'on Q2: {NOTE}'})
        resumed = f'Resumed 2026-03-05 10:30 after a wait on Q2: {NOTE}\n\n# Brief for T-7: The handle  '
        self.assertTrue(self.run_w(plan, 'brief', 'T-7').out.startswith(resumed + '(stage S1, run 3, build, status '
                                                                                  'open)\n'))
        data = envelope(self.run_w(plan, 'brief', 'T-7', '--json'), 'brief')['data']
        self.assertEqual((data['wait'], data['resumed']), (None, {'ts': LATER, 'by': '', 'note': f'on Q2: {NOTE}'}))
        self.edit(plan, 'decisions.toml', 'id = "Q1"\nvalue = "not answered yet"\nstatus = "open"',
                  'id = "Q1"\nvalue = "a"\nstatus = "binding"')
        self.assertEqual(self.run_w(plan, 'start', 'T-7').code, 0)
        self.assertTrue(self.run_w(plan, 'brief', 'T-7').out.startswith(resumed + '(stage S1, run 3, build, status '
                                                                                  'in_progress)\n'))
        with open(plan / 'events.jsonl', 'a', encoding='utf-8') as f:          # the round closes at a done event
            f.write(json.dumps({'ts': LATER, 'event': 'done', 'step': 'T-7', 'sha': 'none', 'by': '', 'note': ''})
                    + '\n')
        self.assertTrue(self.run_w(plan, 'brief', 'T-7').out.startswith('# Brief for T-7'))

    def test_a_step_in_progress_comes_back_in_progress(self):
        """T-8 (in progress) waits on the external paint without a note: was in_progress; resume sets it back, the
        file as it was; status sees the waiting step while it waits."""
        plan = self.fixture('status')
        step = plan / 'steps' / 'T-8.md'
        before = step.read_bytes()
        self.assertEqual(self.run_w(plan, 'wait', 'T-8', '--on', 'paint').out, 'T-8: waits on paint (external)\n')
        self.assertEqual(read_front_matter(step)['wait'], {'on': 'paint', 'note': '', 'was': 'in_progress'})
        self.assertTrue(self.run_w(plan, 'brief', 'T-8').out.startswith('Waits on paint (external, open)\n\n# Brief'))
        n = envelope(self.run_w(plan, 'status', '--json'), 'status')['data']['next']
        self.assertIn({'id': 'T-8', 'on': 'paint', 'note': None, 'steps': []}, n['waiting'])
        self.assertEqual(n['in_progress'], [])
        res = self.run_w(plan, 'resume', 'T-8', '--by', 'agent', now=LATER)
        self.assertEqual(res.out, 'T-8: resumed, in progress; external paint is still open\n')
        self.assertEqual(step.read_bytes(), before)
        self.assertEqual([(e['event'], e['note'], e['by']) for e in self.events(plan)[-2:]],
                         [('wait', 'on paint', ''), ('resume', 'on paint', 'agent')])
        self.assertTrue(self.run_w(plan, 'brief', 'T-8').out.startswith('Resumed 2026-03-05 10:30 after a wait on '
                                                                        'paint\n\n# Brief'))

    def test_an_alias_names_its_decision_and_status_counts_the_wait(self):
        """--on W1 (D1's alias) stores D1; waiting on the open Q2, T-6 joins the steps Q2 holds back in the queue."""
        plan = self.fixture('status')
        self.assertEqual(self.run_w(plan, 'wait', 'T-6', '--on', 'W1').code, 0)
        self.assertEqual(read_front_matter(plan / 'steps' / 'T-6.md')['wait']['on'], 'D1')
        self.assertEqual(self.run_w(plan, 'resume', 'T-6').code, 0)
        self.assertEqual(self.run_w(plan, 'wait', 'T-6', '--on', 'Q2').code, 0)
        queue = envelope(self.run_w(plan, 'decisions', '--open', '--json'), 'decisions')['data']['queue']
        self.assertEqual([(q['id'], q['steps']) for q in queue], [('Q1', ['T-7', 'T-9', 'T-11']), ('Q2', ['T-6'])])

    def test_the_same_wait_again_changes_nothing_and_another_is_refused(self):
        plan = self.fixture('status')
        self.assertEqual(self.run_w(plan, 'wait', 'T-7', '--on', 'Q2', '--note', 'a note').code, 0)
        before = tree_bytes(plan)
        res = self.run_w(plan, 'wait', 'T-7', '--on', 'Q2', '--note', 'a note', now=LATER)
        self.assertEqual((res.code, res.out, res.err), (0, 'T-7: waits on Q2 already; nothing changed\n', ''))
        for args, msg in ((('wait', 'T-7', '--on', 'Q1'), 'T-7 waits already (on Q2); only an open step or one in '
                                                          'progress waits; resume it first'),
                          (('wait', 'T-7', '--on', 'Q2'), 'T-7 waits already (on Q2); only an open step or one in '
                                                          'progress waits; resume it first'),
                          (('wait', 'T-1', '--on', 'Q2'), 'T-1 is done; only an open step or one in progress waits'),
                          (('resume', 'T-1'), 'T-1 is done; only a step that waits resumes')):
            with self.subTest(args=args):
                res = self.run_w(plan, *args)
                code = 'E-WAIT-STATUS' if args[0] == 'wait' else 'E-RESUME-STATUS'
                self.assertEqual((res.code, res.out, res.err),
                                 (3, '', f'ERROR: steps/{args[1]}.md: {msg}\nplan.py: {args[0]} {args[1]}: refused, '
                                         f'nothing was written\n'), code)
                self.assertEqual(tree_bytes(plan), before)
        res = self.run_w(plan, 'resume', 'T-6')
        self.assertEqual((res.code, res.out), (0, 'T-6: does not wait (open); nothing changed\n'))
        self.assertEqual(tree_bytes(plan), before)

    def test_a_wait_without_was_resumes_open(self):
        """T-9 waits by hand ({on, note}, no was): resume sets it open and takes the table out; a step that waits
        without any wait table resumes open too."""
        plan = self.fixture('status')
        self.assertEqual(self.run_w(plan, 'resume', 'T-9').out, 'T-9: resumed, open; decision Q1 is still open\n')
        fm = read_front_matter(plan / 'steps' / 'T-9.md')
        self.assertEqual((fm['status'], 'wait' in fm), ('open', False))
        self.assertEqual(self.events(plan)[-1]['note'], 'on Q1: the hinge waits for the handle\'s metal')
        self.edit(plan, 'steps/T-6.md', 'status = "open"', 'status = "waits"')
        self.assertTrue(self.run_w(plan, 'brief', 'T-6').out.startswith('Waits\n\n# Brief for T-6'))
        self.assertEqual(self.run_w(plan, 'resume', 'T-6').out, 'T-6: resumed, open\n')
        self.assertEqual(read_front_matter(plan / 'steps' / 'T-6.md')['status'], 'open')
        self.assertTrue(self.run_w(plan, 'brief', 'T-6').out.startswith('Resumed 2026-03-05 09:00 after a wait\n\n'))

    def test_usage_errors_exit_2_and_write_nothing(self):
        plan = self.fixture('status')
        self.edit(plan, 'decisions.toml', 'aliases = ["W1"]', 'aliases = ["W1", "Q2"]')
        before = tree_bytes(plan)
        for args, err in ((('wait', 'T-99', '--on', 'Q1'), 'plan.py: wait T-99: no step file for T-99\n'),
                          (('resume', 'T-99'), 'plan.py: resume T-99: no step file for T-99\n'),
                          (('wait', 'T-7', '--on', 'Q9'), 'plan.py: wait T-7 --on Q9: no decision (id or alias) or '
                                                         'external of that name in decisions.toml or externals.toml\n'),
                          (('wait', 'T-7', '--on', 'Q2'), 'plan.py: wait T-7 --on Q2: alias Q2 of D1 is also a '
                                                         'decision id\n'),
                          (('wait', 'T-7', '--on', ''), 'plan.py: wait T-7 --on : no decision (id or alias) or '
                                                       'external of that name in decisions.toml or externals.toml\n')):
            with self.subTest(args=args):
                res = self.run_w(plan, *args)
                self.assertEqual((res.code, res.out), (2, ''), res.text)
                self.assertTrue(res.err.endswith(err), res.err)
        for args in (('wait', 'T-7'), ('wait', 'T-7', '--on', 'Q1', '--json'), ('resume', 'T-7', '--json'),
                     ('resume',)):
            with self.subTest(args=args):
                res = self.run_w(plan, *args)
                self.assertEqual((res.code, res.out), (2, ''), res.text)
                self.assertNoTraceback(res)
        self.assertEqual(tree_bytes(plan), before)

    def test_quiet_and_a_bad_clock(self):
        plan = self.fixture('status')
        res = self.plan(plan, 'wait', 'T-7', '--on', 'Q2', '--quiet', env={'PLAN_TEST_NOW': NOW})
        self.assertEqual((res.code, res.out, res.err), (0, '', ''))
        before = tree_bytes(plan)
        res = self.plan(plan, 'resume', 'T-7', env={'PLAN_TEST_NOW': 'today'})
        self.assertEqual((res.code, res.out), (2, ''), res.text)
        self.assertEqual(tree_bytes(plan), before)
        res = self.plan(plan, '--quiet', 'resume', 'T-7', env={'PLAN_TEST_NOW': LATER})
        self.assertEqual((res.code, res.out, res.err), (0, '', ''))
        self.assertEqual(read_front_matter(plan / 'steps' / 'T-7.md')['status'], 'open')

    def test_a_waiting_step_brief_golden(self):
        """T-9 of the status fixture waits on Q1: its brief starts with the wait (text and JSON goldens)."""
        plan = self.fixture('status')
        res = self.run_w(plan, 'brief', 'T-9')
        self.assertEqual((res.code, res.err), (0, ''), res.text)
        self.assertGolden('status/brief-T-9.txt', res.out)
        res = self.run_w(plan, 'brief', 'T-9', '--json')
        envelope(res, 'brief')
        self.assertGolden('status/brief-T-9.json', res.out)
