"""plan.toml (PT-3): the lookup order, defaults, unknown keys and bad values, the schema checker for step fields, the
display rules of project fields and sections, forbidden lines, and the finding record with its exit codes.

The plans here start from the two-step fixture (a two-line plan.toml) or rich-sample and change one thing."""
import contextlib
import io
import json
import os
import re
import shutil
from pathlib import Path
from unittest import mock

from plantest import FIXTURES, PLAN_PY, PlanTestCase, counts, findings, load_module, naming, plan_args

PLAN = load_module(PLAN_PY)
TWO_LINES = "[ids]\nstep = ['T-\\d+']\n"


def toml_value(v):
    if isinstance(v, bool):
        return 'true' if v else 'false'
    if isinstance(v, (int, float)):
        return repr(v)
    if isinstance(v, str):
        return json.dumps(v, ensure_ascii=False)
    if isinstance(v, list):
        return '[' + ', '.join(toml_value(x) for x in v) + ']'
    if isinstance(v, dict):
        return '{ ' + ', '.join(f'{k} = {toml_value(x)}' for k, x in v.items()) + ' }'
    raise TypeError(v)


def step_file(body='A plain step.', **fields):
    """A step file: two-step's T-2 front matter with fields changed (a value of None leaves the field out)."""
    fm = {'id': 'T-2', 'title': 'second', 'stage': 'S1', 'run': 2, 'kind': 'feature', 'status': 'open', 'commit': '',
          'hours': [1.0, 2.0], 'depends_on': ['T-1'], 'needs': [], 'decisions': ['Q1'], 'may_change': ['src/**'],
          'tests': [], 'stop_rules': []}
    fm.update(fields)
    lines = [f'{k} = {toml_value(v)}' for k, v in fm.items() if v is not None]
    return '+++\n' + '\n'.join(lines) + '\n+++\n' + body + '\n'


def check_findings(plan_dir, config=None):
    """The Finding records of `check` (codes included) and its exit code, computed in this process."""
    cfg = PLAN.load_config(str(config or Path(plan_dir) / 'plan.toml'), str(plan_dir))
    plan = PLAN.Plan(str(plan_dir), cfg)
    with contextlib.redirect_stdout(io.StringIO()):
        code = PLAN.cmd_check(plan, plan_args('check'))
    return cfg.findings + plan.findings, code


class ConfigCase(PlanTestCase):
    def two_step(self, toml=TWO_LINES, files=None):
        """A copy of two-step with its plan.toml replaced and files written (relative path: text)."""
        plan = self.fixture('two-step')
        (plan / 'plan.toml').write_text(toml, encoding='utf-8')
        for rel, text in (files or {}).items():
            (plan / rel).parent.mkdir(parents=True, exist_ok=True)
            (plan / rel).write_text(text, encoding='utf-8')
        return plan

    def codes(self, plan_dir, config=None):
        found, _ = check_findings(plan_dir, config)
        return [f.code for f in found]


class Defaults(ConfigCase):
    def test_the_minimal_config_is_two_lines(self):
        plan = self.fixture('two-step')
        self.assertEqual((plan / 'plan.toml').read_text(encoding='utf-8'), TWO_LINES)
        res = self.plan(plan, 'check')
        self.assertEqual((res.code, counts(res.out)), (0, (0, 0)), res.text)

    def test_any_kind_without_a_kinds_list_and_a_kind_list_when_configured(self):
        self.assertEqual(self.codes(self.two_step()), [])
        plan = self.two_step(TWO_LINES + '[steps]\nkinds = ["build", "docs"]\n')
        self.assertEqual(self.codes(plan), ['E-KIND'])

    def test_no_scanned_files_by_default_and_a_missing_named_file_warns(self):
        plan = self.two_step(TWO_LINES + '[files]\nscan = ["rules.md", "notes/*.md"]\n')
        res = self.plan(plan, 'check')
        errors, warnings = findings(res.out)
        self.assertEqual(warnings, ['rules.md: missing (named in [files] scan)'], res.text)
        (plan / 'rules.md').write_text('# Rules\n', encoding='utf-8')
        self.assertEqual(self.codes(plan), [])

    def test_step_mentions_follow_the_configured_patterns(self):
        """T-2 mentions C-5: no step id under T-<n> ids, a missing one once C-<n> ids are configured too."""
        self.assertEqual(self.codes(self.two_step()), [])
        plan = self.two_step("[ids]\nstep = ['T-\\d+', 'C-\\d+']\n")
        res = self.plan(plan, 'check')
        self.assertTrue(naming(findings(res.out)[1], 'C-5'), res.text)


class BadConfig(ConfigCase):
    """Wrong types, missing required keys and bad patterns exit 2 with one message on stderr; unknown keys warn."""
    CASES = {
        "[ids]\nstep = 'T-\\d+'\n": '[ids] step must be a list of strings',
        TWO_LINES + '[decisions]\nletters = 5\n': '[decisions] letters must be a string',
        TWO_LINES + '[decisions]\nletters = "a1"\n': '[decisions] letters must be answer letters',
        'ids = 3\n': '[ids] must be a table',
        '[project]\nname = "x"\n': '[ids] step is required',
        '[ids]\nstep = []\n': 'at least one pattern',
        "[ids]\nstep = ['T-(']\n": 'not a valid regular expression',
        TWO_LINES + '[fields]\nshade = "str"\n': '[fields] shade must be a table',
        TWO_LINES + '[fields]\nshade = { type = "colour" }\n': "type 'colour' is not one of",
        TWO_LINES + '[fields]\nshade = { required = true }\n': '[fields] shade: type is required',
        TWO_LINES + '[fields]\nshade = { type = "str", required = "yes" }\n': 'required must be true or false',
        TWO_LINES + '[fields]\nstatus = { type = "str" }\n': 'status is a core field',
        TWO_LINES + '[fields]\nparts = { type = "list[int]", ref = "part" }\n': "ref 'part' is neither",
        TWO_LINES + '[steps]\nkinds = ["build"]\nproceed_past_waits = ["review"]\n': "the kind 'review'",
        TWO_LINES + '[decisions]\nstatus = { binding = "maybe" }\n': 'the meaning must be one of',
        TWO_LINES + '[history]\nvcs = "tape"\n': '[history] vcs must be one of',
        TWO_LINES + '[[forbid]]\npattern = "("\nmessage = "m"\n': 'not a valid regular expression',
        TWO_LINES + '[[forbid]]\npattern = "x"\n': 'message is required',
        TWO_LINES + '[[sections]]\nid = "part"\nfile = "parts.md"\n': 'heading is required',
        TWO_LINES + '[[sections]]\nid = "part"\nfile = "parts.md"\nheading = "^## P-"\n': 'need a group',
        "[ids]\nstep = ['(?i)T-\\d+', 'U-(?i)x']\n": 'not a valid regular expression',
        TWO_LINES + '[[sections]]\nid = "part"\nfile = "p.md"\nheading = "x(.)"\n[[sections]]\nid = "part"\n'
                    'file = "q.md"\nheading = "y(.)"\n': "id 'part' is used twice",
        "[ids]\nstep = ['(?i)T-\\d+', 'U-\\d+']\n": 'not a valid regular expression',
        'forbid = "x"\n' + TWO_LINES: '[[forbid]] must be an array of tables',
        TWO_LINES + '[decisions]\nseparators = ["=", ""]\n': '[decisions] separators must be non-empty strings',
        TWO_LINES + "[decisions]\nsub_answers = 'Q?'\n": 'sub_answers must not match an empty text',
        TWO_LINES + "[decisions]\nsub_answers = 'Q('\n": 'not a valid regular expression',
        TWO_LINES + "[decisions]\nsub_answers = '(?P<label>Q)\\d'\n": 'gives no valid mention pattern',
        TWO_LINES + '[decisions]\ndeciders = []\n': '[decisions] deciders must be non-empty strings',
        TWO_LINES + '[decisions]\ndecided_by = { orchestrator = "orchestrator" }\n': "the status 'orchestrator'",
        TWO_LINES + '[decisions]\ndecided_by = { binding = "boss" }\n': 'not one of [decisions] deciders',
    }

    def test_each_bad_value_exits_2_with_its_message(self):
        for toml, message in self.CASES.items():
            with self.subTest(toml=toml):
                res = self.plan(self.two_step(toml), 'check')
                self.assertNoTraceback(res)
                self.assertEqual(res.code, 2, res.text)
                self.assertEqual(res.out, '', res.text)
                self.assertIn(message, res.err)
                self.assertTrue(res.err.startswith('plan.py: plan.toml: '), res.err)
                self.assertEqual(len(res.err.splitlines()), 1, res.err)

    def test_malformed_toml_names_line_and_column(self):
        """PT-7: a malformed file gives one line '<file>:<line>:<col>: <message>' (it was 'plan.py: plan.toml: not
        valid TOML: ... (at line 3, column 8)' before), exit 2, nothing on stdout."""
        for toml, place in ((TWO_LINES + 'name = = "x"\n', '3:8'), ('[ids\nstep = 1\n', '1:5')):
            with self.subTest(toml=toml):
                res = self.plan(self.two_step(toml), 'check')
                self.assertNoTraceback(res)
                self.assertEqual((res.code, res.out), (2, ''), res.text)
                self.assertRegex(res.err, r'\Aplan\.toml:%s: not valid TOML: \S[^\n]*\n\Z' % place)

    def test_every_command_stops_on_a_bad_config(self):
        plan = self.two_step('[ids]\nstep = 1\n')
        for args in (('ready',), ('brief', 'T-2'), ('run', '1'), ('who', 'src/a'), ('graph', '--out', 'x')):
            with self.subTest(args=args):
                res = self.plan(plan, *args)
                self.assertEqual((res.code, res.out), (2, ''), res.text)

    def test_unknown_keys_warn(self):
        toml = (TWO_LINES + 'colour = "red"\n[steps]\nkindz = []\n[fields]\nshade = { type = "str", hue = 1 }\n'
                '[[forbid]]\npattern = "x"\nmessage = "m"\nlevel = 2\n[gadgets]\nx = 1\n'
                '[brief]\nempty = { notes = "-" }\n')
        plan = self.two_step(toml)
        res = self.plan(plan, 'check')
        errors, warnings = findings(res.out)
        self.assertEqual(res.code, 0, res.text)
        self.assertEqual(errors, [], res.text)
        self.assertEqual(sorted(warnings), sorted([
            'plan.toml: unknown key [ids] colour', 'plan.toml: unknown key [steps] kindz',
            'plan.toml: unknown key [fields] shade: hue', 'plan.toml: unknown key [[forbid]] 1: level',
            'plan.toml: unknown key [gadgets]', 'plan.toml: unknown key [brief] empty notes']), res.text)
        self.assertEqual(set(self.codes(plan)), {'W-CONFIG-KEY'})

    def test_other_commands_print_config_warnings_on_stderr(self):
        plan = self.two_step(TWO_LINES + '[gadgets]\nx = 1\n')
        res = self.plan(plan, 'ready')
        self.assertEqual(res.code, 0, res.text)
        self.assertEqual(res.err, 'warning: plan.toml: unknown key [gadgets]\n')
        self.assertIn('T-2', res.out)

    def test_a_plan_folder_without_plan_toml_exits_2(self):
        plan = self.fixture('two-step')
        (plan / 'plan.toml').unlink()
        res = self.plan(plan, 'check')
        self.assertEqual((res.code, res.out), (2, ''), res.text)
        self.assertIn('no plan.toml', res.err)

    def test_a_plan_folder_that_does_not_exist_exits_2_and_says_so(self):
        """Not 'no plan.toml', which sends one looking for a file in a folder that is not there."""
        missing = self.tempdir() / 'nowhere'
        res = self.plan(missing, 'check')
        self.assertEqual((res.code, res.out, res.err), (2, '', f'plan.py: --plan {missing}: no such folder\n'))
        res = self.plan(None, 'check', cwd=self.tempdir(), env={'PLAN_DIR': str(missing)})
        self.assertEqual((res.code, res.out, res.err), (2, '', f'plan.py: PLAN_DIR {missing}: no such folder\n'))


class Lookup(ConfigCase):
    """The plan folder: --plan, else PLAN_DIR, else the nearest folder upwards with a plan.toml, else ../plan next to
    plan.py. The configuration: --config, else PLAN_CONFIG, else <plan folder>/plan.toml."""

    def summary(self, res):
        self.assertEqual(res.code, 0, res.text)
        return res.out.splitlines()[-1].split(';')[0]

    def setUp(self):
        self.root = self.tempdir()
        self.a = self.fixture('two-step', parent=self.root, dest_name='a')            # 1 step file
        self.b = self.fixture('rich-sample', parent=self.root, dest_name='b')         # 5 step files
        self.c = self.fixture('minor-ids', parent=self.root, dest_name='c')           # 2 step files
        self.outside = self.tempdir()

    def test_plan_flag_over_environment_over_working_folder(self):
        run = self.plan
        self.assertIn('1 step files', self.summary(run(self.a, 'check', cwd=self.c / 'steps',
                                                       env={'PLAN_DIR': str(self.b)})))
        self.assertIn('5 step files', self.summary(run(None, 'check', cwd=self.c / 'steps',
                                                       env={'PLAN_DIR': str(self.b)})))
        self.assertIn('2 step files', self.summary(run(None, 'check', cwd=self.c / 'steps')))
        self.assertIn('2 step files', self.summary(run(None, 'check', cwd=self.c)))

    def test_default_is_plan_next_to_the_tools_folder(self):
        project = self.tempdir()
        (project / 'tools').mkdir()
        shutil.copy(PLAN_PY, project / 'tools' / 'plan.py')
        res = self.plan(None, 'check', tool=project / 'tools' / 'plan.py', cwd=self.outside)
        self.assertEqual(res.code, 2, res.text)
        self.assertIn('no plan folder found', res.err)
        self.fixture('rich-sample', parent=project, dest_name='plan')
        res = self.plan(None, 'check', tool=project / 'tools' / 'plan.py', cwd=self.outside)
        self.assertIn('5 step files', self.summary(res))

    def test_config_flag_over_environment_over_the_plan_folder(self):
        strict = self.root / 'strict.toml'          # its id pattern rejects T-2
        strict.write_text("[ids]\nstep = ['Z-\\d+']\n", encoding='utf-8')
        loose = self.root / 'loose.toml'
        loose.write_text(TWO_LINES, encoding='utf-8')
        clean = self.plan(self.a, 'check')
        self.assertEqual(counts(clean.out), (0, 0), clean.text)
        by_env = self.plan(self.a, 'check', env={'PLAN_CONFIG': str(strict)})
        self.assertTrue(naming(findings(by_env.out)[0], 'T-2'), by_env.text)
        by_flag = self.plan(self.a, '--config', loose, 'check', env={'PLAN_CONFIG': str(strict)})
        self.assertEqual(counts(by_flag.out), (0, 0), by_flag.text)
        by_flag = self.plan(self.a, '--config', strict, 'check')
        self.assertEqual(by_flag.code, 1, by_flag.text)

    def test_the_test_runs_own_environment_does_not_reach_a_call(self):
        """An in-process call gets the clean environment a separate process gets (no PLAN_* or GIT_* variables of the
        test run), and the test run's environment is back afterwards."""
        strict = self.root / 'strict.toml'
        strict.write_text("[ids]\nstep = ['Z-\\d+']\n", encoding='utf-8')
        leak = {'PLAN_CONFIG': str(strict), 'PLAN_DIR': str(self.b), 'GIT_DIR': str(self.outside)}
        with mock.patch.dict(os.environ, leak):
            res = self.plan(self.a, 'check')
            self.assertEqual((res.code, counts(res.out)), (0, (0, 0)), res.text)
            self.assertIn('1 step files', self.summary(res))
            self.assertEqual({k: os.environ.get(k) for k in leak}, leak)

    def test_a_missing_config_file_exits_2(self):
        res = self.plan(self.a, '--config', self.root / 'nowhere.toml', 'check')
        self.assertEqual((res.code, res.out), (2, ''), res.text)
        self.assertIn('nowhere.toml', res.err)


class Schema(ConfigCase):
    """Core and project fields: type, required, enum, reference; unknown fields; per-kind rules; id patterns."""
    FIELDS = ('[fields]\ncolour = { type = "str", required = true, enum = ["red", "blue"] }\n'
              'count = { type = "int" }\nparts = { type = "list[int]", ref = "part" }\n'
              'twin = { type = "str", ref = "step" }\nrule = { type = "list[str]", ref = "decision" }\n'
              '[[sections]]\nid = "part"\nfile = "parts.md"\nheading = \'^## P-(\\d+)\'\nprefix = "P-"\n'
              'mention = \'\\bpart (\\d+)\'\n')
    PARTS = '# Parts\n\n## P-1 Lid\nThe lid.\n\n## P-2 Base\nThe base.\n'

    def plan_with(self, toml_extra='', **fields):
        return self.two_step(TWO_LINES + toml_extra, {'steps/T-2.md': step_file(**fields), 'parts.md': self.PARTS})

    def test_valid_project_fields_check_clean(self):
        plan = self.plan_with(self.FIELDS, colour='red', count=3, parts=[1, 2], twin='T-1', rule=['Q1'],
                              body='Uses part 2 and Q1 a.')
        self.assertEqual(self.codes(plan), [])

    def test_each_wrong_value_gives_its_code(self):
        cases = {
            'E-FIELD-MISSING': dict(colour=None),
            'E-FIELD-ENUM': dict(colour='green'),
            'E-FIELD-TYPE': dict(colour='red', count='3'),
            'E-FIELD-REF': dict(colour='red', parts=[1, 9]),
            'E-DECISION-UNKNOWN': dict(colour='red', rule=['Q9']),
            'E-SECTION-MENTION': dict(colour='red', body='Uses part 7.'),
            'W-FIELD-UNKNOWN': dict(colour='red', shade='dark'),
        }
        for code, fields in cases.items():
            with self.subTest(code=code):
                self.assertEqual(self.codes(self.plan_with(self.FIELDS, **fields)), [code])
        self.assertEqual(self.codes(self.plan_with(self.FIELDS, colour='red', twin='T-9')), ['E-FIELD-REF'])

    def test_core_fields_are_checked(self):
        cases = {
            'E-FIELD-MISSING': dict(title=None),
            'E-FIELD-TYPE': dict(run='2'),
            'E-STATUS': dict(status='paused'),
            'E-HOURS': dict(hours=[3.0, 1.0]),
            'E-DEP-UNKNOWN': dict(depends_on=['T-1', 'T-8']),
            'E-DONE-NO-COMMIT': dict(status='done'),
        }
        for code, fields in cases.items():
            with self.subTest(code=code):
                self.assertIn(code, self.codes(self.plan_with(**fields)))
        bad_hours = self.codes(self.plan_with(hours=['one', 'two']))
        self.assertEqual(bad_hours, ['E-FIELD-TYPE'])

    def test_hours_that_times_reads_as_no_estimate_are_e_hours(self):
        """The run 2 review's NUM-6: every pair that times and status take as no estimate is check's error."""
        for hours in ([0.0, 0.0], [-1.0, 1.0], [1.0, float('nan')], [1.0, float('inf')], [float('-inf'), 1.0]):
            with self.subTest(hours=hours):
                self.assertEqual(self.codes(self.plan_with(hours=hours)), ['E-HOURS'])
        for hours in ([0.0, 0.5], [2.0, 2.0]):
            with self.subTest(hours=hours):
                self.assertEqual(self.codes(self.plan_with(hours=hours)), [])

    def test_every_fixed_step_status_and_the_optional_core_fields_are_known(self):
        """(PT-5 on: a gate names an external, so the plan gets an externals.toml entry for g4.)"""
        for status in ('open', 'in_progress', 'waits', 'dropped'):
            with self.subTest(status=status):
                self.assertEqual(self.codes(self.plan_with(status=status)), [])
        plan = self.plan_with(gates=['g4'], replaced_by='T-1', wait={'on': 'Q1', 'note': 'until the answer'})
        (plan / 'externals.toml').write_text('[[external]]\nid = "g4"\ntitle = "An approval"\nkind = "approval"\n'
                                             'status = "open"\nmode = "gate"\n', encoding='utf-8')
        self.assertEqual(self.codes(plan), [])
        self.assertEqual(self.codes(self.plan_with(replaced_by='T-9')), ['E-FIELD-REF'])

    def test_per_kind_rule_needs_may_change(self):
        rule = '[steps]\nneed_may_change = ["feature"]\n'
        self.assertEqual(self.codes(self.plan_with(rule, may_change=[])), ['W-SCOPE-MISSING'])
        self.assertEqual(self.codes(self.plan_with(rule)), [])
        self.assertEqual(self.codes(self.plan_with(rule, may_change=[], status='done', commit='abc1234')), [])
        self.assertEqual(self.codes(self.plan_with(may_change=[])), [])

    def test_ids_must_match_a_pattern(self):
        plan = self.two_step("[ids]\nstep = ['T-1']\n")
        found, code = check_findings(plan)
        self.assertEqual([(f.code, f.step) for f in found], [('E-STEP-ID-PATTERN', 'T-2')])
        self.assertEqual(code, 1)
        plan = self.two_step("[ids]\nstep = ['T-2']\n")
        self.assertEqual([(f.code, f.step) for f in check_findings(plan)[0]], [('E-STEP-ID-PATTERN', 'T-1')])


class Decisions(ConfigCase):
    """Answer letters, connector words, status names and the ignore marker come from [decisions]."""

    def plan_with(self, toml_extra, body):
        decisions = ('[[decision]]\nid = "Q1"\nvalue = "x+y"\nstatus = "agreed"\nmeaning = "m"\ndate = "2026-01-05"\n'
                     '\n[[decision]]\nid = "Q2"\nvalue = "x"\nstatus = "gone"\nmeaning = "m"\ndate = "2026-01-05"\n'
                     'superseded_by = "Q1"\n')
        return self.two_step(TWO_LINES + toml_extra, {'decisions.toml': decisions,
                                                      'steps/T-2.md': step_file(body=body, decisions=['Q1'])})

    CONFIG = ('[decisions]\nletters = "xyz"\nconnectors = ["&", "plus"]\nignore = "check: skip"\n'
              'status = { agreed = "in_force", gone = "replaced" }\n')

    def test_letters_connectors_and_status_names(self):
        self.assertEqual(self.codes(self.plan_with(self.CONFIG, 'Q1 x & y and Q1 y plus x.')), [])
        self.assertEqual(self.codes(self.plan_with(self.CONFIG, 'Q1 z.')), ['E-MENTION-VALUE'])
        self.assertEqual(self.codes(self.plan_with(self.CONFIG, 'Q2 x.')), ['E-MENTION-REPLACED'])
        self.assertEqual(self.codes(self.plan_with(self.CONFIG, 'Q1 z. check: skip Q1: an old quote')), [])

    def test_unknown_status_names_are_errors(self):
        codes = self.codes(self.plan_with('', 'Q1 x.'))
        self.assertEqual(codes, ['E-DECISION-STATUS', 'E-DECISION-STATUS'])


class Display(ConfigCase):
    """brief and run show project fields as plan.toml says (brief, brief_section, run, [brief]); sections."""

    def test_rich_sample_brief_and_run_are_pinned(self):
        plan = self.fixture('rich-sample')
        for args, golden in ((('brief', 'T-3'), 'brief-T-3.txt'), (('brief', 'T-4'), 'brief-T-4.txt'),
                             (('run', '1'), 'run-1.txt'), (('affects', 'OC-1'), 'affects-OC-1.txt')):
            with self.subTest(args=args):
                res = self.plan(plan, *args)
                self.assertEqual((res.code, res.err), (0, ''), res.text)
                self.assertGolden(f'rich-sample/{golden}', res.out)

    def test_a_plan_without_project_fields_shows_only_core_lines(self):
        res = self.plan(self.fixture('two-step'), 'brief', 'T-2')
        self.assertEqual(res.code, 0, res.text)
        lines = res.out.splitlines()
        self.assertEqual(lines[1:3], ['', 'Hours: [1.0, 2.0]'])
        self.assertIn('## Stop rules\n- none\n', res.out)
        self.assertNotIn('Scenes', res.out)

    def test_sections_are_counted_and_checked(self):
        plan = self.fixture('rich-sample')
        res = self.plan(plan, 'check')
        self.assertIn('5 step files, 0 done entries, 8 decisions, 2 runs, 3 own calls; 0 errors, 0 warnings', res.out)
        text = (plan / 'own-calls.md').read_text(encoding='utf-8')
        (plan / 'own-calls.md').write_text(text + '\n## OC-2 Fog again\nTwice.\n', encoding='utf-8')
        found, _ = check_findings(plan)
        self.assertEqual([(f.code, f.where) for f in found], [('E-SECTION-DUP', 'own-calls.md')])
        step = plan / 'steps' / 'T-4.md'
        step.write_text(step.read_text(encoding='utf-8') + '\nSee own call 7.\n', encoding='utf-8')
        self.assertIn('E-SECTION-MENTION', [f.code for f in check_findings(plan)[0]])

    def test_affects_names_the_section_kinds_for_an_unknown_id(self):
        """PT-8 adapted this test to the output contract: an unknown id is a diagnostic, so its line goes to stderr
        as an error line (E-ID-UNKNOWN), and the message names externals too, which affects reads from PT-8 on."""
        res = self.plan(self.fixture('rich-sample'), 'affects', 'Z9')
        self.assertEqual((res.code, res.out), (1, ''), res.text)
        self.assertEqual(res.err, 'ERROR: Z9: not a decision, external, own call (OC-<n>) or step\n')

    def test_forbidden_lines_and_the_ignore_marker(self):
        """v0's form of the ignore marker skips the whole line, forbidden lines included. (PT-4: a directive that
        names an id, "plan-check: ignore Q1: <reason>", skips only that id's mentions: line 4 stays an error.)"""
        toml = TWO_LINES + '[[forbid]]\npattern = \'^TODO\\b\'\nmessage = "an open TODO: finish the text"\n'
        plan = self.two_step(toml, {'steps/T-2.md': step_file(body='Uses Q1 a.\nTODO later\nTODO now plan-check: '
                                                                   'ignore: a quote\nTODO again plan-check: ignore '
                                                                   'Q1: a quote')})
        found, code = check_findings(plan)
        self.assertEqual([(f.code, f.where, f.msg) for f in found],
                         [('E-FORBID', 'steps/T-2.md:2', 'an open TODO: finish the text'),
                          ('E-FORBID', 'steps/T-2.md:4', 'an open TODO: finish the text')])
        self.assertEqual(code, 1)

    def test_who_strips_the_configured_repository_folder(self):
        repo = self.tempdir()
        plan = self.fixture('two-step', parent=repo, dest_name='plan')
        (plan / 'plan.toml').write_text(TWO_LINES + '[project]\nrepo = ".."\n', encoding='utf-8')
        res = self.plan(plan, 'who', str(repo / 'src' / 'lamp.txt'))
        self.assertEqual(res.code, 0, res.text)
        self.assertTrue(res.out.startswith('T-2 '), res.text)


class FindingRecord(PlanTestCase):
    """The record every check uses: code, severity, where, step, msg; the exit-code helper."""

    def test_the_record_and_its_text(self):
        f = PLAN.error('E-DEP-UNKNOWN', 'steps/T-2.md', 'depends_on T-9 is unknown', 'T-2')
        self.assertEqual(f._fields, ('code', 'severity', 'where', 'step', 'msg'))
        self.assertEqual(f.line(), 'ERROR: steps/T-2.md: depends_on T-9 is unknown')
        self.assertEqual(list(f.as_dict()), ['code', 'where', 'step', 'msg'])
        w = PLAN.warning('W-ORDER-MISSING', '', 'no order list')
        self.assertEqual(w.line(), 'warning: no order list')

    def test_exit_codes(self):
        e = PLAN.error('E-X', 'a', 'm')
        w = PLAN.warning('W-X', 'a', 'm')
        self.assertEqual((PLAN.EXIT_OK, PLAN.EXIT_FINDINGS, PLAN.EXIT_USAGE, PLAN.EXIT_REFUSED, PLAN.EXIT_ENV),
                         (0, 1, 2, 3, 4))
        self.assertEqual([PLAN.exit_code(x) for x in ([], [w], [w, e])], [0, 0, 1])
        self.assertEqual([PLAN.exit_code(x, strict=True) for x in ([], [w])], [0, 1])

    def test_codes_follow_the_naming_on_every_fixture(self):
        """E-... codes are errors, W-... codes warnings; AREA-WHAT in capitals. (On copies of the fixtures.)"""
        seen = set()
        for fixture in sorted(p.name for p in FIXTURES.iterdir() if p.is_dir()):
            for f in check_findings(self.fixture(fixture))[0]:
                seen.add(f.code)
                self.assertRegex(f.code, r'^[EW]-[A-Z0-9]+(?:-[A-Z0-9]+)*$')
                self.assertEqual(f.severity, {'E': 'error', 'W': 'warning'}[f.code[0]], f)
        self.assertTrue(seen, 'no fixture gives a finding')

    def test_plan_py_defines_codes_only_in_the_naming(self):
        src = PLAN_PY.read_text(encoding='utf-8')
        codes = set(re.findall(r"'([EWV]-[A-Z0-9-]+)'", src))
        self.assertTrue(codes)
        for code in codes:
            self.assertRegex(code, r'^[EWV]-[A-Z0-9]+(?:-[A-Z0-9]+)*$')
