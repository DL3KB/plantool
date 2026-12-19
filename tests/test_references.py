"""Decision references (PT-17): "{D8}" in a step's texts, a scanned file or a --scan file. check validates the name
(an unknown name, an ambiguous alias and a replaced decision are errors, an open decision a warning; an ignore
directive skips references as it skips mentions), and a reference is no mention: one line never gets both. brief
shows "D8 = b+c (binding, 2026-12-10)" in its place, --raw the text as written; affects and the front-matter check
(W-DECISION-UNNAMED) count a reference as naming its decision. Braces that are no reference stay as they are:
template literals ("${D8}", "${name}"), placeholders ("{path}"), TOML inline tables and JSON, doubled braces
("{{D8}}") and the escape "\\{D8}". Fixture: refs (the goldens of brief are in test_output's GOLDENS)."""
import json
import shutil
import tempfile
from pathlib import Path

from plantest import FIXTURES, PLAN_PY, PlanTestCase, call_plan, load_module, tree_bytes

PLAN = load_module(PLAN_PY)
D8 = 'D8 = b+c (binding, 2026-12-10)'


class References(PlanTestCase):
    """One copy of the refs fixture for the class; the read commands leave it byte-identical."""

    @classmethod
    def setUpClass(cls):
        cls.root = Path(tempfile.mkdtemp(prefix='plantest-'))
        cls.plan_dir = cls.root / 'refs'
        shutil.copytree(FIXTURES / 'refs', cls.plan_dir)
        cls.before = tree_bytes(cls.root)
        cls.check = call_plan(cls.plan_dir, 'check', '--json')
        cfg = PLAN.load_config(None, str(cls.plan_dir))
        cls.loaded = PLAN.Plan(str(cls.plan_dir), cfg)

    @classmethod
    def tearDownClass(cls):
        try:
            if tree_bytes(cls.root) != cls.before:
                raise AssertionError('a read command changed the fixture copy')
        finally:
            shutil.rmtree(cls.root, ignore_errors=True)

    def findings(self, res):
        doc = json.loads(res.out)
        return sorted((f['code'], f['where'], f['msg']) for f in doc['errors'] + doc['warnings'])

    def test_check_reports_each_reference_once(self):
        """T-1: {D4} is replaced (an error naming D8), {D7} open (a warning), {D9} unknown (an error), and rules.md's
        {D9} too; T-2 names X3 only by a reference (W-DECISION-UNNAMED). Nothing else: "{D8} a short blink" is no
        mention mismatch, the braces that are no reference give nothing, and T-2's two ignore directives (the
        targeted one for D4, v0's line-wide one for {D9}) skip their references."""
        self.assertEqual(self.check.code, 1, self.check.text)
        got = self.findings(self.check)
        self.assertEqual([(code, where) for code, where, _ in got], [
            ('E-REF-REPLACED', 'steps/T-1.md:5'), ('E-REF-UNKNOWN', 'rules.md:4'),
            ('E-REF-UNKNOWN', 'steps/T-1.md:8'), ('W-DECISION-UNNAMED', 'steps/T-2.md'),
            ('W-REF-OPEN', 'steps/T-1.md:6')])
        msgs = {where: msg for _, where, msg in got}
        self.assertEqual(msgs['steps/T-1.md:5'], 'refers to {D4} but D4 is superseded (by D8): refer to {D8} '
                                                 'instead')
        self.assertEqual(msgs['steps/T-1.md:8'], 'refers to {D9}, but D9 is no decision id or alias in '
                                                 'decisions.toml (write \\{D9} for a literal {D9})')
        self.assertEqual(msgs['steps/T-1.md:6'], 'refers to {D7} but D7 is open, not decided yet: brief shows the '
                                                 'value it holds now (a, b or c)')
        self.assertEqual(msgs['steps/T-2.md'], 'the text names X3; add to front matter decisions')
        data = json.loads(self.check.out)['data']
        self.assertEqual((data['mentions'], data['suppressions']), (0, 2))

    def test_check_text_and_json_are_pinned(self):
        self.assertGolden('refs/check.json', self.check.out)
        self.assertGolden('refs/check.txt', call_plan(self.plan_dir, 'check').out)

    def test_the_grammar_reads_only_decision_names_in_single_braces(self):
        """A name of the register's shape (D and digits, W and digits: D9, W12) is a reference even when it names
        no decision; any other name in braces is none, and so are braces after "$" or "\\" and doubled ones."""
        refs = self.loaded.references_in
        self.assertEqual(refs('a {D8} b'), [PLAN.Ref(2, 6, 'D8', 'D8')])
        self.assertEqual(refs('{W8}.'), [PLAN.Ref(0, 4, 'W8', 'D8')])
        self.assertEqual(refs('x{D9}y {W12}'), [PLAN.Ref(1, 5, 'D9', None), PLAN.Ref(7, 12, 'W12', None)])
        self.assertEqual(refs('{X3}{D7}'), [PLAN.Ref(0, 4, 'X3', 'X3'), PLAN.Ref(4, 8, 'D7', 'D7')])
        for text in ('${D8}', '`${name}`', '{path}', '{dir}.meta', '{ on = "D8" }', '{"D8": 1}', '{{D8}}',
                     '\\{D8}', '{D8}}', '{{D8}', '{d8}', '{Q1}', '{D 8}', '{}', 'D8', 'function f() { return D8; }'):
            with self.subTest(text=text):
                self.assertEqual(refs(text), [])

    def test_brief_shows_each_reference_with_its_value(self):
        res = call_plan(self.plan_dir, 'brief', 'T-1')
        self.assertEqual((res.code, res.err), (0, ''), res.text)
        self.assertIn(f'The lamp follows {D8}, and the alias reads the same: {D8}.\n', res.out)
        self.assertIn(f'The colours are {D8} a short blink each, not a mention.\n', res.out)
        self.assertIn('An old answer: D4 = a (superseded, 2026-11-02).\n', res.out)
        self.assertIn('Still open: D7 = a, b or c (open, 2026-12-12).\n', res.out)
        self.assertIn('Not ours: X3 = one table for the tides (info, 2026-12-01).\n', res.out)
        self.assertIn(f'- the lamp no longer follows {D8}: stop and report\n', res.out)
        for kept in ('No such decision: {D9}.', 'Template literals stay: ${D8} and ${name}.',
                     'Placeholders stay: {path}, {dir}.md, { on = "D8" } and {"D8": 1}.',
                     'Doubled braces stay: {{D8}}; so does the escape \\{D8}.'):
            self.assertIn(kept + '\n', res.out)

    def test_brief_raw_shows_the_texts_as_written(self):
        """--raw: the step's text exactly as the file holds it, and the stop rules as written; everything else as
        without --raw. In JSON, text and stop_rules follow the text output."""
        raw = call_plan(self.plan_dir, 'brief', 'T-1', '--raw')
        shown = call_plan(self.plan_dir, 'brief', 'T-1')
        body = (self.plan_dir / 'steps' / 'T-1.md').read_text(encoding='utf-8').split('+++\n', 2)[2].strip()
        self.assertIn('\n## The step\n' + body + '\n', raw.out)
        self.assertIn('- the lamp no longer follows {D8}: stop and report\n', raw.out)
        self.assertEqual(raw.out.split('## Stop rules')[0], shown.out.split('## Stop rules')[0])
        data = json.loads(call_plan(self.plan_dir, 'brief', 'T-1', '--raw', '--json').out)['data']
        self.assertEqual((data['text'], data['stop_rules']), (body, ['the lamp no longer follows {D8}: stop and report']))
        data = json.loads(call_plan(self.plan_dir, 'brief', 'T-1', '--json').out)['data']
        self.assertEqual(data['stop_rules'], [f'the lamp no longer follows {D8}: stop and report'])
        self.assertIn(f'The lamp follows {D8}, and the alias reads the same: {D8}.\n', data['text'])

    def test_affects_counts_a_reference(self):
        """X3 is in T-1's front matter and only in a reference of T-2's text: affects names both."""
        res = call_plan(self.plan_dir, 'affects', 'X3', '--json')
        self.assertEqual([s['id'] for s in json.loads(res.out)['data']['steps']], ['T-1', 'T-2'])

    def test_a_scanned_script_keeps_its_template_literals(self):
        """check --scan: in a script only the reference to a replaced decision is a finding; "${D8}", "${name}",
        "{path}" and "{{D8}}" are not."""
        script = self.tempdir() / 'run.js'
        script.write_text('const a = `${D8} and ${name}`;\nconst b = "{path}/{{D8}}";\nconst c = "{D4}";\n',
                          encoding='utf-8')
        res = call_plan(self.plan_dir, 'check', '--json', '--scan', str(script))
        added = sorted(set(self.findings(res)) - set(self.findings(self.check)))
        self.assertEqual([(code, where) for code, where, _ in added], [('E-REF-REPLACED', f'{script}:3')])


class NoDate(PlanTestCase):
    def test_a_decision_without_a_date_shows_its_status_alone(self):
        """The run 3 review's NUM-3: a decision without a date (check: missing date) showed as "(binding, None)"."""
        plan = self.fixture('refs')
        with open(plan / 'decisions.toml', 'a', encoding='utf-8') as f:
            f.write('\n[[decision]]\nid = "D5"\nvalue = "a"\nstatus = "binding"\nmeaning = "Without a date."\n')
        step = plan / 'steps' / 'T-1.md'
        text = step.read_text(encoding='utf-8')
        step.write_text(text.replace('decisions = [', 'decisions = ["D5", ', 1) + 'No date: {D5}.\n', encoding='utf-8')
        res = self.plan(plan, 'brief', 'T-1')
        self.assertEqual(res.code, 0, res.text)
        self.assertIn('No date: D5 = a (binding).\n', res.out)
        self.assertIn('- D5 = a (binding): Without a date.\n', res.out)
        self.assertNotIn('None', res.out)


class Ambiguous(PlanTestCase):
    def test_a_reference_to_an_ambiguous_alias(self):
        """W8 also named by D4: check reports the reference's line (E-DECISION-ALIAS) and brief stops (exit 1)."""
        plan = self.fixture('refs')
        dec = plan / 'decisions.toml'
        dec.write_text(dec.read_text(encoding='utf-8').replace('superseded_by = "D8"\n',
                                                               'superseded_by = "D8"\naliases = ["W8"]\n'),
                       encoding='utf-8')
        res = call_plan(plan, 'check', '--json')
        doc = json.loads(res.out)
        self.assertIn({'code': 'E-DECISION-ALIAS', 'where': 'steps/T-1.md:3', 'step': 'T-1',
                       'msg': 'refers to {W8}, which is ambiguous (alias W8 is used by D4 and D8)'}, doc['errors'])
        res = call_plan(plan, 'brief', 'T-1')
        self.assertEqual((res.code, res.out), (1, ''), res.text)
        self.assertIn('alias W8 is used by D4 and D8', res.err)
