"""tests/local/ and tools/fill_local.py: a real project's data, kept out of git, and how its tests run.

tests/local/ is git-ignored. tools/fill_local.py copies a real plan folder, its commit log, run scripts and the
baseline tool (v0) there and keeps v0's output on that plan as goldens; the test modules in it are written by hand
and assert facts of the real plan. fill_local.py also writes tests/local/__init__.py, which makes the folder a
package, so `python3 -I -m unittest discover -s tests` runs those tests too. Without the folder they do not exist
and this module reports a skip; a test that needs a part of it uses plantest.requires_local(...).

Here: fill_local.py on a synthetic source folder (invented words only), and that skip mechanism."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from plantest import FILL_LOCAL, LOCAL, PlanTestCase, Result, clean_env, requires_local, run_plan, tree_bytes

FAKE_TOOL = '''\
"""A stand-in for a baseline plan tool: it answers from the step file names of the plan folder."""
import argparse
import os
import sys


class Plan:
    def __init__(self, root):
        self.steps = sorted(f[:-3] for f in os.listdir(os.path.join(root, 'steps')) if f.endswith('.md'))
        self.findings = []


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--plan', required=True)
    sub = ap.add_subparsers(dest='cmd', required=True)
    sub.add_parser('check')
    sub.add_parser('ready').add_argument('--all', action='store_true')
    sub.add_parser('brief').add_argument('step')
    sub.add_parser('run').add_argument('n', type=int)
    sub.add_parser('who').add_argument('path')
    args = ap.parse_args()
    plan = Plan(args.plan)
    if args.cmd == 'check':
        plan.findings.append('the lamp has no wick')
        print(len(plan.steps), 'step files;', len(plan.findings), 'errors')
        sys.exit(1)
    if args.cmd == 'ready':
        print('\\n'.join(plan.steps if args.all else plan.steps[:1]))
    elif args.cmd == 'brief':
        print('# Brief for', args.step, '(findings on the loaded plan:', str(len(plan.findings)) + ')')
    elif args.cmd == 'run' and args.n == 2:
        raise ValueError('no run 2 in this stand-in')
    elif args.cmd == 'run':
        print('Run', args.n, 'lists', ', '.join(plan.steps))
    elif args.cmd == 'who':
        print('who', args.path, file=sys.stderr)
        print('no step lists it')
    sys.exit(0)


if __name__ == '__main__':
    main()
'''

STEP = '''\
+++
id = "{id}"
title = "{title}"
stage = "S1"
run = {run}
kind = "build"
status = "open"
commit = ""
hours = [1.0, 2.0]
depends_on = []
needs = []
decisions = ["D1"]
may_change = {globs}
tests = []
stop_rules = []
+++
## What to build
{title}.
'''

LOG = '''\
# A commit log for tests: '@@commit' records, oldest first.
@@commit 1111111111111111111111111111111111111111
@@parents 0000000000000000000000000000000000000000
@@author-date 2026-01-01T12:00:00+00:00
@@commit-date 2026-01-01T12:00:00+00:00
@@subject Add the lamp body
@@body
Plan-Step: T-1
@@end-body

A\tsrc/lamp/body.txt
'''

PLAN_FILES = {
    'decisions.toml': '[[decision]]\nid = "D1"\nvalue = "a"\nstatus = "binding"\nmeaning = "the lamp is blue"\n'
                      'date = "2026-01-01"\n',
    'stages/order.toml': 'order = ["S1"]\n',
    'stages/S1.toml': '[[stage]]\nid = "S1"\ntitle = "The lamp"\n\n[[run]]\nid = 1\nstage = "S1"\n'
                      'steps = ["T-1", "T-2"]\n\n[[run]]\nid = 2\nstage = "S1"\nsteps = ["T-10"]\n',
    'steps/T-1.md': STEP.format(id='T-1', title='The lamp body', run=1, globs='["src/lamp/**", "docs/lamp.md"]'),
    'steps/T-2.md': STEP.format(id='T-2', title='The wick', run=1, globs='["src/lamp/**", "src/wick.txt"]'),
    'steps/T-10.md': STEP.format(id='T-10', title='The shade', run=2, globs='[]'),
    'rules.md': '# Rules\n- Keep the lamp lit.\n',
    'checklists/S1.md': '# Checklist\n- [ ] the lamp glows\n',
}
LEFT_OUT = {                     # what the copy leaves out
    'history.md': '# History\n- the lamp was planned\n',
    'archive/old-plan.md': '# The old plan\n',
    'graph/graph.md': '# Plan graph\n',
    '.history/20260101-120000-before/steps/T-1.md': 'old\n',
    '.DS_Store': '\x00\x01',
    'steps/.DS_Store': '\x00\x02',
}
CALLS = [['check'], ['ready'], ['ready', '--all'], ['brief', 'T-1'], ['brief', 'T-10'], ['brief', 'T-2'],
         ['run', '1'], ['run', '2'], ['who', 'docs/lamp.md'], ['who', 'src/lamp/**'], ['who', 'src/wick.txt']]
FILES = ['check.txt', 'ready.txt', 'ready-all.txt', 'brief/T-1.txt', 'brief/T-10.txt', 'brief/T-2.txt',
         'run/1.txt', 'run/2.txt', 'who/001.txt', 'who/002.txt', 'who/003.txt']
OUTPUTS = ('real-plan', 'real-commits.txt', 'run-scripts', 'v0', 'v0-golden', '__init__.py')


def write(root, files):
    for rel, text in files.items():
        p = Path(root) / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(text.encode('utf-8'))


def make_source(root):
    """A source folder in the expected layout, with decoys: a plan-like folder not named plan, a text file that is
    no commit log, and a script that is no run script."""
    src = Path(root) / 'src'
    write(src / 'lantern' / 'plan', {**PLAN_FILES, **LEFT_OUT})
    write(src / 'lantern' / 'tools', {'plan.py': FAKE_TOOL})
    write(src / 'probes' / 'tiny-plan', {'decisions.toml': ''})
    write(src, {'lantern-log.txt': LOG, 'notes.txt': 'not a log\n@@commit 2222 (a later line does not count)\n'})
    write(src / 'scripts', {f'lamp-run{n}.js': f'// run {n}\n' for n in range(1, 8)})
    write(src / 'scripts', {'helper.js': '// no run script\n'})
    return src


def fill(*args):
    p = subprocess.run([sys.executable, '-I', str(FILL_LOCAL), *map(str, args)], env=clean_env(),
                       capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=60)
    return Result(p.returncode, p.stdout, p.stderr)


class FillLocal(PlanTestCase):
    """tools/fill_local.py on a synthetic source folder; the stand-in tool plays the baseline."""

    @classmethod
    def setUpClass(cls):
        """One fill of the source, shared by the tests that only read what it wrote (shared_filled)."""
        super().setUpClass()
        cls.shared_root = Path(tempfile.mkdtemp(prefix='plantest-fill-'))
        res = fill(make_source(cls.shared_root), '--dest', cls.shared_root / 'local')
        if res.code or 'Traceback (most recent call last)' in res.text:
            raise AssertionError(res.text)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.shared_root, ignore_errors=True)
        super().tearDownClass()

    def setUp(self):
        self.root = self.tempdir()
        self.src = make_source(self.root)
        self.plan_dir = self.src / 'lantern' / 'plan'

    def shared_filled(self):
        """What filled() gives, from the class's one fill (for the tests that only read it)."""
        return self.shared_root / 'local'

    def filled(self, dest=None, *args):
        dest = dest or self.root / 'local'
        res = fill(self.src, '--dest', dest, *args)
        self.assertEqual(res.code, 0, res.text)
        self.assertNoTraceback(res)
        return dest

    def test_copies_the_plan_without_history_archive_graph_and_ds_store(self):
        dest = self.shared_filled()
        expected = {rel: text.encode('utf-8') for rel, text in PLAN_FILES.items()}
        self.assertEqual(tree_bytes(dest / 'real-plan'), expected)

    def test_copies_the_log_the_picked_run_scripts_and_the_tool_verbatim(self):
        dest = self.shared_filled()
        self.assertEqual((dest / 'real-commits.txt').read_text(encoding='utf-8'), LOG)
        self.assertEqual(tree_bytes(dest / 'run-scripts'),
                         {f'lamp-run{n}.js': f'// run {n}\n'.encode() for n in (3, 5, 6, 7)})
        self.assertEqual((dest / 'v0' / 'plan.py').read_text(encoding='utf-8'), FAKE_TOOL)
        self.assertEqual(sorted(os.listdir(dest)), sorted(OUTPUTS))
        self.assertEqual(os.listdir(dest / 'v0'), ['plan.py'])          # no __pycache__ next to the tool

    def test_goldens_keep_every_call_with_its_exit_code_and_stderr(self):
        dest = self.shared_filled()
        index = json.loads((dest / 'v0-golden' / 'index.json').read_text(encoding='utf-8'))
        self.assertEqual((index['tool'], index['plan']), ('v0/plan.py', 'real-plan'))
        self.assertEqual([c['args'] for c in index['calls']], CALLS)
        self.assertEqual([c['stdout'] for c in index['calls']], FILES)
        self.assertEqual(sorted(tree_bytes(dest / 'v0-golden')), sorted(FILES + ['index.json']))
        calls = {tuple(c['args']): c for c in index['calls']}
        self.assertEqual(calls[('check',)]['exit'], 1)
        self.assertEqual((dest / 'v0-golden' / 'check.txt').read_text(encoding='utf-8'), '3 step files; 1 errors\n')
        # the read commands share one loaded plan, but never the one check recorded its finding on
        self.assertEqual((dest / 'v0-golden' / 'brief' / 'T-2.txt').read_text(encoding='utf-8'),
                         '# Brief for T-2 (findings on the loaded plan: 0)\n')
        crash = calls[('run', '2')]
        self.assertEqual(crash['exit'], 1)
        self.assertIn('Traceback (most recent call last)', crash['stderr'])
        self.assertTrue(crash['stderr'].endswith('ValueError: no run 2 in this stand-in\n'), crash['stderr'])
        self.assertIn('"<TOOL>"', crash['stderr'])                       # no folder of this machine in a golden
        self.assertNotIn(str(dest), crash['stderr'])
        self.assertEqual(calls[('who', 'src/wick.txt')]['stderr'], 'who src/wick.txt\n')

    def test_goldens_equal_the_command_line(self):
        dest = self.shared_filled()
        index = json.loads((dest / 'v0-golden' / 'index.json').read_text(encoding='utf-8'))
        for c in index['calls']:
            with self.subTest(args=c['args']):
                res = run_plan(dest / 'real-plan', *c['args'], tool=dest / 'v0' / 'plan.py')
                self.assertEqual(res.out, (dest / 'v0-golden' / c['stdout']).read_text(encoding='utf-8'))
                self.assertEqual(res.code, c['exit'])
                if c['args'] == ['run', '2']:              # a traceback names the tool's path and other frames
                    self.assertEqual(res.err.splitlines()[-1], c['stderr'].splitlines()[-1])
                else:
                    self.assertEqual(res.err, c['stderr'])

    def test_a_second_run_gives_identical_bytes(self):
        first = self.filled()
        before = tree_bytes(first)
        res = fill(self.src, '--dest', first)
        self.assertEqual(res.code, 0, res.text)
        self.assertIn('real-plan/         8 files, 0 written, 0 removed', res.out)
        self.assertEqual(tree_bytes(first), before)
        self.assertEqual(tree_bytes(self.filled(self.root / 'other')), before)

    def test_refreshes_its_own_outputs_and_leaves_every_other_file_alone(self):
        dest = self.root / 'local'
        mine = {'real.plan.toml': '[ids]\nstep = [\'T-\\d+\']\n', 'real-plan.expected': '', '__init__.py': '# mine\n',
                'test_mine.py': '# mine\n', 'notes/today.md': 'the lamp\n', 'run-scripts/lamp-run4.js': '// mine\n'}
        write(dest, mine)
        self.filled(dest)
        clean = tree_bytes(dest)
        for rel, text in mine.items():
            self.assertEqual(clean[rel], text.encode('utf-8'), rel)
        write(dest, {'real-plan/steps/T-1.md': 'changed\n', 'real-plan/.history/x/T-1.md': 'a snapshot\n',
                     'real-plan/graph/graph.md': 'stale\n', 'v0-golden/who/004.txt': 'stale\n',
                     'v0/plan.py': '# changed\n', 'real-commits.txt': 'changed\n'})
        (dest / 'v0-golden' / 'check.txt').unlink()
        (dest / 'run-scripts' / 'lamp-run3.js').unlink()
        shutil.rmtree(dest / 'real-plan' / 'checklists')
        (dest / 'real-plan' / 'rules.md').unlink()
        write(dest, {'real-plan/checklists': 'a file where a folder goes\n',
                     'real-plan/rules.md/inner.md': 'a folder where a file goes\n'})
        self.filled(dest)
        self.assertEqual(tree_bytes(dest), clean)

    def test_options_name_the_parts(self):
        other = self.root / 'other-src'
        shutil.copytree(self.src, other)
        write(other / 'second' / 'plan', PLAN_FILES)                       # now there are two of everything
        write(other / 'second' / 'tools', {'plan.py': FAKE_TOOL})
        write(other, {'second-log.txt': LOG})
        write(other / 'second' / 'scripts', {'b-run1.js': '// b\n'})
        dest = self.root / 'local'
        res = fill(other, '--dest', dest)
        self.assertEqual(res.code, 2, res.text)
        res = fill(other, '--dest', dest, '--plan-dir', other / 'second' / 'plan', '--tool',
                   other / 'second' / 'tools' / 'plan.py', '--log', other / 'second-log.txt',
                   '--scripts', other / 'second' / 'scripts', '--runs', '1')
        self.assertEqual(res.code, 0, res.text)
        self.assertEqual(tree_bytes(dest / 'real-plan'), {rel: t.encode('utf-8') for rel, t in PLAN_FILES.items()})
        self.assertEqual(tree_bytes(dest / 'run-scripts'), {'b-run1.js': b'// b\n'})

    def test_an_unclear_source_stops_before_writing(self):
        cases = {
            'two plan folders': ({'second/plan/decisions.toml': ''}, 'found 2: lantern/plan, second/plan'),
            'two tools': ({'second/tools/plan.py': ''}, 'found 2: lantern/tools/plan.py, second/tools/plan.py'),
            'two logs': ({'second-log.txt': LOG}, 'found 2: lantern-log.txt, second-log.txt'),
            'two script folders': ({'more/x-run1.js': ''}, 'found 2: more, scripts'),
        }
        for name, (extra, message) in cases.items():
            with self.subTest(name):
                src = self.root / name.replace(' ', '-')
                shutil.copytree(self.src, src)
                write(src, extra)
                dest = self.root / 'dest'
                res = fill(src, '--dest', dest)
                self.assertEqual(res.code, 2, res.text)
                self.assertIn(message, res.err)
                self.assertNoTraceback(res)
                self.assertFalse(dest.exists())
        res = fill(self.src, '--dest', self.root / 'dest', '--runs', '3,9')
        self.assertEqual(res.code, 2, res.text)
        self.assertIn('run script for run 9, found 0', res.err)
        res = fill(self.root / 'missing', '--dest', self.root / 'dest')
        self.assertEqual(res.code, 2, res.text)
        self.assertIn('no such folder', res.err)
        res = fill(self.src, '--dest', self.plan_dir)                    # its real-plan/ would sit in the source
        self.assertEqual(res.code, 2, res.text)
        self.assertIn('overlap', res.err)
        self.assertFalse(self.root.joinpath('dest').exists())
        self.assertFalse((self.plan_dir / 'real-plan').exists())


class LocalFolder(PlanTestCase):
    """The skip mechanism: requires_local, the package that discover recurses into, and this checkout's folder."""

    def test_requires_local_skips_with_the_reason_or_runs(self):
        base = self.tempdir()
        (base / 'here').mkdir()

        class Probe(unittest.TestCase):
            @requires_local('here', base=base)
            def test_present(self):
                pass

            @requires_local('here', 'gone.txt', base=base)
            def test_missing(self):
                pass

        result = unittest.TestResult()
        unittest.defaultTestLoader.loadTestsFromTestCase(Probe).run(result)
        self.assertEqual((result.testsRun, len(result.failures), len(result.errors)), (2, 0, 0))
        self.assertEqual([(t.id().rsplit('.', 1)[-1], reason) for t, reason in result.skipped],
                         [('test_missing', f'{base}/gone.txt is missing (python3 -I tools/fill_local.py fills '
                                           'tests/local/)')])

    def test_discover_runs_a_local_package_and_skips_nothing_without_it(self):
        tests = self.tempdir() / 'tests'
        write(tests, {'test_top.py': 'import unittest\n\n\nclass Top(unittest.TestCase):\n'
                                     '    def test_top(self):\n        pass\n',
                      'local/__init__.py': '',
                      'local/test_inner.py': 'import unittest\n\n\nclass Inner(unittest.TestCase):\n'
                                             '    def test_inner(self):\n        pass\n'})

        def discover():
            p = subprocess.run([sys.executable, '-I', '-m', 'unittest', 'discover', '-s', str(tests), '-v'],
                               cwd=tests.parent, env=clean_env(), capture_output=True, text=True, timeout=60)
            self.assertEqual(p.returncode, 0, p.stderr)
            return p.stderr
        out = discover()
        self.assertIn('test_inner (local.test_inner.Inner', out)
        self.assertIn('Ran 2 tests', out)
        shutil.rmtree(tests / 'local')
        self.assertIn('Ran 1 test in', discover())

    def test_this_checkout_has_a_package_or_no_local_folder(self):
        if not LOCAL.exists():
            self.skipTest('tests/local/ is missing, so the tests on real project data do not run '
                          '(python3 -I tools/fill_local.py fills it)')
        self.assertTrue((LOCAL / '__init__.py').is_file(),
                        'tests/local/ has no __init__.py, so discover skips its tests: run python3 -I '
                        'tools/fill_local.py')


if __name__ == '__main__':
    unittest.main()
