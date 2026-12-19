"""tools/compare.py: two plan tool files side by side on one plan folder (synthetic plans and stand-in tools only).

- Lines: compare_lines classifies two outputs (equal; superset: every old line in order, plus added ones;
  different: missing, out of order, added), check_counts reads a check summary, graph_counts a graph.json.
- StandIns: two small stand-in tools that log the calls they get and print fixed lines; compare.py runs in this
  process (main(argv)), each tool in one process of its own. The calls (check, ready --all, brief of every step in
  natural order, run of every run, who of every may_change entry or of every --paths line, graph --out), --config for
  the new tool only, every file below --out and nothing else, the report and compare.json, an old tool that writes
  into the plan folder, a tool without main() (exit 4) and the usage errors (exit 2, nothing written).
- WithPlanPy: plan.py against a copy that adds a line to a brief and drops one from a run listing, on a fixture copy.
"""
import json
from pathlib import Path

from plantest import PLAN_PY, ROOT, PlanTestCase, load_module, tree_bytes

COMPARE_PY = ROOT / 'tools' / 'compare.py'
COMPARE = load_module(COMPARE_PY)

STAND_IN = '''\
"""A stand-in plan tool for tests/test_compare.py: it logs each call and prints fixed lines."""
import json
import os
import sys

SIDE = 'old'
WRITES = False         # True: check writes a file into the plan folder


def main():
    argv = sys.argv[1:]
    with open(os.path.splitext(os.path.abspath(__file__))[0] + '-calls.jsonl', 'a', encoding='utf-8') as f:
        f.write(json.dumps(argv) + '\\n')
    plan, rest = argv[1], argv[2:]
    if rest[:1] == ['--config']:
        rest = rest[2:]
    cmd, args = rest[0], rest[1:]
    new = SIDE == 'new'
    if cmd == 'graph':
        out = args[1]
        os.makedirs(out)
        nodes = [{'id': 'a', 'type': 'step'}, {'id': 'b', 'type': 'step'}]
        edges = [{'from': 'a', 'to': 'b', 'type': 'depends_on'}]
        doc = {'schema': 'x/1', 'data': {'nodes': nodes, 'edges': edges}} if new else \\
            {'nodes': nodes, 'edges': edges + [{'from': 'a', 'to': 'file:src/x', 'type': 'changes'}]}
        with open(os.path.join(out, 'graph.json'), 'w', encoding='utf-8') as f:
            json.dump(doc, f)
        print('wrote', out)
        return 0
    if cmd == 'check':
        if WRITES:
            with open(os.path.join(plan, 'written.txt'), 'w', encoding='utf-8') as f:
                f.write('a tool that writes\\n')
        print('warning: a finding')
        print('3 step files, 2 decisions; 0 errors, 1 warnings; 5 mentions checked' if new else
              '3 step files, 2 decisions, 4 notes; 0 errors, 1 warnings')
        return 0
    lines = {('brief', 'T-2'): ['# Brief for T-2', 'Blocked by: dependency T-1 is open', 'text'] if new else
             ['# Brief for T-2', 'text'],
             ('brief', 'T-10'): ['# Brief for T-10', 'second', 'first'] if new else ['# Brief for T-10', 'first',
                                                                                   'second'],
             ('run', '1'): ['Run 1'] if new else ['Run 1', '  T-1  open']}.get((cmd, *args), [cmd, *args])
    print('\\n'.join(lines))
    if (cmd, *args) == ('who', 'docs/**'):
        print('note: one', file=sys.stderr)
        if new:
            print('note: two', file=sys.stderr)
    return 1 if new and (cmd, *args) == ('run', '2') else 0
'''

STEP = '+++\nid = "{id}"\nmay_change = {globs}\n+++\nThe text.\n'
WRAPPER = '''\
"""plan.py, with one line added to brief T-2 and the first entry of run 1 dropped."""
import contextlib
import importlib.util
import io
import sys

spec = importlib.util.spec_from_file_location('wrapped_plan', {plan_py!r})
base = importlib.util.module_from_spec(spec)
spec.loader.exec_module(base)


def main():
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = base.main()
    lines = out.getvalue().splitlines(True)
    if sys.argv[-2:] == ['brief', 'T-2']:
        lines.insert(1, 'an added line\\n')
    if sys.argv[-2:] == ['run', '1']:
        del lines[1]
    sys.stdout.write(''.join(lines))
    return code
'''


def compare(*argv):
    """compare.py's main() in this process: (exit code, stdout, stderr)."""
    import contextlib
    import io
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = COMPARE.main([str(a) for a in argv])
    return code, out.getvalue(), err.getvalue()


def body(report):
    """The report without its three head lines (paths and shas)."""
    return report.split('\n', 4)[4]


class Lines(PlanTestCase):
    def test_equal_superset_and_different(self):
        f = COMPARE.compare_lines
        self.assertEqual(f(['a', 'b'], ['a', 'b']), ('equal', [], [], []))
        self.assertEqual(f(['a', 'b'], ['x', 'a', 'y', 'b', 'z']), ('superset', [], [], ['x', 'y', 'z']))
        self.assertEqual(f(['a', 'b', 'a'], ['a', 'b', 'b', 'a']), ('superset', [], [], ['b']))
        self.assertEqual(f(['a', 'b', 'c'], ['a', 'c']), ('different', ['b'], [], []))
        cls, missing, moved, added = f(['a', 'b', 'c'], ['a', 'c', 'b'])      # b or c: either is out of order
        self.assertEqual((cls, missing, len(moved), added), ('different', [], 1, []))
        self.assertEqual(f(['a', 'b', 'c'], ['a', 'B', 'c', 'd']), ('different', ['b'], [], ['B', 'd']))
        self.assertEqual(f([], ['a']), ('superset', [], [], ['a']))
        self.assertEqual(f(['a'], []), ('different', ['a'], [], []))

    def test_a_call_is_different_when_its_exit_code_or_stderr_differs(self):
        f = COMPARE.compare_call
        self.assertEqual(f((0, 'a\n', ''), (0, 'a\n', ''))['class'], 'equal')
        self.assertEqual(f((0, 'a\n', 'w\n'), (0, 'a\nb\n', 'w\nv\n'))['class'], 'superset')
        self.assertEqual(f((0, 'a\n', ''), (1, 'a\n', ''))['class'], 'different')
        r = f((0, 'a\n', 'w\n'), (0, 'a\n', ''))
        self.assertEqual((r['class'], r['stderr']['missing'], r['exit']), ('different', ['w'], {'old': 0, 'new': 0}))

    def test_check_counts(self):
        self.assertEqual(COMPARE.check_counts('ERROR: x\n46 step files, 27 notes; 0 errors, 2 warnings\n'),
                         {'step files': 46, 'notes': 27, 'errors': 0, 'warnings': 2})
        self.assertEqual(COMPARE.check_counts('3 runs; 1 errors, 0 warnings; 141 mentions checked, 1 suppressions\n'
                                              'trailing text\n'),
                         {'runs': 3, 'errors': 1, 'warnings': 0, 'mentions checked': 141, 'suppressions': 1})
        self.assertEqual(COMPARE.check_counts('no counts here\n'), {})

    def test_graph_counts(self):
        d = self.tempdir()
        self.assertEqual(COMPARE.graph_counts(d), {'error': 'graph.json: missing'})
        (d / 'graph.json').write_text('{"nodes": 1}', encoding='utf-8')
        self.assertEqual(COMPARE.graph_counts(d), {'error': 'graph.json: no lists of nodes and edges'})
        (d / 'graph.json').write_text('not json', encoding='utf-8')
        self.assertEqual(COMPARE.graph_counts(d), {'error': 'graph.json: not JSON'})
        nodes = [{'id': 'step:T-1', 'type': 'step'}, {'id': 'decision:D1', 'type': 'decision'}]
        edges = [{'from': 'step:T-1', 'to': 'decision:D1', 'type': 'decisions'},
                 {'from': 'step:T-1', 'to': 'step:T-9', 'type': 'depends_on'}]
        for doc in ({'nodes': nodes, 'edges': edges}, {'schema': 'plan/1', 'data': {'nodes': nodes, 'edges': edges}}):
            (d / 'graph.json').write_text(json.dumps(doc), encoding='utf-8')
            self.assertEqual(COMPARE.graph_counts(d), {
                'nodes': 2, 'edges': 2, 'dangling': 1, 'node_types': {'decision': 1, 'step': 1},
                'edge_types': {'decisions': 1, 'depends_on': 1}, 'dangling_edges': ['depends_on: step:T-1 -> step:T-9']})


class StandIns(PlanTestCase):
    @classmethod
    def setUpClass(cls):
        import shutil
        import tempfile
        cls.root = Path(tempfile.mkdtemp(prefix='plantest-compare-'))
        cls.addClassCleanup(shutil.rmtree, cls.root, True)
        cls.plan = cls.root / 'plan'
        for sid, globs in (('T-1', '["src/**"]'), ('T-2', '["docs/**", "src/**"]'), ('T-10', '[]')):
            (cls.plan / 'steps').mkdir(parents=True, exist_ok=True)
            (cls.plan / 'steps' / f'{sid}.md').write_text(STEP.format(id=sid, globs=globs), encoding='utf-8')
        (cls.plan / 'stages').mkdir()
        (cls.plan / 'stages' / 'S1.toml').write_text('[[run]]\nid = 2\n\n[[run]]\nid = 1\n', encoding='utf-8')
        (cls.plan / 'stages' / 'bad.toml').write_text('[[run\n', encoding='utf-8')
        cls.config = cls.root / 'other.toml'
        cls.config.write_text('', encoding='utf-8')
        cls.tools = cls.root / 'tools'
        cls.tools.mkdir()
        cls.old, cls.new, cls.same = cls.tools / 'old.py', cls.tools / 'new.py', cls.tools / 'same.py'
        cls.old.write_text(STAND_IN.replace('WRITES = False', 'WRITES = True'), encoding='utf-8')
        cls.new.write_text(STAND_IN.replace("SIDE = 'old'", "SIDE = 'new'"), encoding='utf-8')
        cls.same.write_text(STAND_IN.replace("SIDE = 'old'", "SIDE = 'new'"), encoding='utf-8')
        cls.before = tree_bytes(cls.plan)
        cls.out = cls.root / 'out'
        cls.res = compare('--old', cls.old, '--new', cls.new, '--plan', cls.plan, '--config', cls.config, '--out',
                          cls.out)
        cls.paths = cls.root / 'paths.txt'
        cls.paths.write_text('# repository paths\n\nsrc/a.txt\n  docs/b.md  \n', encoding='utf-8')
        cls.out2 = cls.root / 'out2'
        cls.equal = compare('--old', cls.same, '--new', cls.new, '--plan', cls.plan, '--paths', cls.paths, '--out',
                            cls.out2)         # two copies of the new stand-in: the same output
        cls.calls = {side: [json.loads(line) for line in (cls.tools / f'{side}-calls.jsonl').read_text(
            encoding='utf-8').splitlines()] for side in ('old', 'new', 'same')}

    def test_the_calls_each_tool_gets(self):
        plan = str(self.plan)
        want = ([['check'], ['ready', '--all'], ['brief', 'T-1'], ['brief', 'T-2'], ['brief', 'T-10'], ['run', '1'],
                 ['run', '2'], ['who', 'docs/**'], ['who', 'src/**']])
        self.assertEqual(self.calls['old'], [['--plan', plan] + c for c in want]
                         + [['--plan', plan, 'graph', '--out', str(self.out / 'old' / 'graph')]])
        self.assertEqual(self.calls['new'][:len(want) + 1], [['--plan', plan, '--config', str(self.config)] + c for c in want]
                         + [['--plan', plan, '--config', str(self.config), 'graph', '--out',
                             str(self.out / 'new' / 'graph')]])
        for side, tool in (('old', 'same'), ('new', 'new')):           # the second run: --paths, no --config
            self.assertEqual(self.calls[tool][-(len(want) + 1):],
                             [['--plan', plan] + c for c in want if c[0] != 'who']
                             + [['--plan', plan, 'who', 'src/a.txt'], ['--plan', plan, 'who', 'docs/b.md'],
                                ['--plan', plan, 'graph', '--out', str(self.out2 / side / 'graph')]])
        self.assertEqual(len(self.calls['new']), 2 * (len(want) + 1))

    def test_the_report(self):
        code, out, err = self.res
        self.assertEqual((code, err), (1, ''))
        self.assertEqual(out.splitlines()[:3], [
            f'compare.py: old {self.old} (sha256 {COMPARE.file_sha(self.old)[:12]}), new {self.new} (sha256 '
            f'{COMPARE.file_sha(self.new)[:12]})',
            f'plan {self.plan}; the new tool with --config {self.config}; who for the may_change entries',
            f'outputs in {self.out}'])
        self.assertEqual(body(out), '\n'.join([
            'check: different (1 line missing, 1 line added)',
            '  - 3 step files, 2 decisions, 4 notes; 0 errors, 1 warnings',
            '  + 3 step files, 2 decisions; 0 errors, 1 warnings; 5 mentions checked',
            '  counts: equal: step files 3, decisions 2, errors 0, warnings 1; only old: notes 4; only new: mentions '
            'checked 5',
            'brief T-2: superset (1 line added)',
            '  + Blocked by: dependency T-1 is open',
            'brief T-10: different (1 line out of order)',
            '  ~ second',
            'run 1: different (1 line missing)',
            '  -   T-1  open',
            'run 2: different (exit 0 -> 1)',
            'who docs/**: superset (1 line added on stderr)',
            '  [stderr] + note: two',
            'graph:',
            '  old: 2 nodes (2 step), 2 edges, 1 dangling',
            '  new: 2 nodes (2 step), 1 edge, 0 dangling',
            '',
            '9 calls: 3 equal, 2 superset, 4 different; the new graph: no dangling edge; the plan folder: CHANGED '
            '(written.txt)', '']))
        self.assertEqual((self.out / 'report.txt').read_text(encoding='utf-8'), out)

    def test_the_files_below_out_and_nothing_else(self):
        names = ['check', 'ready-all', 'brief/T-1', 'brief/T-2', 'brief/T-10', 'run/1', 'run/2', 'who/001',
                 'who/002', 'graph']
        files = sorted(p.relative_to(self.out).as_posix() for p in self.out.rglob('*') if p.is_file())
        self.assertEqual(files, sorted(['compare.json', 'report.txt'] + [f'{side}/{n}.txt' for side in ('old', 'new')
                                                                         for n in names]
                                       + ['old/who/001.err', 'new/who/001.err', 'old/graph/graph.json',
                                          'new/graph/graph.json']))
        self.assertEqual((self.out / 'new' / 'brief' / 'T-2.txt').read_text(encoding='utf-8'),
                         '# Brief for T-2\nBlocked by: dependency T-1 is open\ntext\n')
        self.assertEqual((self.out / 'new' / 'who' / '001.err').read_text(encoding='utf-8'), 'note: one\nnote: two\n')
        self.assertEqual(sorted(p.name for p in self.root.iterdir()),
                         ['other.toml', 'out', 'out2', 'paths.txt', 'plan', 'tools'])
        self.assertEqual(sorted(p.name for p in self.tools.iterdir()),
                         ['new-calls.jsonl', 'new.py', 'old-calls.jsonl', 'old.py', 'same-calls.jsonl', 'same.py'],
                         'no bytecode next to a tool')
        self.assertEqual(set(tree_bytes(self.plan)) - set(self.before), {'written.txt'}, 'only the old tool wrote')

    def test_compare_json(self):
        doc = json.loads((self.out / 'compare.json').read_text(encoding='utf-8'))
        self.assertEqual(doc['summary'], {'calls': 9, 'equal': 3, 'superset': 2, 'different': 4})
        self.assertEqual((doc['schema'], doc['config'], doc['plan_changed']), ('compare/1', str(self.config),
                                                                               ['written.txt']))
        run1 = next(c for c in doc['calls'] if c['args'] == ['run', '1'])
        self.assertEqual(run1, {'args': ['run', '1'], 'file': 'run/1.txt', 'class': 'different',
                                'exit': {'old': 0, 'new': 0},
                                'stdout': {'missing': ['  T-1  open'], 'moved': [], 'added': []},
                                'stderr': {'missing': [], 'moved': [], 'added': []}})
        self.assertEqual(doc['check_counts']['old'], {'step files': 3, 'decisions': 2, 'notes': 4, 'errors': 0,
                                                      'warnings': 1})
        self.assertEqual((doc['graph']['old']['dangling_edges'], doc['graph']['new']['dangling']),
                         (['changes: a -> file:src/x'], 0))

    def test_the_same_output_with_paths(self):
        code, out, err = self.equal
        self.assertEqual((code, err), (0, ''))
        self.assertIn('; who for 2 paths of ', out.splitlines()[1])
        self.assertEqual(body(out), 'graph:\n  old: 2 nodes (2 step), 1 edge, 0 dangling\n'
                                    '  new: 2 nodes (2 step), 1 edge, 0 dangling\n\n'
                                    '9 calls: 9 equal, 0 superset, 0 different; the new graph: no dangling edge; the '
                                    'plan folder: unchanged\n')

    def test_a_tool_without_main_cannot_be_run(self):
        tool = self.tempdir() / 'nomain.py'
        tool.write_text('VALUE = 1\n', encoding='utf-8')
        out = self.tempdir() / 'out'
        code, stdout, err = compare('--old', tool, '--new', self.new, '--plan', self.plan, '--out', out)
        self.assertEqual((code, stdout), (4, ''))
        self.assertEqual(err, f'compare.py: {tool}: could not be run (exit 1): {tool}: no main() to call\n')

    def test_usage_errors_write_nothing(self):
        full = self.tempdir()
        (full / 'x').write_text('', encoding='utf-8')
        gone = self.tempdir() / 'gone'
        new = self.tempdir() / 'new-out'
        base = ['--old', self.old, '--new', self.new, '--plan', self.plan]
        for argv, msg in (
                (base + ['--out', full], f'--out {full}: not empty; give a new or empty folder'),
                (base + ['--out', self.plan / 'out'], f'--out {self.plan / "out"}: inside the plan folder; nothing '
                                                      f'is written there'),
                (['--old', gone, '--new', self.new, '--plan', self.plan, '--out', new], f'--old {gone}: no such file'),
                (['--old', self.old, '--new', self.new, '--plan', gone, '--out', new], f'--plan {gone}: no such folder'),
                (base + ['--config', gone, '--out', new], f'--config {gone}: no such file'),
                (base + ['--paths', gone, '--out', new], f'--paths {gone}: cannot read it (FileNotFoundError)')):
            with self.subTest(msg=msg):
                before = tree_bytes(self.root)
                self.assertEqual(compare(*argv), (2, '', f'compare.py: {msg}\n'))
                self.assertEqual(tree_bytes(self.root), before)
                self.assertFalse(new.exists())
        self.assertEqual(compare('--old', self.old)[0], 2)          # argparse: --new and --plan are required


class WithPlanPy(PlanTestCase):
    def test_plan_py_against_a_copy_that_adds_and_drops_a_line(self):
        plan = self.fixture('two-step')
        before = tree_bytes(plan)
        new = self.tempdir() / 'plan_changed.py'
        new.write_text(WRAPPER.format(plan_py=str(PLAN_PY)), encoding='utf-8')
        paths = plan.parent / 'paths.txt'
        paths.write_text('src/lamp.txt\ndocs/guide.md\n', encoding='utf-8')
        out = self.tempdir() / 'out'
        code, stdout, err = compare('--old', PLAN_PY, '--new', new, '--plan', plan, '--paths', paths, '--out', out)
        self.assertEqual((code, err), (1, ''))
        first_run_line = (out / 'old' / 'run' / '1.txt').read_text(encoding='utf-8').splitlines()[1]
        graph = COMPARE.graph_counts(out / 'old' / 'graph')
        self.assertEqual(body(stdout), '\n'.join([
            'brief T-2: superset (1 line added)',
            '  + an added line',
            'run 1: different (1 line missing)',
            f'  - {first_run_line}',
            'graph:',
            f'  {COMPARE.graph_line("old", {**graph, "exit": 0})}',
            f'  {COMPARE.graph_line("new", {**graph, "exit": 0})}',
            '',
            '7 calls: 5 equal, 1 superset, 1 different; the new graph: no dangling edge; the plan folder: unchanged',
            '']))
        self.assertGreater(graph['nodes'], 0)
        self.assertEqual(graph['dangling'], 0)
        self.assertEqual(tree_bytes(plan), before)
        self.assertEqual(json.loads((out / 'compare.json').read_text(encoding='utf-8'))['summary'],
                         {'calls': 7, 'equal': 5, 'superset': 1, 'different': 1})
