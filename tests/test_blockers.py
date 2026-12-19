"""Readiness and schedule (PT-5): defects 1, 5 and 6 (fixtures d1, d5, d6), the externals registry, gates and notes
(fixture gates), cycles, and ready against a brute-force definition on random plans."""
import contextlib
import io
import json
import random
import re
import time
from pathlib import Path

from plantest import (PLAN_PY, PlanTestCase, call_plan, counts, findings, load_module, naming, plan_args,
                      ready_marks)

PLAN = load_module(PLAN_PY)


def load(plan_dir):
    """plan.py's Plan for a plan folder and its own plan.toml, loaded in this process."""
    return PLAN.Plan(str(plan_dir), PLAN.load_config(str(Path(plan_dir) / 'plan.toml'), str(plan_dir)))


def check_codes(plan_dir):
    """[(code, where, step)] of check's findings, computed in this process, and its exit code."""
    plan = load(plan_dir)
    cfg = plan.cfg
    with contextlib.redirect_stdout(io.StringIO()):
        code = PLAN.cmd_check(plan, plan_args('check'))
    return [(f.code, f.where, f.step) for f in cfg.findings + plan.findings], code


def readiness(plan_dir, sid):
    return load(plan_dir).readiness(sid)


def edit(path, *pairs):
    """Replace each (old, new) once in a file of a fixture copy."""
    path = Path(path)
    text = path.read_text(encoding='utf-8')
    for old, new in pairs:
        if old not in text:
            raise AssertionError(f'{path.name}: {old!r} not found')
        text = text.replace(old, new, 1)
    path.write_text(text, encoding='utf-8')


def set_done(plan_dir, *sids):
    for sid in sids:
        edit(Path(plan_dir) / 'steps' / f'{sid}.md', ('status = "open"', 'status = "done"'),
             ('commit = ""', 'commit = "abc1234"'))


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

    def test_a_step_relying_on_an_open_decision_is_not_ready(self):
        """Fixed in PT-5 (defect 1)."""
        marks, res = self.ready()
        self.assertNotEqual(marks.get('T-2'), 'READY', res.text)

    def test_a_step_needing_an_unmet_external_is_not_ready(self):
        """Fixed in PT-5 (defect 1)."""
        marks, res = self.ready()
        self.assertNotEqual(marks.get('T-3'), 'READY', res.text)

    def test_a_step_with_a_free_text_need_is_not_ready(self):
        """Fixed in PT-5 (defect 1): a need without a status is a blocker."""
        marks, res = self.ready()
        self.assertNotEqual(marks.get('T-4'), 'READY', res.text)

    def test_ready_all_lists_them_as_blocked_with_reasons(self):
        """Fixed in PT-5 (defect 1): --all marks T-2, T-3 and T-4 blocked and names the open decision Q2."""
        marks, res = self.ready('--all')
        for step in ('T-2', 'T-3', 'T-4'):
            with self.subTest(step=step):
                self.assertEqual(marks.get(step), 'blocked', res.text)
        self.assertTrue(naming(res.out.splitlines(), 'Q2'), res.text)

    def test_the_blockers_are_typed_and_pinned(self):
        plan = self.fixture('d1')
        self.assertEqual([tuple(b) for b in readiness(plan, 'T-2').blockers],
                         [('decision', 'Q2', 'decision Q2 is open (since 2026-01-06)')])
        self.assertEqual([tuple(b) for b in readiness(plan, 'T-3').blockers],
                         [('external', 'parts-delivery', 'external parts-delivery is open')])
        self.assertEqual([tuple(b) for b in readiness(plan, 'T-4').blockers],
                         [('external', 'the stand drawings from the other team',
                           'prerequisite „the stand drawings from the other team“ has no status')])
        self.assertEqual(readiness(plan, 'T-1'), ((), (), ()))
        res = self.plan(plan, 'ready', '--all')
        self.assertGolden('d1/ready-all.txt', res.out)

    def test_a_free_text_need_draws_one_warning_that_says_how_to_convert_it(self):
        res = self.plan(self.fixture('d1'), 'check')
        errors, warnings = findings(res.out)
        self.assertEqual((res.code, errors), (0, []), res.text)
        self.assertEqual(warnings, ['steps/T-4.md: needs „the stand drawings from the other team“, a prerequisite '
                                    'without status (a blocker): add it to externals.toml as an [[external]] (id, '
                                    'title, kind, status, mode) and name its id here'], res.text)

    def test_the_brief_names_the_blocker(self):
        res = self.plan(self.fixture('d1'), 'brief', 'T-3')
        self.assertEqual(res.code, 0, res.text)
        self.assertIn('\nOutside prerequisites: parts-delivery\nBlocked by: external parts-delivery is open: The lamp '
                      'parts from the supplier\n\n## Depends on\n', res.out)
        res = self.plan(self.fixture('d1'), 'brief', 'T-1')
        self.assertNotIn('Blocked by', res.out)

    def test_once_met_the_external_no_longer_blocks(self):
        plan = self.fixture('d1')
        edit(plan / 'externals.toml', ('status = "open"', 'status = "met"'))
        self.assertEqual(ready_marks(self.plan(plan, 'ready').out), {'T-1': 'READY', 'T-3': 'READY'})


class DroppedDependencies(PlanTestCase):
    """d5: T-1 is dropped and T-2 depends on it; T-3 is dropped with replaced_by = T-4, and T-5 depends on T-3."""

    def check(self):
        res = self.plan(self.fixture('d5'), 'check')
        return findings(res.out)[0], res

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

    def test_the_error_and_the_blockers_say_why(self):
        errors, res = self.check()
        self.assertEqual(errors, ['steps/T-2.md: depends on T-1, which is dropped and names no replaced_by'])
        res = self.plan(self.fixture('d5'), 'ready', '--all')
        self.assertGolden('d5/ready-all.txt', res.out)

    def test_a_dropped_dependency_counts_by_its_replacement(self):
        """T-5 waits for T-4, the replacement of its dropped dependency T-3, and is ready once T-4 is done."""
        plan = self.fixture('d5')
        self.assertEqual([tuple(b) for b in readiness(plan, 'T-5').blockers],
                         [('dep', 'T-4', 'dependency T-3 is dropped; its replacement T-4 is open')])
        set_done(plan, 'T-4')
        self.assertEqual(ready_marks(self.plan(plan, 'ready').out).get('T-5'), 'READY')

    def test_replacements_that_lead_nowhere_are_an_error(self):
        plan = self.fixture('d5')
        edit(plan / 'steps' / 'T-4.md', ('status = "open"', 'status = "dropped"'),
             ('stop_rules = []\n', 'stop_rules = []\nreplaced_by = "T-3"\n'))
        found, code = check_codes(plan)
        self.assertIn(('E-DEP-DROPPED', 'steps/T-5.md', 'T-5'), found)
        self.assertEqual(code, 1)
        self.assertEqual([tuple(b) for b in readiness(plan, 'T-5').blockers],
                         [('dep', 'T-3', 'dependency T-3 is dropped and its replacements lead nowhere (T-3 → T-4)')])

    def test_closed_steps_are_exempt(self):
        """A done or dropped step that depends on a dropped step is history: no error."""
        plan = self.fixture('d5')
        set_done(plan, 'T-2')
        self.assertNotIn('E-DEP-DROPPED', [c for c, _, _ in check_codes(plan)[0]])


class ScheduleOrder(PlanTestCase):
    """d6: run 1 holds T-1 (open, depends on T-2 of run 2) and T-5 (done, depends on T-6 of run 2); run 2 lists T-2,
    T-3, T-4, T-6, and T-3 depends on T-4, which comes after it."""

    def check(self):
        res = self.plan(self.fixture('d6'), 'check')
        return findings(res.out)[0], res

    def test_a_dependency_in_a_later_run_is_an_error(self):
        """Fixed in PT-5 (defect 6)."""
        errors, res = self.check()
        self.assertTrue(naming(errors, 'T-1', 'T-2'), res.text)
        self.assertEqual(res.code, 1, res.text)

    def test_a_dependency_later_in_the_same_run_is_an_error(self):
        """Fixed in PT-5 (defect 6)."""
        errors, res = self.check()
        self.assertTrue(naming(errors, 'T-3', 'T-4'), res.text)
        self.assertEqual(res.code, 1, res.text)

    def test_done_steps_are_exempt(self):
        errors, res = self.check()
        self.assertEqual(naming(errors, 'T-5'), [], res.text)

    def test_the_errors_are_pinned(self):
        errors, res = self.check()
        self.assertEqual(errors, ['steps/T-1.md: depends on T-2, which comes later: run 2, after this step\'s run 1',
                                  'steps/T-3.md: depends on T-4, which comes later in run 2'], res.text)
        self.assertEqual([c for c, _, _ in check_codes(self.fixture('d6'))[0]], ['E-DEP-ORDER', 'E-DEP-ORDER'])

    def test_a_dependency_that_is_done_is_exempt_too(self):
        """An open step may depend on a step of a later run once that step is done."""
        plan = self.fixture('d6')
        set_done(plan, 'T-2')
        errors = findings(self.plan(plan, 'check').out)[0]
        self.assertEqual(naming(errors, 'T-1'), [])
        self.assertTrue(naming(errors, 'T-3', 'T-4'))


class Cycles(PlanTestCase):
    """Cycles of depends_on: one error per group of steps that depend on each other in a circle (a strongly
    connected group), with a path through all of them."""

    def plan_with(self, deps):
        """d6 with these depends_on lists (step: [ids]) and every step open."""
        plan = self.fixture('d6')
        for sid, ids in deps.items():
            p = plan / 'steps' / f'{sid}.md'
            text = re.sub(r'(?m)^depends_on = .*$', 'depends_on = ' + json.dumps(ids), p.read_text(encoding='utf-8'))
            p.write_text(text.replace('status = "done"', 'status = "open"'), encoding='utf-8')
        return plan

    def cycle_errors(self, plan):
        res = self.plan(plan, 'check')
        self.assertEqual(res.code, 1, res.text)
        return [e for e in findings(res.out)[0] if 'cycle' in e]

    def test_a_cycle_is_reported_once_with_its_path(self):
        plan = self.plan_with({'T-1': ['T-2'], 'T-2': ['T-3'], 'T-3': ['T-1'], 'T-5': [], 'T-6': []})
        self.assertEqual(self.cycle_errors(plan),
                         ['steps/T-1.md: depends on itself through a cycle: T-1 → T-2 → T-3 → T-1'])
        found = [f for f in check_codes(plan)[0] if f[0] == 'E-DEP-CYCLE']
        self.assertEqual(found, [('E-DEP-CYCLE', 'steps/T-1.md', 'T-1')])

    def test_a_self_dependency_and_two_separate_cycles(self):
        plan = self.plan_with({'T-1': ['T-1'], 'T-2': ['T-3'], 'T-3': ['T-2'], 'T-4': ['T-6'], 'T-6': ['T-4'],
                               'T-5': []})
        self.assertEqual(self.cycle_errors(plan), [
            'steps/T-1.md: depends on itself through a cycle: T-1 → T-1',
            'steps/T-2.md: depends on itself through a cycle: T-2 → T-3 → T-2',
            'steps/T-4.md: depends on itself through a cycle: T-4 → T-6 → T-4'])

    def test_two_cycles_that_share_a_step_are_one_error_naming_every_step(self):
        """T-4 → T-6 → T-4 and T-6 → T-3 → T-6 share T-6: one finding whose path passes T-4, T-6 and T-3 (the run 1
        review's BEH-7: the second cycle's T-3 got no E-DEP-CYCLE)."""
        plan = self.plan_with({'T-1': [], 'T-2': [], 'T-3': ['T-6'], 'T-4': ['T-6'], 'T-6': ['T-4', 'T-3'],
                               'T-5': []})
        self.assertEqual(self.cycle_errors(plan),
                         ['steps/T-3.md: depends on itself through a cycle: T-3 → T-6 → T-4 → T-6 → T-3'])
        cycles = PLAN.dependency_cycles(load(plan))
        self.assertEqual([sorted(set(c)) for c in cycles], [['T-3', 'T-4', 'T-6']])

    def test_many_cycles_in_one_pass(self):
        """1,000 disjoint two-step cycles and a chain of 2,000 steps: 1,000 paths, each in plan order, found in one
        pass (the earlier search ran graphlib once per cycle: quadratic, the run 1 review's SAF-6)."""
        class Steps:
            def __init__(self, deps):
                self.deps = deps

            def ordered_step_ids(self):
                return list(self.deps)

            def entry(self, sid):
                return {'depends_on': self.deps.get(sid, [])}

        deps = {}
        for n in range(1000):
            deps[f'A-{n}'], deps[f'B-{n}'] = [f'B-{n}'], [f'A-{n}']
        for n in range(2000):
            deps[f'C-{n}'] = [f'C-{n + 1}'] if n < 1999 else []
        t = time.perf_counter()
        cycles = PLAN.dependency_cycles(Steps(deps))
        took = time.perf_counter() - t
        self.assertEqual(cycles, [[f'A-{n}', f'B-{n}', f'A-{n}'] for n in range(1000)])
        self.assertLess(took, 1.0)

    def test_the_steps_of_a_cycle_are_blocked_and_ready_still_answers(self):
        plan = self.plan_with({'T-1': ['T-2'], 'T-2': ['T-1'], 'T-5': [], 'T-6': []})
        res = self.plan(plan, 'ready', '--all')
        self.assertEqual(res.code, 0, res.text)
        marks = ready_marks(res.out)
        self.assertEqual((marks['T-1'], marks['T-2'], marks['T-4']), ('blocked', 'blocked', 'READY'), res.text)


class GatesAndWaits(PlanTestCase):
    """gates: T-2 builds three models whose approvals are gates (two met, one open); PACK, the final package, depends
    on T-2 and REV-1, and its stage S2 lists two approval gates; REV-1, a review, depends on T-4 (done) and T-3, which
    waits on the open decision Q2; T-5, a build step, depends on T-3 too. Stage S1 needs workshop-ready (met)."""

    def test_the_fixture_checks_clean(self):
        res = self.plan(self.fixture('gates'), 'check')
        self.assertEqual((res.code, counts(res.out)), (0, (0, 0)), res.text)

    def test_a_step_whose_one_model_is_unapproved_is_ready_and_the_brief_names_that_gate(self):
        plan = self.fixture('gates')
        res = self.plan(plan, 'ready')
        self.assertEqual(ready_marks(res.out).get('T-2'), 'READY', res.text)
        r = readiness(plan, 'T-2')
        self.assertEqual((r.blockers, [b.id for b in r.gates]), ((), ['model-blue']))
        brief = self.plan(plan, 'brief', 'T-2')
        self.assertEqual(brief.code, 0, brief.text)
        self.assertIn('\nGate: model-blue is open: Approval of the blue lantern model\n', brief.out)
        self.assertNotIn('model-red', brief.out.split('## The step')[0])
        self.assertNotIn('Blocked by', brief.out)
        self.assertGolden('gates/brief-T-2.txt', brief.out)

    def test_the_final_package_is_ready_once_its_dependencies_are_done_and_lists_both_gates(self):
        plan = self.fixture('gates')
        res = self.plan(plan, 'ready', '--all')
        self.assertEqual(ready_marks(res.out).get('PACK'), 'blocked', res.text)
        self.assertGolden('gates/ready-all.txt', res.out)
        set_done(plan, 'T-2', 'REV-1')
        res = self.plan(plan, 'ready')
        self.assertEqual(ready_marks(res.out).get('PACK'), 'READY', res.text)
        lines = res.out.splitlines()
        i = next(n for n, line in enumerate(lines) if line.startswith('READY   PACK'))
        self.assertEqual(lines[i + 1], '        gates: checklist-signed of stage S2 is open; field-measure of stage '
                                       'S2 is open', res.text)
        brief = self.plan(plan, 'brief', 'PACK')
        self.assertIn('\nGate: checklist-signed of stage S2 is open: The package checklist answered, or the '
                      'developer\'s word\nGate: field-measure of stage S2 is open: The developer\'s go for the field '
                      'measurement\n', brief.out)
        self.assertNotIn('Blocked by', brief.out)

    def test_the_final_package_brief_names_its_blockers_and_gates(self):
        res = self.plan(self.fixture('gates'), 'brief', 'PACK')
        self.assertEqual(res.code, 0, res.text)
        self.assertGolden('gates/brief-PACK.txt', res.out)

    def test_a_review_whose_dependency_waits_is_ready_with_a_note(self):
        plan = self.fixture('gates')
        res = self.plan(plan, 'ready')
        self.assertEqual(ready_marks(res.out).get('REV-1'), 'READY', res.text)
        self.assertIn('READY   REV-1        run 2  Run 2 review and fix  (1.0-2.0 h)\n        notes: dependency T-3 '
                      'waits (on Q2); review steps proceed past waits\n', res.out)
        r = readiness(plan, 'REV-1')
        self.assertEqual((r.blockers, [tuple(b)[:2] for b in r.notes]), ((), [('waits', 'T-3')]))

    def test_the_same_wait_blocks_a_build_step(self):
        plan = self.fixture('gates')
        self.assertEqual([tuple(b) for b in readiness(plan, 'T-5').blockers],
                         [('waits', 'T-3', 'dependency T-3 waits (on Q2)')])
        self.assertNotIn('T-5', ready_marks(self.plan(plan, 'ready').out))

    def test_run_lists_blockers_notes_and_gates(self):
        res = self.plan(self.fixture('gates'), 'run', '2')
        self.assertEqual(res.code, 0, res.text)
        self.assertGolden('gates/run-2.txt', res.out)

    def test_met_and_dropped_gates_are_not_listed(self):
        plan = self.fixture('gates')
        edit(plan / 'externals.toml', ('status = "open"\nmode = "gate"\nsince', 'status = "dropped"\nmode = "gate"\n'
                                                                                 'since'))
        self.assertEqual(readiness(plan, 'T-2').gates, ())


class ExternalsAndNeeds(PlanTestCase):
    """externals.toml and the needs and gates that name its entries (built on a copy of d1)."""
    GOOD = '[[external]]\nid = "parts-delivery"\ntitle = "Parts"\nkind = "resource"\nstatus = "open"\nmode = "start"\n'

    def plan_with(self, externals, t3=None, t4=None, stage=None):
        """d1 with this externals.toml; t3/t4: (needs, gates) of T-3 and T-4; stage: (needs, gates) of S1."""
        plan = self.fixture('d1')
        (plan / 'externals.toml').write_text(externals, encoding='utf-8')
        for sid, ng in (('T-3', t3), ('T-4', t4)):
            if ng is not None:
                p = plan / 'steps' / f'{sid}.md'
                text = re.sub(r'(?m)^needs = .*$', 'needs = ' + json.dumps(ng[0]) + '\ngates = ' + json.dumps(ng[1]),
                              p.read_text(encoding='utf-8'))
                p.write_text(text, encoding='utf-8')
        if stage is not None:
            edit(plan / 'stages' / 'S1.toml', ('title = "Stage one"\n', 'title = "Stage one"\nneeds = ' +
                                               json.dumps(stage[0]) + '\ngates = ' + json.dumps(stage[1]) + '\n'))
        return plan

    def test_each_wrong_entry_gives_its_code(self):
        cases = {
            'E-EXTERNAL-FIELD': [self.GOOD.replace('title = "Parts"\n', ''),
                                 self.GOOD.replace('"resource"', '"weather"'),
                                 self.GOOD.replace('"start"', '"later"'),
                                 self.GOOD + 'since = 5\n',
                                 '[external]\nid = "parts-delivery"\n'],
            'E-EXTERNAL-STATUS': [self.GOOD.replace('"open"', '"waiting"')],
            'E-EXTERNAL-DUP': [self.GOOD + '\n' + self.GOOD],
            'E-EXTERNAL-ID': [self.GOOD.replace('id = "parts-delivery"', 'id = "parts delivery"'),
                              self.GOOD.replace('id = "parts-delivery"\n', '')],
            'W-EXTERNAL-KEY': [self.GOOD + 'owner = "me"\n', 'version = 1\n' + self.GOOD],
        }
        for code, texts in cases.items():
            for text in texts:
                with self.subTest(code=code, text=text):
                    found = [c for c, where, _ in check_codes(self.plan_with(text))[0] if where == 'externals.toml']
                    self.assertEqual(found, [code])

    def test_a_malformed_externals_file_stops_with_its_place(self):
        """PT-7: malformed TOML is no finding any more (it was E-TOML on externals.toml): every command stops with
        one line '<file>:<line>:<col>: <message>' and exit 2."""
        plan = self.plan_with(self.GOOD + 'title = = 3\n')
        for args in (('check',), ('ready',)):
            with self.subTest(args=args):
                res = self.plan(plan, *args)
                self.assertEqual((res.code, res.out), (2, ''), res.text)
                self.assertRegex(res.err, r'\Aexternals\.toml:7:9: not valid TOML: \S[^\n]*\n\Z')

    def test_a_valid_entry_with_its_optional_keys_is_clean(self):
        text = self.GOOD + 'since = 2026-01-02\nmet_on = "2026-01-09"\nnote = "the supplier said Friday"\n'
        self.assertEqual(check_codes(self.plan_with(text, t4=(['parts-delivery'], [])))[0], [])

    def test_the_mode_decides_and_the_field_must_fit_it(self):
        gate = self.GOOD.replace('mode = "start"', 'mode = "gate"')
        plan = self.plan_with(gate)               # T-3 needs parts-delivery, now a gate
        self.assertCountEqual(check_codes(plan)[0], [('W-NEED-TEXT', 'steps/T-4.md', 'T-4'),
                                                     ('E-EXTERNAL-MODE', 'steps/T-3.md', 'T-3')])
        self.assertEqual(readiness(plan, 'T-3'), ((), (), (PLAN.Blocker('gate', 'parts-delivery',
                                                                         'parts-delivery is open'),)))
        plan = self.plan_with(self.GOOD, t3=([], ['parts-delivery']))      # a start external listed as a gate
        self.assertIn(('E-EXTERNAL-MODE', 'steps/T-3.md', 'T-3'), check_codes(plan)[0])
        self.assertEqual([b.kind for b in readiness(plan, 'T-3').blockers], ['external'])

    def test_a_gate_without_status_warns_and_never_blocks(self):
        plan = self.plan_with(self.GOOD, t4=([], ['the colour sample']))
        res = self.plan(plan, 'check')
        self.assertIn('warning: steps/T-4.md: gates „the colour sample“, a gate without status: add it to '
                      'externals.toml as an [[external]] with mode = "gate" and name its id here\n', res.out)
        self.assertEqual(readiness(plan, 'T-4'), ((), (), (PLAN.Blocker('gate', 'the colour sample',
                                                                         '„the colour sample“ has no status'),)))

    def test_a_need_on_a_dropped_external_blocks_for_good(self):
        plan = self.plan_with(self.GOOD.replace('"open"', '"dropped"'))
        self.assertIn(('E-NEED-DROPPED', 'steps/T-3.md', 'T-3'), check_codes(plan)[0])
        self.assertEqual([tuple(b) for b in readiness(plan, 'T-3').blockers],
                         [('external', 'parts-delivery', 'external parts-delivery is dropped')])
        set_done(plan, 'T-3')
        self.assertNotIn('E-NEED-DROPPED', [c for c, _, _ in check_codes(plan)[0]])

    def test_a_stages_needs_and_gates_count_for_each_of_its_steps(self):
        gate = '\n' + self.GOOD.replace('parts-delivery', 'paint-ok').replace('"start"', '"gate"')
        plan = self.plan_with(self.GOOD + gate, t3=([], []), t4=([], []),
                              stage=(['parts-delivery', 'the harbour permit'], ['paint-ok']))
        found, code = check_codes(plan)
        self.assertEqual(found, [('W-NEED-TEXT', 'stages/S1.toml', '')])
        res = self.plan(plan, 'ready', '--all')
        self.assertEqual(set(ready_marks(res.out).values()), {'blocked'}, res.text)
        self.assertIn('blocked T-1          run 1  Lamp body  (1.0-2.0 h)\n        blocked by: external parts-delivery '
                      'of stage S1 is open; prerequisite „the harbour permit“ of stage S1 has no status\n        '
                      'gates: paint-ok of stage S1 is open\n', res.out)
        edit(plan / 'externals.toml', ('status = "open"', 'status = "met"'))
        edit(plan / 'stages' / 'S1.toml', (', "the harbour permit"', ''))
        self.assertEqual(ready_marks(self.plan(plan, 'ready').out), {'T-1': 'READY', 'T-3': 'READY', 'T-4': 'READY'})

    def test_a_name_counts_once(self):
        """A step's own need and its stage's need name the same external: one blocker, with no stage named."""
        plan = self.plan_with(self.GOOD, stage=(['parts-delivery', 'parts-delivery'], ['parts-delivery']))
        self.assertEqual(readiness(plan, 'T-3'), ((PLAN.Blocker('external', 'parts-delivery',
                                                                'external parts-delivery is open'),), (), ()))

    def test_a_stage_field_must_be_a_list_of_strings(self):
        plan = self.fixture('d1')
        edit(plan / 'stages' / 'S1.toml', ('title = "Stage one"\n', 'title = "Stage one"\nneeds = "parts"\n'))
        self.assertIn(('E-STAGE-FIELD', 'stages/S1.toml', ''), check_codes(plan)[0])


# ---------------------------------------------------------------- ready against a brute-force definition

def toml(v):
    if isinstance(v, str):
        return json.dumps(v, ensure_ascii=False)
    if isinstance(v, list):
        return '[' + ', '.join(toml(x) for x in v) + ']'
    if isinstance(v, dict):
        return '{ ' + ', '.join(f'{k} = {toml(x)}' for k, x in v.items()) + ' }'
    return repr(v)


def random_plan(rng, root):
    """Write a random plan folder into root; returns the model the brute-force definition reads."""
    n = rng.randint(2, 9)
    step_ids = [f'T-{i}' for i in range(1, n + 1)]
    done_ids = [f'T-{i}' for i in range(n + 1, n + 1 + rng.randint(0, 2))]
    ids = step_ids + done_ids
    kinds = ['build', 'review', 'docs']
    m = {'proceed': rng.sample(kinds, rng.choice([0, 1, 1, 2])), 'decisions': {}, 'externals': {}, 'steps': {},
         'done': {}, 'stages': {}}
    for i in range(1, 5):
        m['decisions'][f'D{i}'] = {'status': rng.choice(['binding', 'binding', 'binding', 'open', 'superseded',
                                                         'info']), 'aliases': []}
    dids = sorted(m['decisions'])
    for a in ('W1', 'W2', 'W3'):                   # an alias of no, one or two decisions (two: ambiguous)
        for o in rng.sample(dids, rng.choice([0, 1, 1, 1, 1, 2])):
            m['decisions'][o]['aliases'].append(a)
    if rng.random() < 0.1:                         # an alias equal to another decision's id: ambiguous
        o, other = rng.sample(dids, 2)
        m['decisions'][o]['aliases'].append(other)
    for i in range(1, 5):
        if rng.random() < 0.85:
            x = {'title': f'outside thing {i}', 'kind': 'other',
                 'status': rng.choice(['open', 'met', 'met', 'met', 'dropped'])}
            mode = rng.choice(['start', 'gate', None])
            if mode:
                x['mode'] = mode
            m['externals'][f'x-{i}'] = x
    names = [f'x-{i}' for i in range(1, 5)] + ['a text without status']
    for s in ('S1', 'S2'):
        m['stages'][s] = {'needs': rng.sample(names, rng.choice([0, 0, 0, 1])),
                          'gates': rng.sample(names, rng.choice([0, 1, 1]))}
    runs = {1: [], 2: [], 3: []}
    order = ids[:]
    rng.shuffle(order)
    for sid in order:
        runs[rng.choice([1, 2, 3])].append(sid)
    run_of = {sid: r for r, ss in runs.items() for sid in ss}
    stage_of = {1: 'S1', 2: 'S1', 3: 'S2'}
    statuses = {sid: rng.choice(['open', 'open', 'open', 'in_progress', 'waits', 'waits', 'done', 'done', 'done',
                                 'dropped']) for sid in step_ids}
    settled = [x for x in step_ids if statuses[x] in ('done', 'waits')] + done_ids
    for sid in step_ids:
        status, kind = statuses[sid], rng.choice(kinds)
        # often only finished or waiting dependencies; most often for the kinds that proceed past waits
        pool = settled if settled and rng.random() < (0.7 if kind in m['proceed'] else 0.3) else ids
        deps = rng.sample(pool, min(rng.choice([0, 0, 1, 1, 2, 3]), len(pool)))
        if rng.random() < 0.05:
            deps.append('T-99')                    # unknown
        s = {'status': status, 'kind': kind, 'run': run_of[sid], 'stage': stage_of[run_of[sid]],
             'depends_on': deps, 'decisions': rng.sample(dids + ['W1', 'W2', 'W3', 'D9'], rng.choice([0, 0, 1, 2])),
             'needs': rng.sample(names, rng.choice([0, 0, 0, 1, 2])), 'gates': rng.sample(names, rng.choice([0, 0, 1])),
             'body': rng.choice(['A step.', 'A step.', 'Uses W1 here.', 'Names W2.', 'Mentions D2 and W3.'])}
        if status == 'dropped' and rng.random() < 0.7:
            s['replaced_by'] = rng.choice(ids)
        if status == 'waits' and rng.random() < 0.7:
            s['wait'] = {'on': rng.choice(['D2', 'x-1']), 'note': 'later'}
        m['steps'][sid] = s
    for sid in done_ids:
        d = {}
        status = rng.choice([None, 'done', 'in_progress', 'dropped'])
        if status:
            d['status'] = status
        if status == 'dropped' and rng.random() < 0.5:
            d['replaced_by'] = rng.choice(ids)
        m['done'][sid] = d
    m['order'] = runs[1] + runs[2] + runs[3]
    # the files
    root = Path(root)
    (root / 'steps').mkdir(parents=True)
    (root / 'stages').mkdir()
    (root / 'plan.toml').write_text(f"[ids]\nstep = ['T-\\d+']\n[steps]\nkinds = {toml(kinds)}\n"
                                    f"proceed_past_waits = {toml(m['proceed'])}\n", encoding='utf-8')
    (root / 'decisions.toml').write_text(''.join(
        f'[[decision]]\nid = "{did}"\nvalue = "a"\nstatus = "{d["status"]}"\nmeaning = "m"\ndate = "2026-01-02"\n'
        f'aliases = {toml(d["aliases"])}\n' + ('superseded_by = "D1"\n' if d['status'] == 'superseded' else '') + '\n'
        for did, d in m['decisions'].items()), encoding='utf-8')
    (root / 'externals.toml').write_text(''.join(
        f'[[external]]\nid = "{xid}"\n' + ''.join(f'{k} = {toml(v)}\n' for k, v in x.items()) + '\n'
        for xid, x in m['externals'].items()), encoding='utf-8')
    (root / 'done.toml').write_text(''.join(
        f'[[step]]\nid = "{sid}"\ntitle = "old"\n' + ''.join(f'{k} = {toml(v)}\n' for k, v in d.items()) + '\n'
        for sid, d in m['done'].items()), encoding='utf-8')
    (root / 'stages' / 'order.toml').write_text('order = ["S1", "S2"]\n', encoding='utf-8')
    for s, title, rr in (('S1', 'one', (1, 2)), ('S2', 'two', (3,))):
        st = m['stages'][s]
        (root / 'stages' / f'{s}.toml').write_text(
            f'[[stage]]\nid = "{s}"\ntitle = "{title}"\nneeds = {toml(st["needs"])}\ngates = {toml(st["gates"])}\n' +
            ''.join(f'\n[[run]]\nid = {r}\nstage = "{s}"\ntitle = "run {r}"\nsteps = {toml(runs[r])}\n' for r in rr),
            encoding='utf-8')
    for sid, s in m['steps'].items():
        fm = {'id': sid, 'title': f'step {sid}', 'stage': s['stage'], 'run': s['run'], 'kind': s['kind'],
              'status': s['status'], 'commit': 'abc1234' if s['status'] == 'done' else '', 'hours': [1.0, 2.0],
              'depends_on': s['depends_on'], 'needs': s['needs'], 'decisions': s['decisions'], 'may_change': [],
              'tests': [], 'stop_rules': [], 'gates': s['gates']}
        for k in ('replaced_by', 'wait'):
            if k in s:
                fm[k] = s[k]
        (root / 'steps' / f'{sid}.md').write_text(
            '+++\n' + ''.join(f'{k} = {toml(v)}\n' for k, v in fm.items()) + '+++\n' + s['body'] + '\n',
            encoding='utf-8')
    return m


def brute_readiness(m, sid):
    """The definition, written out on its own: (the kinds of the blockers, the waiting dependencies noted, the gates
    listed) of a step. READY means no blocker kind.
    - Every dependency must be done. A dropped one counts as the step its replaced_by chain ends in, and blocks
      ('dep') when the chain ends nowhere (no replaced_by, a loop, an unknown id); an unknown or unfinished one
      blocks ('dep'); one that waits blocks ('waits') unless the step's kind proceeds past waits (then it is noted).
    - No decision it names may be open, and no decision name it uses (in its decisions or its text) may be ambiguous
      ('decision').
    - Needs and gates of the step and of its stage: an external in mode start (the default) that is not met blocks
      ('external'), and so does a need that names no external; an external in mode gate that is neither met nor
      dropped is listed as a gate, and so is a gate that names no external."""
    s = m['steps'][sid]
    kinds, notes, gates = set(), set(), set()

    def status(x):
        if x in m['steps']:
            return m['steps'][x]['status']
        if x in m['done']:
            return m['done'][x].get('status', 'done')
        return 'unknown'

    for d in s['depends_on']:
        chain = [d]
        while status(chain[-1]) == 'dropped':
            nxt = (m['steps'].get(chain[-1]) or m['done'][chain[-1]]).get('replaced_by')
            if nxt is None or nxt in chain or status(nxt) == 'unknown':
                break
            chain.append(nxt)
        st = status(chain[-1])
        if st == 'done':
            continue
        if st == 'waits':
            if s['kind'] in m['proceed']:
                notes.add(chain[-1])
            else:
                kinds.add('waits')
            continue
        kinds.add('dep')
    owners = {}
    for did, d in m['decisions'].items():
        for a in d['aliases']:
            owners.setdefault(a, set()).add(did)
    bad = {a for a, o in owners.items() if a in m['decisions'] or len(o) > 1}
    alias = {a: next(iter(o)) for a, o in owners.items() if a not in bad}
    for x in s['decisions']:
        did = alias.get(x, x)
        if x in bad or (did in m['decisions'] and m['decisions'][did]['status'] == 'open'):
            kinds.add('decision')
    if bad & set(re.findall(r'[\w-]+', s['body'])):
        kinds.add('decision')
    stage = m['stages'][s['stage']]
    needs, listed = s['needs'] + stage['needs'], s['gates'] + stage['gates']
    for x in needs + listed:
        ext = m['externals'].get(x)
        if ext is None:
            if x in needs:
                kinds.add('external')
        elif ext.get('mode', 'start') != 'gate':
            if ext['status'] != 'met':
                kinds.add('external')
    blocking = {x for x in needs if x not in m['externals']} | {
        x for x in needs + listed if x in m['externals'] and m['externals'][x].get('mode', 'start') != 'gate'
        and m['externals'][x]['status'] != 'met'}
    for x in needs + listed:
        ext = m['externals'].get(x)
        if x in blocking:
            continue
        if ext is None or (ext.get('mode') == 'gate' and ext['status'] not in ('met', 'dropped')):
            gates.add(x)
    return kinds, notes, gates


def shared(plan, *argv):
    """A read command on an already loaded plan, in this process: its stdout."""
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        PLAN.COMMANDS[argv[0]](plan, plan_args(*argv))
    return out.getvalue()


class BruteForce(PlanTestCase):
    """ready against its definition on 200 seeded random plans (PLAN.md PT-5). Each plan is loaded once; ready and
    ready --all run on that load (the read commands only read it), and the first plan also through the command
    line's main() for comparison."""
    PLANS = 200
    SEED = 20261218

    def test_ready_equals_the_brute_force_definition_on_random_plans(self):
        rng = random.Random(self.SEED)
        root = self.tempdir()
        seen = dict.fromkeys(('READY', 'blocked', 'dep', 'waits', 'decision', 'external', 'note', 'gate',
                              'READY with a note', 'READY with a gate'), 0)
        for n in range(self.PLANS):
            plan = root / f'p{n}'
            m = random_plan(rng, plan)
            loaded = load(plan)
            expected = []
            for sid in m['order']:
                if m['steps'].get(sid, {}).get('status') != 'open':
                    continue
                kinds, notes, gates = brute_readiness(m, sid)
                r = loaded.readiness(sid)
                with self.subTest(seed=self.SEED, plan=n, step=sid):
                    self.assertEqual(({b.kind for b in r.blockers}, {b.id for b in r.notes}, {b.id for b in r.gates}),
                                     (kinds, notes, gates))
                mark = 'blocked' if kinds else 'READY'
                expected.append((mark, sid))
                for key in [mark, *kinds] + ['note'] * bool(notes) + ['gate'] * bool(gates):
                    seen[key] += 1
                seen['READY with a note'] += not kinds and bool(notes)
                seen['READY with a gate'] += not kinds and bool(gates)
            with self.subTest(seed=self.SEED, plan=n):
                out = shared(loaded, 'ready', '--all')
                if n == 0:
                    self.assertEqual(call_plan(plan, 'ready', '--all'), (0, out, ''))
                got = [tuple(line.split()[:2]) for line in out.splitlines() if line.startswith(('READY ', 'blocked '))]
                self.assertEqual(got, expected, out)
                out = shared(loaded, 'ready')
                ready = [sid for mark, sid in expected if mark == 'READY']
                self.assertEqual([line.split()[1] for line in out.splitlines() if line.startswith('READY ')],
                                 ready, out)
                if not ready:
                    self.assertEqual(out, 'nothing ready\n')
        for key, count in seen.items():         # every path of the definition is taken, both answers often
            with self.subTest(seed=self.SEED, case=key):
                self.assertGreaterEqual(count, 60 if key in ('READY', 'blocked') else 10, seen)
