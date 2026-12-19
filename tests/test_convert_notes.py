"""convert/notes.py (PT-3): the one-time add-on-note conversion, moved out of plan.py with its behaviour: `notes`
lists an old single-file plan's '- From ...:' notes into notes.json, `check` sees that every note was merged into a
step (merged_notes) or dropped with a reason (dropped*.md). Synthetic plans with invented words."""
import json
import os

from plantest import CONVERT_NOTES, PlanTestCase, run_plan

OLD_PLAN = '''\
# The old lamp plan

## Global rules
- Keep the lamp lit.
- From the first review: never paint the wick.
  It melts.

### Stage S1 lamp body
- **T-1 Lamp body**: build the round body.
  - From T-0: the body is glass.
- **T-2 Lamp stand**: the stand.
- **Stage S1 review**: three lenses.
  - **From the developer**: a softer glow.

#### Run 2 finishing
- From the shop: order wicks.
'''
NOTES = [
    {'id': 'Global rules#1', 'owner': 'Global rules', 'stage': 'global', 'line': 5, 'source': 'From the first review',
     'text': '- From the first review: never paint the wick.\n  It melts.'},
    {'id': 'T-1#1', 'owner': 'T-1', 'stage': 'S1', 'line': 10, 'source': 'From T-0',
     'text': '  - From T-0: the body is glass.'},
    {'id': 'Stage S1 review#1', 'owner': 'Stage S1 review', 'stage': 'S1', 'line': 13,
     'source': 'From the developer', 'text': '  - **From the developer**: a softer glow.'},
    {'id': 'Run 2 finishing#1', 'owner': 'Run 2 finishing', 'stage': 'S1', 'line': 16, 'source': 'From the shop',
     'text': '- From the shop: order wicks.'},
]


class Notes(PlanTestCase):
    """convert/notes.py in this process (its main(argv), as plan.py's); MalformedNotes in test_writes.py runs it as a
    separate process."""

    def notes(self, plan, *args):
        return self.plan(plan, *args, tool=CONVERT_NOTES)

    def setUp(self):
        self.plan_dir = self.fixture('two-step')
        self.old = self.tempdir() / 'old-plan.md'
        self.old.write_text(OLD_PLAN, encoding='utf-8')

    def write_coverage(self, merged, dropped):
        """notes.json with NOTES, T-2 listing `merged`, and dropped-<name>.md files ({name: [(id, reason)]})."""
        (self.plan_dir / 'notes.json').write_text(json.dumps(NOTES, ensure_ascii=False, indent=1), encoding='utf-8')
        step = self.plan_dir / 'steps' / 'T-2.md'
        text = step.read_text(encoding='utf-8')
        step.write_text(text.replace('stop_rules = []\n', f'stop_rules = []\nmerged_notes = {json.dumps(merged)}\n'),
                        encoding='utf-8')
        for name, rows in dropped.items():
            (self.plan_dir / f'dropped-{name}.md').write_text(
                '# Dropped notes\n' + ''.join(f'- {i}: {why}\n' for i, why in rows), encoding='utf-8')

    def test_notes_lists_every_note_with_its_owner_stage_and_line(self):
        res = self.notes(self.plan_dir, 'notes', self.old)
        self.assertEqual(res.code, 0, res.text)
        self.assertEqual(json.loads((self.plan_dir / 'notes.json').read_text(encoding='utf-8')), NOTES)
        lines = res.out.splitlines()
        self.assertEqual(lines[0], f'4 notes from line 1 -> {self.plan_dir / "notes.json"}')
        self.assertEqual(lines[2], f'  {"T-1#1":28} {"S1":6} line {10:5} From T-0')
        self.assertEqual(sorted(os.listdir(self.plan_dir)), ['decisions.toml', 'done.toml', 'notes.json',
                                                             'plan.toml', 'stages', 'steps'])

    def test_from_heading_collects_later_notes_only(self):
        out = self.tempdir() / 'n.json'
        res = self.notes(self.plan_dir, 'notes', self.old, '--from-heading', '#### Run 2', '--out', out)
        self.assertEqual(res.code, 0, res.text)
        self.assertEqual(json.loads(out.read_text(encoding='utf-8')), NOTES[3:])
        self.assertFalse((self.plan_dir / 'notes.json').exists())
        res = self.notes(self.plan_dir, 'notes', self.old, '--from-heading', '#### Run 9')
        self.assertEqual((res.code, res.err), (1, "heading '#### Run 9' not found\n"), res.text)

    def test_owner_patterns_are_options(self):
        out = self.tempdir() / 'n.json'
        res = self.notes(self.plan_dir, 'notes', self.old, '--step-id', 'X-\\d+', '--owner-line', '^- none',
                         '--stage-heading', '^### Part (\\S+)', '--out', out)
        self.assertEqual(res.code, 0, res.text)
        notes = json.loads(out.read_text(encoding='utf-8'))
        self.assertEqual([(n['id'], n['stage']) for n in notes],
                         [('Global rules#1', 'global'), ('Stage S1 lamp body#1', 'global'),
                          ('Stage S1 lamp body#2', 'global'), ('Run 2 finishing#1', 'global')])

    def test_check_passes_when_every_note_is_merged_or_dropped(self):
        self.write_coverage(['T-1#1', 'Stage S1 review#1'], {'a': [('Global rules#1', 'kept in the rules')],
                                                             'b': [('Run 2 finishing#1', 'bought already')]})
        res = self.notes(self.plan_dir, 'check')
        self.assertEqual((res.code, res.out), (0, '4 notes; 0 errors\n'), res.text)

    def test_check_reports_each_gap(self):
        self.write_coverage(['T-1#1', 'T-9#1'], {'a': [('T-1#1', 'also dropped'), ('Global rules#1', 'kept')],
                                                 'b': [('Global rules#1', 'twice')]})
        res = self.notes(self.plan_dir, 'check')
        self.assertEqual(res.code, 1, res.text)
        self.assertEqual(res.out.splitlines(), [
            'ERROR: dropped-b.md: note Global rules#1 dropped twice',
            'ERROR: steps/T-2.md: merged note T-9#1 is not in notes.json',
            'ERROR: note T-1#1: merged into [\'T-2\'] and dropped',
            'ERROR: note Stage S1 review#1 (From the developer, old line 13): neither merged nor in a dropped*.md',
            'ERROR: note Run 2 finishing#1 (From the shop, old line 16): neither merged nor in a dropped*.md',
            '4 notes; 5 errors'])

    def test_check_by_stage_and_by_field(self):
        self.write_coverage(['T-1#1'], {})
        res = self.notes(self.plan_dir, 'check', '--stage', 'global')
        self.assertEqual(res.code, 1, res.text)
        self.assertEqual(len(res.out.splitlines()), 2, res.text)        # Global rules#1 only
        res = self.notes(self.plan_dir, 'check', '--field', 'tests')
        self.assertIn('note T-1#1 (From T-0, old line 10): neither merged', res.out)

    def test_step_files_with_crlf_line_ends(self):
        """As plan.py, notes.py reads a step file whose lines end in '\\r\\n' (it read none such: 'no +++ front
        matter')."""
        self.write_coverage(['T-1#1', 'Stage S1 review#1'], {'a': [('Global rules#1', 'kept in the rules')],
                                                             'b': [('Run 2 finishing#1', 'bought already')]})
        for p in [self.plan_dir / 'steps' / 'T-2.md', *self.plan_dir.glob('dropped-*.md')]:
            p.write_bytes(p.read_bytes().replace(b'\n', b'\r\n'))
        res = self.notes(self.plan_dir, 'check')
        self.assertEqual((res.code, res.out, res.err), (0, '4 notes; 0 errors\n', ''))

    def test_plan_py_ignores_notes(self):
        """The core knows no notes: an uncovered note is no finding of plan.py check."""
        self.write_coverage([], {})
        (self.plan_dir / 'plan.toml').write_text(
            "[ids]\nstep = ['T-\\d+']\n[fields]\nmerged_notes = { type = \"list[str]\" }\n", encoding='utf-8')
        res = run_plan(self.plan_dir, 'check')
        self.assertEqual(res.code, 0, res.text)
        self.assertNotIn('note', res.out.replace('notes;', ''))
