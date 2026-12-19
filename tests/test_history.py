"""The plan history (PT-13, PF3 = nested-git): snapshot commits the plan's files into a git repository of the plan's
own (<plan>/.git), staged by explicit path; snapshot --init-repo starts it; diff [A] [B] and diff --run N (the run's
span from events.jsonl). Every git call passes --git-dir and --work-tree, so an outer repository (the project's) is
never read or written: a plan folder without .git inside an outer repository with a staged change exits 4 and leaves
the outer index as it was. And the folder copies of vcs = "none" (the run 1 review's SAF-9): links are copied as
links, never followed out of the plan folder, and a .history that is a link is refused.

Every test works on temporary copies of the fixture 'times' (its events.jsonl gives run 2 a span from 08:15:30 to
09:55:59 and run 3 a start at 10:40 without a done event) or 'd9' (vcs = "none"); git runs through plantest's clean
environment (a fixed author), and PLAN_TEST_NOW stamps the snapshots."""
import os
import shutil
import tempfile
import unittest
from pathlib import Path

import test_output
from plantest import FIXTURES, PlanTestCase, call_plan, git, make_repo, requires_git, tree_bytes

NESTED = '\n[history]\nvcs = "nested-git"\ntrack = ["notes/**"]\n'
AT = {k: {'PLAN_TEST_NOW': f'2026-03-03T{k}:00+01:00'} for k in ('08:00', '08:30', '10:00', '10:50', '11:00')}


def nested(plan):
    """A plan copy whose plan.toml keeps its history as a nested git repository."""
    with open(plan / 'plan.toml', 'a', encoding='utf-8') as f:
        f.write(NESTED)
    return plan


def committed(plan, rev='HEAD'):
    """The paths of a snapshot commit of the plan repository."""
    return git(plan, '--git-dir', plan / '.git', '--work-tree', plan, 'ls-tree', '-r', '--name-only', rev).split()


def index_state(repo):
    """An outer repository's index: its bytes and its time stamp."""
    index = Path(repo) / '.git' / 'index'
    return index.read_bytes(), index.stat().st_mtime_ns


@requires_git
class NestedGit(PlanTestCase):

    def outer(self):
        """An outer repository with a staged change, and the 'times' plan copied into it (without a .git)."""
        root = self.tempdir() / 'outer'
        make_repo(root, {'src/a.txt': 'a\n'}, 'The outer start\n')
        (root / 'src' / 'a.txt').write_text('a, changed\n', encoding='utf-8')
        git(root, 'add', '--', 'src/a.txt')
        return root, nested(self.fixture('times', parent=root, dest_name='plan'))

    def test_inside_an_outer_repository(self):
        """Without a .git of its own: exit 4 in one line and the outer index as it was (its bytes, its time stamp,
        what it stages); then --init-repo starts the plan's own repository, and the outer one stays as it was."""
        root, plan = self.outer()
        before, head = index_state(root), git(root, 'rev-parse', 'HEAD')
        files = tree_bytes(plan)
        res = self.plan(plan, 'snapshot', 'before')
        self.assertEqual((res.code, res.out), (4, ''), res.text)
        self.assertRegex(res.err, r'\Aplan\.py: snapshot before: the plan folder \S+ has no \.git: '
                                  r'.*--init-repo.*\n\Z')
        for args in (('diff',), ('diff', '--run', '2'), ('--json', 'diff')):
            with self.subTest(args=args):
                res = self.plan(plan, *args)
                self.assertEqual((res.code, res.out), (4, ''), res.text)
                self.assertEqual(len(res.err.splitlines()), 1, res.err)
        self.assertEqual(index_state(root), before)
        self.assertEqual(tree_bytes(plan), files)               # no .git, no .gitignore
        res = self.plan(plan, 'snapshot', '--init-repo', 'the start', env=AT['08:00'])
        self.assertEqual((res.code, res.err), (0, ''), res.text)
        self.assertRegex(res.out, r'\Asnapshot the start: [0-9a-f]{12}, 18 files\n\Z')
        self.assertEqual((plan / '.gitignore').read_text(encoding='utf-8'), '.history/\n.DS_Store\n')
        self.assertTrue((plan / '.git').is_dir())
        paths = committed(plan)
        self.assertEqual(len(paths), 18, paths)
        self.assertTrue({'.gitignore', 'plan.toml', 'done.toml', 'events.jsonl', 'stages/S1.toml',
                         'stages/order.toml', 'steps/T-3.md'} <= set(paths), paths)
        log = git(plan, '--git-dir', plan / '.git', 'log', '--format=%cI %aI %s')
        self.assertEqual(log, '2026-03-03T08:00:00+01:00 2026-03-03T08:00:00+01:00 the start\n')
        self.assertEqual(index_state(root), before)              # the outer repository is untouched
        again = self.plan(plan, 'snapshot', 'again', env=AT['08:30'])
        self.assertEqual(again.code, 0, again.text)
        self.assertRegex(again.out, r'\Asnapshot again: nothing changed since [0-9a-f]{12}; no commit\n\Z')
        self.assertEqual(len(git(plan, '--git-dir', plan / '.git', 'log', '--format=%H').split()), 1)
        res = self.plan(plan, 'snapshot', '--init-repo', 'twice')
        self.assertEqual((res.code, res.out), (3, ''), res.text)
        self.assertIn('has a .git already', res.err)
        self.assertEqual(index_state(root), before)
        self.assertEqual(git(root, 'diff', '--cached', '--name-status'), 'M\tsrc/a.txt\n')   # still staged
        self.assertEqual(git(root, 'rev-parse', 'HEAD'), head)

    def test_a_snapshot_stages_explicit_paths_only(self):
        plan = self.snapshots()
        (plan / 'notes').mkdir()
        (plan / 'notes' / 'a.md').write_text('tracked by [history] track\n', encoding='utf-8')
        stray = {'scratch.txt': 'not a plan file\n', 'steps/.T-3.md.0123456789ab.tmp': 'a crash leftover\n',
                 'steps/T-3.txt': 'no step file\n', '.DS_Store': 'x', '.history/old/plan.toml': 'old\n',
                 'stages/notes.md': 'no stage file\n'}
        for rel, text in stray.items():
            (plan / rel).parent.mkdir(parents=True, exist_ok=True)
            (plan / rel).write_text(text, encoding='utf-8')
        (plan / 'steps' / 'T-9.md').unlink()
        with open(plan / 'steps' / 'T-3.md', 'a', encoding='utf-8') as f:
            f.write('More text.\n')
        res = self.plan(plan, 'snapshot', 'edits', env=AT['11:00'])
        self.assertEqual(res.code, 0, res.text)
        paths = committed(plan)
        self.assertIn('notes/a.md', paths)
        self.assertNotIn('steps/T-9.md', paths)                  # a deleted step file is recorded as deleted
        for rel in stray:
            self.assertNotIn(rel, paths)
        names = git(plan, '--git-dir', plan / '.git', 'diff', '--name-status', 'HEAD~1', 'HEAD')
        self.assertEqual(sorted(names.splitlines()), ['A\tnotes/a.md', 'D\tsteps/T-9.md', 'M\tsteps/T-3.md'])
        untracked = git(plan, '--git-dir', plan / '.git', '--work-tree', plan, 'status', '--porcelain')
        self.assertNotIn('.history', untracked)                  # the .gitignore keeps the old copies out

    @classmethod
    def setUpClass(cls):
        """'times' with four snapshots, built once for the class: 08:00 (before run 2), 08:30 (inside it, after an
        edit of T-3), 10:00 (after it, after edits of T-5 and done.toml), 10:50 (inside run 3, after an edit of
        T-8)."""
        super().setUpClass()
        cls.root = Path(tempfile.mkdtemp(prefix='plantest-history-'))
        plan = cls.shared = nested(Path(shutil.copytree(FIXTURES / 'times', cls.root / 'plan')))
        res = call_plan(plan, 'snapshot', '--init-repo', 'before run 2', env=AT['08:00'])
        if res.code:
            raise AssertionError(res.text)
        for at, label, files in (('08:30', 'T-3 before', ['steps/T-3.md']),
                                 ('10:00', 'after run 2', ['steps/T-5.md', 'done.toml']),
                                 ('10:50', 'T-8 before', ['steps/T-8.md'])):
            for rel in files:                # the later snapshots as plain commits: fewer git calls
                with open(plan / rel, 'a', encoding='utf-8') as f:
                    f.write(f'\n# edited at {at}\n')
            stamp = AT[at]['PLAN_TEST_NOW']
            git(plan, '--git-dir', plan / '.git', '--work-tree', plan, 'commit', '-q', '-m', label, '--', *files,
                env={'GIT_AUTHOR_DATE': stamp, 'GIT_COMMITTER_DATE': stamp})

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.root, ignore_errors=True)
        super().tearDownClass()

    def snapshots(self):
        """A copy of the class's plan with its four snapshots."""
        return Path(shutil.copytree(self.shared, self.tempdir() / 'plan', symlinks=True))

    def test_diff_run_with_events(self):
        plan = self.shared                                       # diff only reads
        shas = git(plan, '--git-dir', plan / '.git', 'log', '--reverse', '--format=%h').split()
        res = self.plan(plan, 'diff', '--run', '2')
        self.assertEqual((res.code, res.err), (0, ''), res.text)
        lines = res.out.splitlines()
        self.assertEqual(lines[0], 'run 2: 2026-03-03T08:15:30+01:00 → 2026-03-03T09:55:59+01:00')
        self.assertRegex(lines[1], rf'^  snapshots in the run: {shas[1]}\w* 2026-03-03T08:30:00\+01:00 T-3 before$')
        self.assertRegex(lines[2], rf'^  from {shas[0]}\w* 2026-03-03T08:00:00\+01:00 before run 2$')
        self.assertRegex(lines[3], rf'^  to   {shas[2]}\w* 2026-03-03T10:00:00\+01:00 after run 2$')
        self.assertEqual(lines[4:], ['T-3          M steps/T-3.md', 'T-5          M steps/T-5.md',
                                     'other files: M done.toml', '2 steps changed, 1 other files'])
        doc = test_output.envelope(self.plan(plan, '--json', 'diff', '--run', '3'), 'diff')
        data = doc['data']
        self.assertEqual((data['span'], data['steps'], data['diff'], data['note']),
                         ({'start': '2026-03-03T10:40:00+01:00', 'end': None}, ['T-8'], None, None))
        self.assertEqual([s['label'] for s in data['snapshots']], ['T-8 before'])
        self.assertEqual((data['from']['label'], data['to']['label']), ('after run 2', 'T-8 before'))
        self.assertEqual(data['files'], [{'path': 'steps/T-8.md', 'change': 'M', 'step': 'T-8'}])
        res = self.plan(plan, 'diff', '--run', '2', '--full')
        self.assertIn('+# edited at 08:30', res.out)
        self.assertIn('+# edited at 10:00', res.out)
        self.assertNotIn('10:50', res.out)
        res = self.plan(plan, 'diff', '--run', '1')                # no event of run 1's steps
        self.assertEqual(res.out, 'run 1: run 1 has no start or done event in events.jsonl\n'
                                  '0 steps changed, 0 other files\n')
        res = self.plan(plan, 'diff', '--run', '9')
        self.assertEqual((res.code, res.out), (2, ''), res.text)

    def test_diff_between_snapshots_and_against_the_files(self):
        plan = self.snapshots()
        res = self.plan(plan, 'diff', 'HEAD~3', 'HEAD~2', '--full')
        self.assertEqual(res.code, 0, res.text)
        self.assertIn('T-3          M steps/T-3.md\n', res.out)
        self.assertIn('+# edited at 08:30', res.out)
        res = self.plan(plan, 'diff')
        self.assertEqual(res.out.splitlines()[1:], ['to   the files now (the ones the plan history tracks)',
                                                    '0 steps changed, 0 other files'])
        with open(plan / 'steps' / 'T-1.md', 'a', encoding='utf-8') as f:
            f.write('Now.\n')
        before = tree_bytes(plan)
        doc = test_output.envelope(self.plan(plan, '--json', 'diff', 'HEAD~1'), 'diff')
        self.assertEqual((doc['data']['steps'], doc['data']['to']), (['T-1', 'T-8'], None))
        self.assertEqual(tree_bytes(plan), before)               # diff is a pure read, the plan's index too
        for args in (('diff', 'nosuch'), ('diff', 'HEAD', '--run', '2')):
            with self.subTest(args=args):
                res = self.plan(plan, *args)
                self.assertEqual((res.code, res.out), (2, ''), res.text)

    def test_a_project_repository_whose_top_is_the_plan_folder_is_no_plan_history(self):
        """The run 2 review's GIT-1: plan.toml at a project repository's top, which also tracks src/app.txt, and the
        user has a change staged there. snapshot exits 4 (without [project] repo) or 2 (repo = ".") and writes
        nothing: the index (bytes and time stamp), HEAD, the refs and the staged change stay; so does diff."""
        proj = nested(self.fixture('times', dest_name='proj'))
        toml = proj / 'plan.toml'
        toml.write_text(toml.read_text(encoding='utf-8').replace('repo = "../repo"\n', ''), encoding='utf-8')
        make_repo(proj, {'src/app.txt': 'app\n'}, 'Project start\n')
        git(proj, 'add', '--', '.')
        git(proj, 'commit', '-q', '-m', 'The plan at the top')
        (proj / 'src' / 'app.txt').write_text('app, work in progress\n', encoding='utf-8')
        git(proj, 'add', '--', 'src/app.txt')
        with open(proj / 'steps' / 'T-3.md', 'a', encoding='utf-8') as f:
            f.write('An edit.\n')

        def state():
            refs = {p.relative_to(proj).as_posix(): p.read_bytes() for p in (proj / '.git').rglob('*')
                    if p.is_file() and p.parts[-2] != 'objects' and 'objects' not in p.parts}
            return index_state(proj), refs, git(proj, 'diff', '--cached', '--name-status')

        before = state()
        for repo_line, code, words in ((None, 4, 'tracks files that are not the plan\'s (src/app.txt)'),
                                       ('repo = "."', 2, 'names the plan folder itself')):
            if repo_line:
                toml.write_text(toml.read_text(encoding='utf-8').replace('[project]\n', f'[project]\n{repo_line}\n'),
                                encoding='utf-8')
            for args in (('snapshot', 'before-run-1'), ('diff',), ('snapshot', '--init-repo', 'x')):
                with self.subTest(repo=repo_line, args=args):
                    res = self.plan(proj, *args, env=AT['08:00'])
                    want = 3 if '--init-repo' in args and not repo_line else code
                    self.assertEqual((res.code, res.out), (want, ''), res.text)
                    self.assertEqual(len(res.err.splitlines()), 1, res.err)
                    if want == code:
                        self.assertIn(words, res.err)
            self.assertEqual(state(), before)
        self.assertEqual(self.plan(proj, 'log').code, 2, 'the project\'s git link cannot read the plan\'s history')

    def test_diff_against_the_files_leaves_the_plan_repository_as_it_was(self):
        """The run 2 review's SAF-5: in a copy every stat entry of the plan repository's index is stale, and a plain
        git diff against the work tree would refresh and write the index; plan.py's diff writes nothing."""
        plan = self.snapshots()
        with open(plan / 'steps' / 'T-1.md', 'a', encoding='utf-8') as f:
            f.write('Now.\n')
        before = tree_bytes(plan)
        for args in (('diff',), ('diff', 'HEAD~1'), ('--json', 'diff'), ('diff', '--full')):
            with self.subTest(args=args):
                self.assertEqual(self.plan(plan, *args).code, 0)
                self.assertEqual(tree_bytes(plan), before)

    def test_variables_that_redirect_git_reach_no_plan_repository_call(self):
        """The run 2 review's GIT-10: with GIT_DIR, GIT_WORK_TREE, GIT_INDEX_FILE and GIT_OBJECT_DIRECTORY set to an
        outer repository, and core.worktree and core.hooksPath (a hook that leaves a mark) in the environment's
        configuration, snapshot --init-repo, snapshot, diff and diff --run neither touch the outer repository nor
        run its hook."""
        root, plan = self.outer()
        hooks = self.tempdir()
        mark = hooks / 'ran'
        (hooks / 'post-commit').write_text(f'#!/bin/sh\necho ran >> "{mark}"\n', encoding='utf-8')
        (hooks / 'post-commit').chmod(0o755)
        outer_git = root / '.git'
        env = {'GIT_DIR': str(outer_git), 'GIT_WORK_TREE': str(root), 'GIT_INDEX_FILE': str(outer_git / 'index'),
               'GIT_OBJECT_DIRECTORY': str(outer_git / 'objects'),
               'GIT_CONFIG_PARAMETERS': f"'core.worktree'='{root}'", 'GIT_CONFIG_COUNT': '1',
               'GIT_CONFIG_KEY_0': 'core.hooksPath', 'GIT_CONFIG_VALUE_0': str(hooks)}
        before = {p.relative_to(root).as_posix(): (p.read_bytes(), p.stat().st_mtime_ns)
                  for p in outer_git.rglob('*') if p.is_file()}
        for args, now in ((('snapshot', '--init-repo', 'start'), '08:00'), (('snapshot', 'two'), '08:30'),
                          (('diff',), '10:00'), (('diff', '--run', '2', '--full'), '10:00')):
            with open(plan / 'steps' / 'T-3.md', 'a', encoding='utf-8') as f:
                f.write(f'At {now}.\n')
            with self.subTest(args=args):
                res = self.plan(plan, *args, env=dict(AT[now], **env))
                self.assertEqual((res.code, res.err), (0, ''), res.text)
        after = {p.relative_to(root).as_posix(): (p.read_bytes(), p.stat().st_mtime_ns)
                 for p in outer_git.rglob('*') if p.is_file()}
        self.assertEqual(after, before)
        self.assertFalse(mark.exists(), 'a hook ran')
        self.assertEqual(len(git(plan, '--git-dir', plan / '.git', 'log', '--format=%H').split()), 2)

    def test_a_missing_identity_exits_4_in_one_line(self):
        plan = nested(self.fixture('times'))
        nobody = {'GIT_AUTHOR_NAME': '', 'GIT_AUTHOR_EMAIL': '', 'GIT_COMMITTER_NAME': '', 'GIT_COMMITTER_EMAIL': '',
                  'EMAIL': '', 'GIT_CONFIG_COUNT': '1', 'GIT_CONFIG_KEY_0': 'user.useConfigOnly',
                  'GIT_CONFIG_VALUE_0': 'true'}
        res = self.plan(plan, 'snapshot', '--init-repo', 'start', env=nobody)
        self.assertEqual((res.code, res.out), (4, ''), res.text)
        self.assertEqual(len(res.err.splitlines()), 1, res.err)
        self.assertIn('git has no identity for the commit', res.err)

    def test_a_git_file_or_link_is_no_plan_repository(self):
        """A .git file (a link to another repository's git folder, as a worktree or a submodule has) or a .git
        link: exit 4 before any git call, so nothing reaches the other repository."""
        plan = nested(self.fixture('times'))
        other = self.tempdir()
        (plan / '.git').write_text(f'gitdir: {other / "repo.git"}\n', encoding='utf-8')
        for args in (('snapshot', 'probe'), ('diff',)):
            res = self.plan(plan, *args)
            self.assertEqual((res.code, res.out), (4, ''), res.text)
            self.assertIn('is a link or a file', res.err)
        (plan / '.git').unlink()
        (plan / '.git').symlink_to(other, target_is_directory=True)
        res = self.plan(plan, 'snapshot', 'probe')
        self.assertEqual((res.code, res.out), (4, ''), res.text)
        self.assertEqual(os.listdir(other), [])

    def test_vcs_none_has_no_diff_and_project_git_is_not_built(self):
        plan = self.fixture('d9')
        res = self.plan(plan, 'diff')
        self.assertEqual((res.code, res.out), (2, ''), res.text)
        self.assertIn('diff needs [history] vcs = "nested-git"', res.err)
        res = self.plan(plan, 'snapshot', '--init-repo', 'x')
        self.assertEqual((res.code, res.out), (2, ''), res.text)
        text = (plan / 'plan.toml').read_text(encoding='utf-8').replace('vcs = "none"', 'vcs = "project-git"')
        (plan / 'plan.toml').write_text(text, encoding='utf-8')
        res = self.plan(plan, 'snapshot', 'x')
        self.assertEqual((res.code, res.out), (2, ''), res.text)
        self.assertIn('[history] vcs must be one of nested-git, none', res.err)
        self.assertFalse((plan / '.history').exists())


@unittest.skipIf(os.name == 'nt', 'symbolic links')
class CopiesStayInThePlanFolder(PlanTestCase):
    """vcs = "none" (fixture d9): the run 1 review's SAF-9."""

    def test_links_are_copied_as_links(self):
        plan = self.fixture('d9')
        outside = self.tempdir()
        (outside / 'secret.md').write_text('outside the plan\n', encoding='utf-8')
        (plan / 'out').symlink_to(outside, target_is_directory=True)
        (plan / 'loop').symlink_to('.', target_is_directory=True)
        (plan / 'steps' / 'link.md').symlink_to(outside / 'secret.md')
        before = tree_bytes(outside)
        res = self.plan(plan, 'snapshot', 'links')
        self.assertEqual((res.code, res.err), (0, ''), res.text)
        dst = Path(res.out.strip())
        self.assertEqual(dst.parent, plan / '.history')
        for name, target in (('out', str(outside)), ('loop', '.'), ('steps/link.md', str(outside / 'secret.md'))):
            self.assertTrue((dst / name).is_symlink(), name)
            self.assertEqual(os.readlink(dst / name), target)
        self.assertEqual(tree_bytes(outside), before)
        self.assertEqual(sorted(os.listdir(outside)), ['secret.md'])

    def test_a_history_link_is_refused(self):
        plan = self.fixture('d9')
        outside = self.tempdir()
        (plan / '.history').symlink_to(outside, target_is_directory=True)
        res = self.plan(plan, 'snapshot', 'probe')
        self.assertEqual((res.code, res.out), (3, ''), res.text)
        self.assertEqual(len(res.err.splitlines()), 1, res.err)
        self.assertIn('never written outside the plan folder', res.err)
        self.assertEqual(os.listdir(outside), [])


if __name__ == '__main__':
    unittest.main()
