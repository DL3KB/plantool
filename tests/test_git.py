"""The git link's base (PT-9): the one git layer of plan.py, the project repository, the commits of a run, `log`,
the leftover check, and tests/replay.py, which later steps build on.

One scratch history per class (setUpClass): tests/replay.py replays LOG, an invented log in the '@@commit' format,
into <temporary folder>/repo with git fast-import, and the fixture git-link (plan.toml: repo = "../repo") goes to
<temporary folder>/plan, its recorded commits turned into the replayed shas. Git runs only inside temporary folders,
in plantest's clean environment (no global or system config)."""
import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

import replay
from plantest import (PLAN_PY, PlanTestCase, clean_env, git, load_module, make_repo, requires_git, shared,
                      tree_bytes)
from test_output import envelope

V1 = load_module(PLAN_PY)

# c1 adds and changes a file of the base, c2 renames and deletes (no trailer: T-2 records it), c3 is a side line that
# c4 merges, c5 has one trailer, c6 is a fix commit with two trailers (one lists two ids, one of them not in the
# plan), c7 names no step. T-0 (done.toml) records the base, the parent the log does not hold.
LOG = """# An invented log in the format of tests/local/real-commits.txt.
@@commit 1111111111111111111111111111111111111111
@@parents 0000000000000000000000000000000000000000
@@author-date 2026-01-02T10:00:00+01:00
@@commit-date 2026-01-02T10:05:00+01:00
@@subject Lamp: the round body
@@body
The body, and the base file reworded.

Plan-Step: T-1
@@end-body

A\tsrc/lamp.txt
M\tsrc/base.txt
@@commit 2222222222222222222222222222222222222222
@@parents 1111111111111111111111111111111111111111
@@author-date 2026-01-02T11:00:00+01:00
@@commit-date 2026-01-02T11:00:00+01:00
@@subject Switch: the base becomes the switch
@@body
@@end-body

R087\tsrc/base.txt\tsrc/switch name.txt
D\tsrc/gone.txt
@@commit 3333333333333333333333333333333333333333
@@parents 1111111111111111111111111111111111111111
@@author-date 2026-01-02T12:00:00+01:00
@@commit-date 2026-01-02T12:00:00+01:00
@@subject Side part
@@body
Plan-Step: T-3
@@end-body

A\tside/part.txt
@@commit 4444444444444444444444444444444444444444
@@parents 2222222222222222222222222222222222222222 3333333333333333333333333333333333333333
@@author-date 2026-01-02T13:00:00+01:00
@@commit-date 2026-01-02T13:00:00+01:00
@@subject Merge the side part
@@body
@@end-body
@@commit 5555555555555555555555555555555555555555
@@parents 4444444444444444444444444444444444444444
@@author-date 2026-01-03T09:00:00+01:00
@@commit-date 2026-01-03T09:00:00+01:00
@@subject Wire the switch
@@body
Plan-Step: T-4
@@end-body

M\tsrc/lamp.txt
@@commit 6666666666666666666666666666666666666666
@@parents 5555555555555555555555555555555555555555
@@author-date 2026-01-03T10:00:00+01:00
@@commit-date 2026-01-03T10:30:00+01:00
@@subject Run 2: review fixes
@@body
Two findings fixed.

Plan-Step: REV-1
Plan-Step: T-4, T-99
Co-Authored-By: Someone <someone@example.invalid>
@@end-body

M\tsrc/lamp.txt
A\tsrc/fix.txt
@@commit 7777777777777777777777777777777777777777
@@parents 6666666666666666666666666666666666666666
@@author-date 2026-01-03T11:00:00+01:00
@@commit-date 2026-01-03T11:00:00+01:00
@@subject Tidy up
@@body
@@end-body

M\tsrc/switch name.txt
"""


EDGES_LOG = """# An invented log: a file added, then deleted while another is added (git -M compares their contents),
# and a third one added.
@@commit 1111111111111111111111111111111111111111
@@parents
@@author-date 2026-01-02T10:00:00+01:00
@@commit-date 2026-01-02T10:00:00+01:00
@@subject The lamp
@@body
Plan-Step: T-1
@@end-body

A\tsrc/a.txt
@@commit 2222222222222222222222222222222222222222
@@parents 1111111111111111111111111111111111111111
@@author-date 2026-01-02T11:00:00+01:00
@@commit-date 2026-01-02T11:00:00+01:00
@@subject The lamp, renamed and edited
@@body
Plan-Step: T-2
@@end-body

D\tsrc/a.txt
A\tsrc/b.txt
@@commit 3333333333333333333333333333333333333333
@@parents 2222222222222222222222222222222222222222
@@author-date 2026-01-02T12:00:00+01:00
@@commit-date 2026-01-02T12:00:00+01:00
@@subject The cord
@@body
Plan-Step: T-3
@@end-body

A\tsrc/c.txt
"""


@requires_git
class Replayed(PlanTestCase):
    """The scratch history and the plan next to it, built once for the module's classes (plantest.shared; the
    tests only read them)."""

    @classmethod
    def setUpClass(cls):
        def build():
            tmp = Path(tempfile.mkdtemp(prefix='plantest-git-'))
            records = replay.parse_log(LOG)
            shas = replay.replay(records, tmp / 'repo')
            shutil.copytree(Path(__file__).parent / 'fixtures' / 'git-link', tmp / 'plan')
            remapped = replay.remap_recorded(tmp / 'plan', shas)
            return tmp, (tmp, records, shas, remapped, tree_bytes(tmp))

        cls.tmp, cls.records, cls.shas, cls.remapped, cls.before = shared('test_git.Replayed', build)
        cls.plan_dir = cls.tmp / 'plan'
        cls.c = {r.sha[0]: cls.shas[r.sha] for r in cls.records}       # '1' -> the replayed c1, ...
        cls.c['0'] = cls.shas['0' * 40]

    def git_layer(self, top=None):
        return V1.Git(str(top or self.tmp / 'repo'), environ=clean_env())

    def log_json(self, *args):
        res = self.plan(self.plan_dir, '--json', 'log', *args)
        self.assertEqual(res.code, 0, res.text)
        return envelope(res, 'log')['data']

    def labels(self):
        """{sha: '<cN>'} for the goldens, full shas before their short forms (the replayed shas depend on git's
        object format)."""
        out = {sha: f'<c{k}>' for k, sha in sorted(self.c.items())}
        out.update({sha[:7]: f'<c{k}>' for k, sha in sorted(self.c.items())})
        return out


class ReplayHelper(Replayed):
    def test_every_record_maps_to_a_replayed_commit_with_its_parents_subject_body_and_dates(self):
        self.assertEqual(self.remapped, 4, 'T-0, T-1, T-2 and T-3 record a commit')
        self.assertEqual(len(self.shas), 8)
        got = {c.sha: c for c in self.git_layer().log([self.c['7']])}
        self.assertEqual(len(got), 8, 'the seven records and the base')
        for r in self.records:
            c = got[self.shas[r.sha]]
            self.assertEqual(c.parents, tuple(self.shas[p] for p in r.parents), r.subject)
            self.assertEqual((c.author_date, c.commit_date, c.subject), (r.author_date, r.commit_date, r.subject))
            body = git(self.tmp / 'repo', 'log', '-1', '--format=%b', self.shas[r.sha])
            self.assertEqual(body.rstrip('\n'), '\n'.join(r.body).rstrip('\n'), r.subject)

    def test_every_commit_has_the_logs_paths_and_change_kinds_renames_included(self):
        changes = self.git_layer().changes([self.shas[r.sha] for r in self.records])
        for r in self.records:
            want = sorted((kind, path, old) for kind, path, old in r.changes)
            self.assertEqual(sorted(changes[self.shas[r.sha]]), want, r.subject)
        self.assertIn(V1.Change('R', 'src/switch name.txt', 'src/base.txt'), changes[self.c['2']])
        self.assertEqual(changes[self.c['4']], [], 'a merge has no changes of its own, as in git log')

    def test_the_replay_writes_only_its_repository(self):
        self.assertEqual(tree_bytes(self.tmp), self.before)
        self.assertEqual(sorted(p.name for p in self.tmp.iterdir()), ['plan', 'repo'])


class GitLayer(Replayed):
    def test_resolve_reads_many_revisions_in_one_call(self):
        g = self.git_layer()
        got = g.resolve(['main', self.c['3'][:7], 'HEAD~1', 'nothing-here', 'a b', '-x', self.c['6']])
        self.assertEqual(got, {'main': self.c['7'], self.c['3'][:7]: self.c['3'], 'HEAD~1': self.c['6'],
                               'nothing-here': None, 'a b': None, '-x': None, self.c['6']: self.c['6']})

    def test_log_reads_trailers_parents_dates_and_subjects(self):
        commits = self.git_layer().log([self.c['7']], [self.c['4']])
        self.assertEqual([c.sha for c in commits], [self.c['5'], self.c['6'], self.c['7']])
        fix = commits[1]
        self.assertEqual(fix.trailers, ('REV-1', 'T-4', 'T-99'))
        self.assertEqual((fix.author_date, fix.commit_date), ('2026-01-03T10:00:00+01:00', '2026-01-03T10:30:00+01:00'))
        self.assertEqual(commits[2].trailers, ())
        merge = self.git_layer().log([self.c['4']], [self.c['1']])
        self.assertEqual([c.sha for c in merge][-1], self.c['4'])
        self.assertEqual(merge[-1].parents, (self.c['2'], self.c['3']))

    def test_is_ancestor(self):
        g = self.git_layer()
        self.assertTrue(g.is_ancestor(self.c['1'], self.c['7']))
        self.assertTrue(g.is_ancestor(self.c['3'], self.c['4']))
        self.assertFalse(g.is_ancestor(self.c['3'], self.c['2']))
        with self.assertRaises(ValueError):
            g.is_ancestor('--help', self.c['2'])

    def test_variables_that_redirect_git_are_left_out(self):
        other = self.tempdir() / 'other'
        make_repo(other, {'x.txt': 'x\n'}, 'Another repository\n')
        res = self.plan(self.plan_dir, 'log', '--range', f'{self.c["4"]}..{self.c["5"]}',
                        env={'GIT_DIR': str(other / '.git'), 'GIT_WORK_TREE': str(other),
                             'GIT_INDEX_FILE': str(other / '.git' / 'index')})
        self.assertEqual(res.code, 0, res.text)
        self.assertIn('Wire the switch', res.out)
        env = V1.Git(str(self.tmp / 'repo'), environ=clean_env({'GIT_DIR': '/x', 'GIT_NAMESPACE': 'n',
                                                                 'GIT_OPTIONAL_LOCKS': '1'})).env
        self.assertNotIn('GIT_DIR', env)
        self.assertNotIn('GIT_NAMESPACE', env)
        self.assertEqual((env['GIT_OPTIONAL_LOCKS'], env['GIT_TERMINAL_PROMPT'], env['GIT_NO_REPLACE_OBJECTS']),
                         ('0', '0', '1'))


class Log(Replayed):
    def test_plain_log_lists_the_plans_commits_up_to_the_tip_with_their_steps(self):
        res = self.plan(self.plan_dir, 'log')
        self.assertEqual(res.code, 0, res.text)
        self.assertEqual(res.err, '')
        lines = res.out.splitlines()
        short = {k: v[:7] for k, v in self.c.items()}
        self.assertEqual(lines, [
            f'{short["0"]}  2026-01-02 10:00  T-0 (recorded)  The base of the replayed log',
            f'{short["1"]}  2026-01-02 10:05  T-1  Lamp: the round body',
            *sorted([f'{short["2"]}  2026-01-02 11:00  T-2 (recorded)  Switch: the base becomes the switch',
                     f'{short["3"]}  2026-01-02 12:00  T-3  Side part'],
                    key=lambda line: lines.index(line) if line in lines else -1),
            f'{short["4"]}  2026-01-02 13:00  no step  Merge the side part',
            f'{short["5"]}  2026-01-03 09:00  T-4  Wire the switch',
            f'{short["6"]}  2026-01-03 10:30  REV-1, T-4, T-99 (not in the plan)  Run 2: review fixes',
            f'{short["7"]}  2026-01-03 11:00  no step  Tidy up',
            '8 commits: 4 with a trailer, 2 by a recorded commit, 2 naming no step'])
        quiet = self.plan(self.plan_dir, 'log', '--quiet')
        self.assertEqual(quiet.out.splitlines(), lines[:-1])

    def test_goldens(self):
        for args, name in ((('log',), 'log.txt'), (('--json', 'log'), 'log.json'),
                           (('log', '--run', '2'), 'log-run2.txt'), (('--json', 'log', '--run', '1'), 'log-run1.json')):
            with self.subTest(args=args):
                res = self.plan(self.plan_dir, *args)
                self.assertEqual((res.code, res.err), (0, ''), res.text)
                if '--json' in args:
                    envelope(res, 'log')
                self.assertGolden(f'git-link/{name}', res.out, replace=self.labels())

    def test_every_commit_belongs_to_exactly_one_run(self):
        """Run 1 goes from the plan's first commit to its last step commit; run 2, the newest run with step commits,
        from there to the branch's tip: the merge between the runs (c4) and the commit after run 2's last step (c7),
        which name no step, belong to run 2, so its gate sees them (the run 2 review's GIT-2)."""
        one = self.log_json('--run', '1')
        self.assertEqual(one['run'], 1)
        self.assertEqual({c['sha'] for c in one['commits']}, {self.c[k] for k in '0123'},
                         'the merge after the run is not its commit')
        self.assertEqual(one['commits'][0]['sha'], self.c['0'])
        two = self.log_json('--run', '2')
        self.assertEqual([c['sha'] for c in two['commits']], [self.c[k] for k in '4567'])
        self.assertEqual(two['commits'][2]['steps'], [
            {'id': 'REV-1', 'via': 'trailer', 'known': True}, {'id': 'T-4', 'via': 'trailer', 'known': True},
            {'id': 'T-99', 'via': 'trailer', 'known': False}])
        plain = self.log_json()
        self.assertEqual(sorted(c['sha'] for c in plain['commits']),
                         sorted(c['sha'] for c in one['commits'] + two['commits']))

    def test_a_range_lists_what_b_reaches_and_a_does_not(self):
        data = self.log_json('--range', f'{self.c["1"][:9]}..{self.c["4"]}')
        self.assertEqual(data['range'], f'{self.c["1"][:9]}..{self.c["4"]}')
        self.assertEqual(sorted(c['sha'] for c in data['commits']), sorted([self.c['2'], self.c['3'], self.c['4']]))
        merge = data['commits'][-1]
        self.assertEqual(list(merge), ['sha', 'parents', 'author_date', 'commit_date', 'subject', 'steps'])
        self.assertEqual((merge['sha'], merge['parents'], merge['steps']),
                         (self.c['4'], [self.c['2'], self.c['3']], []))
        by_sha = {c['sha']: c['steps'] for c in data['commits']}
        self.assertEqual(by_sha[self.c['2']], [{'id': 'T-2', 'via': 'recorded', 'known': True}])
        self.assertEqual(by_sha[self.c['3']], [{'id': 'T-3', 'via': 'trailer', 'known': True}],
                         'a trailer wins over the recorded commit')
        self.assertEqual(self.log_json('--range', 'main..main')['commits'], [])

    def test_usage_errors_exit_2_with_one_line(self):
        for args in (['--range', 'main'], ['--range', '..main'], ['--range', 'main...HEAD'], ['--range=-p..main'],
                     ['--range=main..--output=x'], ['--range', 'nothing..main'], ['--range', 'main..a b'],
                     ['--run', '9']):
            with self.subTest(args=args):
                res = self.plan(self.plan_dir, 'log', *args)
                self.assertEqual(res.code, 2, res.text)
                self.assertEqual(res.out, '')
                self.assertEqual(len(res.err.splitlines()), 1, res.err)
        res = self.plan(self.plan_dir, 'log', '--run', '1', '--range', 'a..b')
        self.assertEqual(res.code, 2, res.text)
        self.assertIn('not allowed with argument', res.err)

    def test_log_writes_nothing(self):
        before = tree_bytes(self.tmp)
        for args in ([], ['--run', '1'], ['--json', '--run', '2'], ['--range', 'HEAD~3..HEAD']):
            self.assertEqual(self.plan(self.plan_dir, 'log', *args).code, 0)
        self.assertEqual(tree_bytes(self.tmp), before)


@requires_git
class Repository(PlanTestCase):
    """Which repository the plan's git link reads, and the exit codes when there is none."""

    def setUp(self):
        self.base = self.tempdir()
        make_repo(self.base / 'repo', {'src/lamp.txt': 'lamp\n'}, 'Add the lamp\n\nPlan-Step: T-1\n')

    def plan_at(self, where=None, repo_line=None, *edits):
        """A copy of git-link at <where or a new temporary folder>/plan; repo_line replaces its repo line (default:
        repo = "../repo", which names self.base/repo when where is self.base); edits: (old, new) for plan.toml."""
        plan = self.fixture('git-link', parent=where or self.base, dest_name='plan')
        toml = plan / 'plan.toml'
        text = toml.read_text(encoding='utf-8')
        if repo_line is not None:
            text = text.replace('repo = "../repo"\n', repo_line)
        for old, new in edits:
            text = text.replace(old, new)
        toml.write_text(text, encoding='utf-8')
        return plan

    def test_without_project_repo_the_repository_that_holds_the_plan_is_found(self):
        plan = self.plan_at(self.base / 'repo', '')
        res = self.plan(plan, '--json', 'log')
        self.assertEqual(res.code, 0, res.text)
        self.assertIn('"T-1"', res.out)
        self.assertIn('"Add the lamp"', res.out)

    def test_a_plan_folder_with_its_own_repository_needs_project_repo(self):
        plan = self.plan_at(self.base / 'repo', '')
        git(plan, 'init', '-q', '-b', 'main')
        res = self.plan(plan, 'log')
        self.assertEqual(res.code, 2, res.text)
        self.assertEqual(res.out, '')
        self.assertEqual(len(res.err.splitlines()), 1, res.err)
        self.assertIn('[project] repo is required', res.err)
        (plan / 'plan.toml').write_text((plan / 'plan.toml').read_text(encoding='utf-8').replace(
            '[project]\n', '[project]\nrepo = ".."\n'), encoding='utf-8')
        res = self.plan(plan, 'log')
        self.assertEqual(res.code, 0, res.text)
        self.assertIn('Add the lamp', res.out)

    def test_a_missing_repository_exits_4_and_a_folder_inside_one_exits_2(self):
        (self.base / 'empty').mkdir()
        for line, code, words in (('repo = "../empty"\n', 4, 'no git work tree'),
                                  ('repo = "../nothing"\n', 4, 'no such folder'),
                                  ('repo = "../repo/src"\n', 2, 'not its top folder')):
            with self.subTest(line=line):
                res = self.plan(self.plan_at(self.tempdir(), line.replace('../', f'{self.base}/')), 'log')
                self.assertEqual(res.code, code, res.text)
                self.assertEqual(len(res.err.splitlines()), 1, res.err)
                self.assertIn(words, res.err)

    def test_an_unknown_branch_exits_2(self):
        res = self.plan(self.plan_at(None, None, ('branch = "main"', 'branch = "nope"')), 'log')
        self.assertEqual(res.code, 2, res.text)
        self.assertIn("[project] branch = 'nope'", res.err)

    def test_git_missing_exits_4_in_one_line(self):
        plan = self.plan_at()
        empty = self.tempdir()
        res = self.plan(plan, 'log', env={'PATH': str(empty)})
        self.assertEqual(res.code, 4, res.text)
        self.assertEqual(res.out, '')
        self.assertEqual(res.err, 'plan.py: git not found on PATH (the git link needs git 2.22 or newer)\n')
        self.assertEqual(self.cli(plan, 'log', env={'PATH': str(empty)}).code, 4)

    def test_a_git_call_that_hangs_stops_after_the_timeout_with_exit_4(self):
        plan = self.plan_at()
        fake = self.tempdir()
        (fake / 'git').write_text('#!/bin/sh\nexec /bin/sleep 30\n', encoding='utf-8')
        (fake / 'git').chmod(0o755)
        saved = V1.GIT_TIMEOUT
        V1.GIT_TIMEOUT = 0.1
        try:
            start = time.monotonic()
            res = self.plan(plan, 'log', env={'PATH': str(fake)})
        finally:
            V1.GIT_TIMEOUT = saved
        self.assertLess(time.monotonic() - start, 5)
        self.assertEqual(res.code, 4, res.text)
        self.assertEqual(len(res.err.splitlines()), 1, res.err)
        self.assertIn('took longer than 0.1 s', res.err)

    def test_a_bad_trailer_key_or_branch_is_a_config_error(self):
        for old, new in (('branch = "main"', 'branch = "-x"'), ('branch = "main"', 'branch = "a b"'),
                         ('[project]', '[git]\ntrailer = "Plan Step"\n[project]')):
            with self.subTest(new=new):
                res = self.plan(self.plan_at(self.tempdir(), None, (old, new)), 'check')
                self.assertEqual(res.code, 2, res.text)



def small_plan(dst, repo, branch='main', steps=(('T-1', 'done', ''),), extra=''):
    """A plan of a few build steps in one run at dst, pointed at repo ([project] repo, absolute) and branch; steps:
    (id, status, commit)."""
    dst = Path(dst)
    (dst / 'steps').mkdir(parents=True)
    (dst / 'stages').mkdir()
    (dst / 'plan.toml').write_text(f'[ids]\nstep = [\'T-\\d+\']\n\n[project]\nrepo = {json.dumps(str(repo))}\n'
                                   f'branch = {json.dumps(branch)}\n' + extra, encoding='utf-8')
    (dst / 'stages' / 'S1.toml').write_text('[[stage]]\nid = "S1"\ntitle = "One"\n\n[[run]]\nid = 1\nstage = "S1"\n'
                                            f'title = "All"\nsteps = {json.dumps([s[0] for s in steps])}\n',
                                            encoding='utf-8')
    for sid, status, commit in steps:
        (dst / 'steps' / f'{sid}.md').write_text(
            f'+++\nid = "{sid}"\ntitle = "{sid}"\nstage = "S1"\nrun = 1\nkind = "build"\nstatus = "{status}"\n'
            f'commit = "{commit}"\nhours = [1.0, 2.0]\ndepends_on = []\nneeds = []\ndecisions = []\n'
            f'may_change = ["src/**"]\ntests = []\nstop_rules = []\n+++\n{sid}.\n', encoding='utf-8')
    return dst


def git_version():
    out = subprocess.run(['git', '--version'], capture_output=True, text=True, env=clean_env()).stdout
    m = re.search(r'(\d+)\.(\d+)', out)
    return (int(m.group(1)), int(m.group(2))) if m else (0, 0)


@requires_git
class RepositoryEdges(PlanTestCase):
    """The repositories the run 2 review found wrong verdicts in: a shallow clone (GIT-4), a detached HEAD without
    [project] branch (GIT-6), an abbreviation two commits start (GIT-7), [project] repo in another letter case
    (GIT-9), a repository without a commit (GIT-12), the repository's fsmonitor (SAF-4) and a partial clone that
    would fetch what it lacks (SAF-8). One source repository for the class: c1 adds src/a.txt (T-1), c2 deletes it
    and adds src/b.txt (T-2: diff-tree -M reads both to look for a rename), c3 adds src/c.txt (T-3)."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix='plantest-edges-'))
        cls.src = cls.tmp / 'repo'
        records = replay.parse_log(EDGES_LOG)
        shas = replay.replay(records, cls.src, checkout=True)
        cls.c = [shas[r.sha] for r in records]
        git(cls.src, 'config', 'uploadpack.allowFilter', 'true')

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_a_shallow_clone_stops_the_commands_that_read_its_history(self):
        shallow = self.tempdir() / 'shallow'
        git(self.tmp, 'clone', '-q', '--depth', '1', f'file://{self.src}', shallow)
        plan = small_plan(self.tempdir() / 'plan', shallow, steps=(('T-1', 'done', self.c[0][:7]),))
        for args in (('log',), ('verify', '--run', '1'), ('check', '--git'), ('times', '--source', 'git')):
            with self.subTest(args=args):
                res = self.plan(plan, *args)
                self.assertEqual((res.code, res.out), (4, ''), res.text)
                self.assertIn('is a shallow clone', res.err)
                self.assertNotIn('V-SHA', res.err)

    def test_a_detached_head_without_a_branch_says_so(self):
        work = self.tempdir() / 'work'
        git(self.tmp, 'clone', '-q', str(self.src), work)
        git(work, 'checkout', '-q', '--detach', 'HEAD~1')
        plan = small_plan(self.tempdir() / 'plan', work, branch='')
        res = self.plan(plan, 'log')
        self.assertEqual(res.code, 0, res.text)
        self.assertEqual(res.err, f'plan.py: HEAD is detached at {self.c[1][:7]} in {work.resolve()}: the integration '
                                  f'branch is that commit; set [project] branch to check against a branch\n')
        self.assertEqual(self.plan(small_plan(self.tempdir() / 'plan', work, branch='main'), 'log').err, '')

    def test_an_abbreviation_two_commits_start_is_ambiguous(self):
        tree = git(self.src, 'rev-parse', 'HEAD^{tree}').strip()
        seen = {}
        for i in range(1_000_000):     # two commit objects whose shas share 7 hex digits (about 20,000 tries)
            body = (f'tree {tree}\nparent {self.c[2]}\nauthor A <a@example.invalid> 1767261600 +0100\ncommitter A '
                    f'<a@example.invalid> 1767261600 +0100\n\nTry {i}\n').encode()
            sha = hashlib.sha1(b'commit %d\0' % len(body) + body).hexdigest()
            if sha[:7] in seen:
                break
            seen[sha[:7]] = body
        for b in (seen[sha[:7]], body):
            subprocess.run(['git', 'hash-object', '-t', 'commit', '-w', '--stdin'], input=b, cwd=self.src,
                           env=clean_env(), check=True, capture_output=True)
        plan = small_plan(self.tempdir() / 'plan', self.src, steps=(('T-1', 'done', sha[:7]), ('T-2', 'open', '')))
        res = self.plan(plan, 'verify', 'T-1')
        self.assertEqual(res.code, 1, res.text)
        self.assertIn(f'V-SHA T-1 records {sha[:7]}, which is ambiguous in ', res.out)
        before = tree_bytes(plan)
        res = self.plan(plan, 'done', 'T-2', sha[:7])
        self.assertEqual((res.code, tree_bytes(plan) == before), (3, True), res.text)
        self.assertIn(f'V-SHA {sha[:7]} is ambiguous in ', res.err)

    @unittest.skipUnless(os.path.isdir(str(Path(tempfile.gettempdir()).resolve()).swapcase()),
                         'a file system that tells letter cases apart')
    def test_repo_in_another_letter_case_names_the_same_top_folder(self):
        plan = small_plan(self.tempdir() / 'plan', self.src.parent / self.src.name.upper())
        res = self.plan(plan, 'log')
        self.assertEqual((res.code, res.err), (0, ''), res.text)

    def test_a_repository_without_a_commit_exits_4_either_way(self):
        unborn = self.tempdir() / 'unborn'
        git(self.tmp, 'init', '-q', '-b', 'main', unborn)
        for branch in ('main', ''):
            with self.subTest(branch=branch):
                res = self.plan(small_plan(self.tempdir() / 'plan', unborn, branch=branch), 'log')
                self.assertEqual((res.code, res.out), (4, ''), res.text)
                self.assertIn('no commit yet on main in ', res.err)

    def test_the_repositorys_fsmonitor_never_runs(self):
        work = self.tempdir() / 'work'
        git(self.tmp, 'clone', '-q', str(self.src), work)
        mark = self.tempdir() / 'ran'
        (work / '.git' / 'fsm.sh').write_text(f'#!/bin/sh\necho ran >> "{mark}"\nexit 1\n', encoding='utf-8')
        (work / '.git' / 'fsm.sh').chmod(0o755)
        git(work, 'config', 'core.fsmonitor', str(work / '.git' / 'fsm.sh'))
        plan = small_plan(self.tempdir() / 'plan', work, steps=(('T-1', 'done', self.c[0][:7]), ('T-2', 'open', '')))
        for args in (('verify', 'T-1'), ('verify', '--run', '1'), ('verify', '--range', f'{self.c[0]}..main'),
                     ('done', 'T-2', self.c[1][:7])):
            with self.subTest(args=args):
                self.assertIn(self.plan(plan, *args).code, (0, 1))
        self.assertFalse(mark.exists(), 'the fsmonitor ran')
        self.assertEqual([p.name for p in (work / '.git').iterdir() if p.name.startswith('fsmonitor')], [])

    @unittest.skipIf(git_version() < (2, 44), 'GIT_NO_LAZY_FETCH needs git 2.44')
    def test_a_partial_clone_never_fetches(self):
        clone = self.tempdir() / 'partial'
        git(self.tmp, 'clone', '-q', '--filter=blob:none', '--no-local', '--no-checkout', f'file://{self.src}', clone)
        packs = sorted(p.name for p in (clone / '.git' / 'objects' / 'pack').iterdir())
        plan = small_plan(self.tempdir() / 'plan', clone)
        res = self.plan(plan, 'verify', '--range', f'{self.c[0]}..{self.c[1]}')
        self.assertEqual((res.code, res.out), (4, ''), res.text)
        self.assertIn('promisor', res.err)
        self.assertEqual(sorted(p.name for p in (clone / '.git' / 'objects' / 'pack').iterdir()), packs)


@requires_git
class Leftovers(PlanTestCase):
    """The leftover check (git status with GIT_OPTIONAL_LOCKS=0) never rewrites .git/index, also when the index's
    stat data is stale, which makes a plain `git status` refresh and rewrite it."""

    def stale_repo(self):
        repo = self.tempdir() / 'repo'
        make_repo(repo, {'src/a.txt': 'a\n', 'src/b.txt': 'b\n'}, 'Two files\n')
        past = time.time() - 3600
        os.utime(repo / '.git' / 'index', (past, past))
        for name in ('a.txt', 'b.txt'):
            os.utime(repo / 'src' / name, (past + 60, past + 60))       # stat data differs from the index's
        (repo / 'src' / 'b.txt').write_text('b changed\n', encoding='utf-8')
        (repo / 'new.txt').write_text('new\n', encoding='utf-8')
        return repo

    @staticmethod
    def index_state(repo):
        st = (repo / '.git' / 'index').stat()
        return (repo / '.git' / 'index').read_bytes(), st.st_mtime_ns

    def test_the_leftover_check_leaves_the_index_untouched(self):
        repo = self.stale_repo()
        before = self.index_state(repo)
        got = V1.Git(str(repo), environ=clean_env()).leftovers()
        self.assertEqual(self.index_state(repo), before)
        self.assertEqual(sorted(got), [(' M', 'src/b.txt', ''), ('??', 'new.txt', '')])

    def test_a_plain_git_status_would_rewrite_it(self):
        """The control: the same repository, a plain `git status` (optional locks on) rewrites the index."""
        repo = self.stale_repo()
        before = self.index_state(repo)
        subprocess.run(['git', 'status', '--porcelain'], cwd=repo, env=clean_env(), capture_output=True, check=True)
        self.assertNotEqual(self.index_state(repo), before)
