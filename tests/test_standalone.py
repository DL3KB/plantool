"""Standalone use (PT-15): the version and the release (--version, CHANGELOG.md), init, doctor, and the examples.

init writes a new plan folder that check finds clean; doctor checks Python, git, the plan folder and plan.toml, the
running plan.py against the version and sha256 plan.toml pins, the project repository and the plan history, one line
per check, and reports what is missing as its finding (exit 1), never as exit 4."""
import hashlib
import json
import os
import re
import shutil
import tomllib
from pathlib import Path

from plantest import (PLAN_PY, ROOT, PlanTestCase, call_plan, counts, git, load_module, make_repo, requires_git,
                      run_many, run_plan, tree_bytes)
from test_output import envelope

PLAN = load_module(PLAN_PY)
SHA256 = hashlib.sha256(PLAN_PY.read_bytes()).hexdigest()
INIT_FILES = ['decisions.toml', 'externals.toml', 'plan.toml', 'rules.md', 'stages/order.toml']
ENTRY = re.compile(r'^## (\S+) \((unreleased|\d{4}-\d\d-\d\d)\)$', re.M)
EXAMPLES = ROOT / 'examples'


def doctor_lines(text):
    """{check name: (status, msg)} of doctor's text output, and its summary line."""
    lines = text.splitlines()
    out = {}
    for line in lines[:-1]:
        m = re.match(r'^(ok|warning|problem|skipped) +([^:]+): (.*)$', line)
        assert m, line
        out[m.group(2)] = (m.group(1), m.group(3))
    return out, lines[-1]


class Release(PlanTestCase):
    def test_version_prints_the_constant(self):
        """--version needs no plan folder: it prints 'plan.py <version>' and exits 0 (in process and as a
        process)."""
        self.assertRegex(PLAN.VERSION, r'^\d+\.\d+\.\d+$')
        expected = (0, f'plan.py {PLAN.VERSION}\n', '')
        self.assertEqual(tuple(call_plan(None, '--version', cwd=self.tempdir())), expected)
        self.assertEqual(tuple(call_plan(self.tempdir() / 'nowhere', '--version')), expected)
        self.assertEqual(tuple(run_plan(None, '--version', cwd=self.tempdir())), expected)

    def test_the_changelog_names_this_version_and_its_sha256(self):
        """CHANGELOG.md's top entry is this version; its 'plan.py sha256:' line holds 64 lower-case hex digits; once
        the entry is released (a date instead of 'unreleased'), that is plan.py's sha256, so a change to plan.py after
        a release needs a new entry."""
        text = (ROOT / 'CHANGELOG.md').read_text(encoding='utf-8')
        entries = list(ENTRY.finditer(text))
        self.assertTrue(entries, 'CHANGELOG.md has no "## <version> (<date> or unreleased)" entry')
        top = entries[0]
        self.assertEqual(top.group(1), PLAN.VERSION)
        body = text[top.end():entries[1].start() if len(entries) > 1 else len(text)]
        shas = re.findall(r'^plan\.py sha256: (.*)$', body, re.M)
        self.assertEqual(len(shas), 1, body)
        self.assertRegex(shas[0], r'^[0-9a-f]{64}$')
        if top.group(2) != 'unreleased':
            self.assertEqual(shas[0], SHA256, 'plan.py changed after its release: add a new CHANGELOG entry')
        for e in entries:
            self.assertRegex(e.group(1), r'^\d+\.\d+\.\d+$')


class Init(PlanTestCase):
    def test_init_then_check_is_clean(self):
        """init writes the plan folder (its plan.toml pins this plan.py's version and sha256); check finds 0 errors
        and 0 warnings, also with --strict; ready, run, status and doctor run on it."""
        root = self.tempdir()
        res = call_plan(None, 'init', 'p', cwd=root)
        self.assertEqual(res.code, 0, res.text)
        plan = root / 'p'
        self.assertEqual(sorted(p.relative_to(plan).as_posix() for p in plan.rglob('*') if p.is_file()), INIT_FILES)
        self.assertEqual(sorted(p.name for p in plan.iterdir() if p.is_dir()), ['stages', 'steps'])
        self.assertEqual(list((plan / 'steps').iterdir()), [])
        toml = tomllib.loads((plan / 'plan.toml').read_text(encoding='utf-8'))
        self.assertEqual(toml['tool'], {'version': PLAN.VERSION, 'sha256': SHA256})
        self.assertEqual((toml['ids']['step'], toml['history']['vcs']), ([r'T-\d+'], 'none'))
        self.assertEqual(res.out.splitlines()[0], f'init: a new plan in p{os.sep}: plan.toml (version {PLAN.VERSION}, '
                                                  f'its sha256 pinned), decisions.toml, externals.toml, '
                                                  f'stages/order.toml, steps/, rules.md')
        self.assertIn(' --plan p check (README.md: "Use in a new project")', res.out)
        check = self.plan(plan, 'check')
        self.assertEqual((check.code, counts(check.out)), (0, (0, 0)), check.text)
        self.assertEqual(self.plan(plan, 'check', '--strict').code, 0)
        doc = envelope(self.plan(plan, 'check', '--json'), 'check')
        self.assertEqual((doc['errors'], doc['warnings'], doc['data']['counts']['runs']), ([], [], 1))
        for args, code in ((('ready', '--all'), 0), (('run', '1'), 0), (('status', '--source', 'events'), 0),
                           (('decisions',), 0), (('graph',), 0), (('doctor',), 1)):
            with self.subTest(args=args):
                res = self.plan(plan, *args)
                self.assertEqual(res.code, code, res.text)
                self.assertNoTraceback(res)
        self.assertEqual(self.plan(plan, 'ready').out, 'nothing ready\n')

    def test_the_folder_is_dir_else_plan_else_dot_plan(self):
        """No DIR: the --plan folder, else ./plan in the working folder (the next line then needs no --plan when the
        lookup finds the folder from there)."""
        root = self.tempdir()
        res = call_plan(None, 'init', cwd=root)
        self.assertEqual(res.code, 0, res.text)
        self.assertTrue((root / 'plan' / 'plan.toml').is_file())
        res = call_plan(root / 'other', 'init')
        self.assertEqual(res.code, 0, res.text)
        self.assertTrue((root / 'other' / 'plan.toml').is_file())
        res = call_plan(root / 'unused', 'init', root / 'given' / 'deeper')
        self.assertEqual(res.code, 0, res.text)
        self.assertTrue((root / 'given' / 'deeper' / 'plan.toml').is_file())
        self.assertFalse((root / 'unused').exists())
        res = call_plan(None, 'init', cwd=root / 'given' / 'deeper' / 'steps')
        self.assertEqual(res.code, 0, res.text)
        self.assertIn(' --plan plan check', res.out)

    def test_a_folder_that_is_not_empty_is_refused(self):
        """A folder with anything but .DS_Store in it, or a path that is a file: exit 3, nothing written. A folder
        that holds only .DS_Store (macOS Finder's file) counts as empty, and the file stays."""
        root = self.tempdir()
        full = root / 'full'
        full.mkdir()
        (full / 'notes.txt').write_text('mine\n', encoding='utf-8')
        (root / 'file').write_text('a file\n', encoding='utf-8')
        before = tree_bytes(root)
        for target, msg in ((full, 'the folder is not empty (notes.txt); init writes only into a new or empty '
                                   'folder: name another one; nothing was written'),
                            (root / 'file', 'that is a file, not a folder; nothing was written')):
            with self.subTest(target=target.name):
                res = call_plan(None, 'init', target, cwd=root)
                self.assertEqual((res.code, res.out, res.err), (3, '', f'plan.py: init {target}: {msg}\n'))
        self.assertEqual(tree_bytes(root), before)
        finder = root / 'finder'
        finder.mkdir()
        (finder / '.DS_Store').write_bytes(b'\0\1')
        self.assertEqual(call_plan(None, 'init', finder, '--quiet', cwd=root), (0, '', ''))
        self.assertEqual((finder / '.DS_Store').read_bytes(), b'\0\1')
        self.assertEqual(call_plan(finder, 'check').code, 0)

    def test_init_has_no_json(self):
        """init changes files: --json before it is refused with the read commands' list, after it argparse's usage
        error; exit 2 and nothing written either way."""
        root = self.tempdir()
        res = call_plan(None, '--json', 'init', 'p', cwd=root)
        self.assertEqual((res.code, res.out), (2, ''), res.text)
        self.assertTrue(res.err.startswith('plan.py: init has no --json output'), res.err)
        res = call_plan(None, 'init', 'p', '--json', cwd=root)
        self.assertEqual((res.code, res.out), (2, ''), res.text)
        self.assertIn('unrecognized arguments: --json', res.err)
        self.assertEqual(list(root.iterdir()), [])


@requires_git
class Doctor(PlanTestCase):
    """doctor on new plans: a project repository with the plan folder inside it, the plan history (nested-git), a
    changed copy of plan.py, git missing, a plan that does not load."""

    def project(self):
        """A scratch project repository with one commit and a new plan in its plan/ folder: (repo, plan)."""
        repo = self.tempdir() / 'project'
        make_repo(repo, {'src/app.txt': 'app\n'}, 'The first commit')
        res = call_plan(None, 'init', repo / 'plan', '--quiet', cwd=repo)
        self.assertEqual(res, (0, '', ''))
        return repo, repo / 'plan'

    def test_a_new_plan_in_a_project_is_clean(self):
        repo, plan = self.project()
        res = self.plan(plan, 'doctor')
        self.assertEqual(res.code, 0, res.text)
        lines, summary = doctor_lines(res.out)
        self.assertEqual(list(lines), list(PLAN.DOCTOR_CHECKS))
        self.assertEqual({k: v[0] for k, v in lines.items() if v[0] != 'ok'}, {})
        self.assertEqual(summary, 'doctor: 10 ok, 0 warnings, 0 problems, 0 skipped')
        self.assertEqual(lines['plan.py sha256'][1], f'{SHA256} of {PLAN_PY}, as plan.toml pins it')
        self.assertEqual(lines['plan.py version'][1], f'{PLAN.VERSION}, as plan.toml pins it')
        self.assertTrue(lines['project repository'][1].startswith(f'{repo.resolve()} ([project] repo is empty'),
                        lines['project repository'])
        self.assertIn('integration branch main at ', lines['project repository'][1])
        self.assertEqual(res.err, '')
        doc = envelope(self.plan(plan, 'doctor', '--json'), 'doctor')
        self.assertEqual([c['name'] for c in doc['data']['checks']], list(PLAN.DOCTOR_CHECKS))
        self.assertEqual(doc['data']['tool'], {'version': PLAN.VERSION, 'sha256': SHA256, 'path': str(PLAN_PY)})
        self.assertEqual(doc['data']['counts'], {'ok': 10, 'warning': 0, 'problem': 0, 'skipped': 0})
        self.assertEqual(tuple(call_plan(plan, 'doctor', '--quiet')), (0, res.out[:res.out.rindex('doctor: ')], ''))
        git(repo, 'checkout', '-q', '--detach')
        lines, _ = doctor_lines(self.plan(plan, 'doctor').out)
        self.assertEqual(lines['project repository'][0], 'warning')
        self.assertRegex(lines['project repository'][1],
                         r'integration branch HEAD \(detached\) at [0-9a-f]{7}; HEAD is detached at [0-9a-f]{7} in .*: '
                         r'the integration branch is that commit; set \[project\] branch to check against a branch$')
        toml = plan / 'plan.toml'
        toml.write_text(toml.read_text(encoding='utf-8') + '\n[project]\nbranch = "nope"\n', encoding='utf-8')
        res = self.plan(plan, 'doctor')
        self.assertEqual(res.code, 1, res.text)
        self.assertEqual(doctor_lines(res.out)[0]['project repository'], (
            'problem', f"{repo.resolve()}: [project] branch = 'nope': no such branch or commit in {repo.resolve()}"))

    def test_a_missing_plan_repository_is_a_problem(self):
        """Under nested-git: no .git in the plan folder is a problem (exit 1) that names the fix; after snapshot
        --init-repo the plan history is fine, and doctor notes that the project repository does not ignore the plan
        folder, or tracks a file of it. doctor writes nothing in either repository."""
        repo, plan = self.project()
        toml = plan / 'plan.toml'
        toml.write_text(toml.read_text(encoding='utf-8').replace('vcs = "none"', 'vcs = "nested-git"') +
                        '\n[project]\nrepo = ".."\n', encoding='utf-8')
        before = tree_bytes(repo)
        res = self.plan(plan, 'doctor')
        self.assertEqual(res.code, 1, res.text)
        self.assertEqual(tree_bytes(repo), before)
        lines, summary = doctor_lines(res.out)
        self.assertEqual(lines['plan history'], ('problem', f'none: the plan folder {plan} has no .git: [history] '
                                                            f'vcs = "nested-git" keeps the plan history in a git '
                                                            f'repository of its own there; snapshot --init-repo '
                                                            f'<label> starts it'))
        self.assertEqual(lines['project repository'][0], 'ok')
        self.assertIn('([project] repo = ".."); integration branch main at ', lines['project repository'][1])
        self.assertEqual(lines['plan folder ignored'][0], 'warning')
        self.assertIn('does not ignore the plan folder plan/', lines['plan folder ignored'][1])
        self.assertEqual(summary, 'doctor: 8 ok, 1 warning, 1 problem, 0 skipped')
        doc = envelope(self.plan(plan, 'doctor', '--json'), 'doctor')
        self.assertEqual([(f['code'], f['where']) for f in doc['errors']], [('E-DOCTOR-HISTORY', 'plan.toml')])
        self.assertEqual([f['code'] for f in doc['warnings']], ['W-DOCTOR-IGNORE'])
        self.assertTrue(doc['errors'][0]['msg'].startswith('plan history: none: the plan folder '))
        git(repo, 'add', 'plan/rules.md')         # tracked before the plan folder has a .git (git add skips it then)
        lines, _ = doctor_lines(self.plan(plan, 'doctor').out)
        self.assertEqual(lines['plan folder ignored'][0], 'warning')
        self.assertIn('tracks files of the plan folder plan/: run git rm -r --cached plan there',
                      lines['plan folder ignored'][1])
        git(repo, 'rm', '-q', '--cached', 'plan/rules.md')
        self.assertEqual(self.plan(plan, 'snapshot', '--init-repo', 'start', '--quiet').code, 0)
        lines, _ = doctor_lines(self.plan(plan, 'doctor').out)
        self.assertEqual(lines['plan history'][0], 'ok')
        self.assertRegex(lines['plan history'][1], r'/plan/\.git \(nested-git\): 1 snapshot, the last [0-9a-f]{7} '
                                                   r'start$')
        (repo / '.gitignore').write_text('plan/\n', encoding='utf-8')
        before = tree_bytes(repo)
        res = self.plan(plan, 'doctor')
        self.assertEqual((res.code, doctor_lines(res.out)[1]), (0, 'doctor: 10 ok, 0 warnings, 0 problems, 0 skipped'))
        self.assertEqual(doctor_lines(res.out)[0]['plan folder ignored'],
                         ('ok', f'the project repository {repo.resolve()} ignores plan/'))
        self.assertEqual(tree_bytes(repo), before)

    def test_a_changed_copy_is_a_problem(self):
        """A copy of plan.py with a local edit, run on a plan that pins the original: the sha256 check is a problem
        that says 'local edits or another version' and how to pin the copy; the version stays fine."""
        repo, plan = self.project()
        copy = repo / 'tools' / 'plan.py'
        copy.parent.mkdir()
        copy.write_bytes(PLAN_PY.read_bytes() + b'# a local edit\n')
        changed = hashlib.sha256(copy.read_bytes()).hexdigest()
        text, as_json = run_many([['--plan', plan, 'doctor'], ['--plan', plan, 'doctor', '--json']], tool=copy)
        self.assertEqual(text.code, 1, text.text)
        lines, summary = doctor_lines(text.out)
        self.assertEqual(lines['plan.py sha256'], (
            'problem', f'this plan.py ({copy}) has sha256 {changed}, but plan.toml pins {SHA256}: local edits or '
                       f'another version; put back the plan.py the plan pins (the CHANGELOG.md of plantool lists the '
                       f'sha256 of each release), or pin this one (version = "{PLAN.VERSION}" and sha256 = "{changed}" '
                       f'under [tool])'))
        self.assertEqual(lines['plan.py version'][0], 'ok')
        self.assertEqual(summary, 'doctor: 9 ok, 0 warnings, 1 problem, 0 skipped')
        doc = envelope(as_json, 'doctor')
        self.assertEqual([f['code'] for f in doc['errors']], ['E-DOCTOR-SHA256'])
        self.assertEqual(doc['data']['tool']['sha256'], changed)

    def test_the_pins(self):
        """[tool] version and sha256: none pinned (warnings), another version (a problem that names both versions and
        how to pin this one), a sha256 that is no sha256 (a problem), the sha256 in capitals (fine)."""
        root = self.tempdir()
        self.assertEqual(call_plan(None, 'init', root / 'plan', '--quiet').code, 0)
        toml = root / 'plan' / 'plan.toml'
        text = toml.read_text(encoding='utf-8')
        cases = (
            ('version = "0.9.0"', None, ('problem', 'ok'), ['E-DOCTOR-VERSION']),
            ('', None, ('warning', 'ok'), ['W-DOCTOR-VERSION']),
            (None, 'sha256 = ""', ('ok', 'warning'), ['W-DOCTOR-SHA256']),
            (None, 'sha256 = "abc"', ('ok', 'problem'), ['E-DOCTOR-SHA256']),
            (None, f'sha256 = "{SHA256.upper()}"', ('ok', 'ok'), []),
        )
        for version, sha, statuses, codes in cases:
            with self.subTest(version=version, sha=sha):
                new = text if version is None else text.replace(f'version = "{PLAN.VERSION}"', version)
                new = new if sha is None else new.replace(f'sha256 = "{SHA256}"', sha)
                toml.write_text(new, encoding='utf-8')
                doc = envelope(call_plan(root / 'plan', 'doctor', '--json'), 'doctor')
                got = {c['name']: c['status'] for c in doc['data']['checks']}
                self.assertEqual((got['plan.py version'], got['plan.py sha256']), statuses)
                self.assertEqual([f['code'] for f in doc['errors'] + doc['warnings'] if f['code'] != 'E-DOCTOR-REPO'],
                                 codes)
        toml.write_text(text.replace(f'version = "{PLAN.VERSION}"', 'version = "0.9.0"'), encoding='utf-8')
        lines, _ = doctor_lines(call_plan(root / 'plan', 'doctor').out)
        self.assertEqual(lines['plan.py version'], (
            'problem', f'plan.toml pins version 0.9.0, but this plan.py ({PLAN_PY}) is {PLAN.VERSION}: use the plan.py '
                       f'of version 0.9.0, or pin this one (version = "{PLAN.VERSION}" and sha256 = "{SHA256}" under '
                       f'[tool])'))

    def test_git_missing_is_a_finding_not_exit_4(self):
        """Without git on PATH, doctor says so (a problem, exit 1) and skips the repository checks."""
        _, plan = self.project()
        empty = self.tempdir()
        res = self.plan(plan, 'doctor', env={'PATH': str(empty)})
        self.assertEqual(res.code, 1, res.text)
        lines, summary = doctor_lines(res.out)
        self.assertEqual(lines['git'][0], 'problem')
        self.assertTrue(lines['git'][1].startswith('git not found on PATH'), lines['git'])
        for name in ('project repository', 'plan history', 'plan folder ignored'):
            self.assertEqual(lines[name], ('skipped', 'not checked: git is missing'))
        self.assertEqual(summary, 'doctor: 6 ok, 0 warnings, 1 problem, 3 skipped')

    def test_no_plan_or_one_that_does_not_load(self):
        """No plan folder, a plan.toml that is not TOML, a step file that is not TOML: each a problem with the
        message the other commands give (exit 1, not 2); the checks that need it are skipped."""
        root = self.tempdir()
        res = call_plan(None, 'doctor', cwd=root)
        self.assertEqual(res.code, 1, res.text)
        lines, summary = doctor_lines(res.out)
        self.assertEqual(lines['plan folder'], ('problem', 'no plan folder found: pass --plan DIR, set PLAN_DIR, or '
                                                           'work inside a folder that holds a plan.toml'))
        self.assertEqual(lines['plan files'], ('skipped', 'not checked: no plan folder'))
        self.assertEqual(summary, 'doctor: 2 ok, 0 warnings, 1 problem, 7 skipped')
        self.assertEqual(call_plan(root / 'nowhere', 'doctor').code, 1)
        _, plan = self.project()
        toml = plan / 'plan.toml'
        good = toml.read_text(encoding='utf-8')
        toml.write_text('x = = 1\n', encoding='utf-8')
        lines, summary = doctor_lines(self.plan(plan, 'doctor').out)
        self.assertEqual(lines['plan.toml'][1], 'plan.toml:1:5: not valid TOML: Invalid value')
        self.assertEqual(lines['project repository'], ('skipped', 'not checked: plan.toml does not load'))
        self.assertEqual(summary, 'doctor: 3 ok, 0 warnings, 1 problem, 6 skipped')
        toml.write_text(good + '\n[gadgets]\nx = 1\n', encoding='utf-8')
        (plan / 'steps' / 'T-1.md').write_text('+++\nid = = 1\n+++\n', encoding='utf-8')
        res = self.plan(plan, 'doctor')
        lines, summary = doctor_lines(res.out)
        self.assertEqual(lines['plan.toml'][0], 'warning')
        self.assertIn('loads, with unknown keys: [gadgets]', lines['plan.toml'][1])
        self.assertEqual(lines['plan files'], ('problem', 'steps/T-1.md:2:6: not valid TOML: Invalid value: every '
                                                          'command that reads it stops; fix it'))
        self.assertEqual((lines['plan.py sha256'][0], lines['project repository'][0]), ('ok', 'ok'))
        self.assertEqual((res.code, summary), (1, 'doctor: 8 ok, 1 warning, 1 problem, 0 skipped'))


class Examples(PlanTestCase):
    def test_the_minimal_example_checks_clean(self):
        """examples/minimal (two lines of plan.toml and two steps): check finds nothing; T-1 is ready, T-2 waits for
        it. (On a copy: a plan folder inside this repository would find the repository.)"""
        plan = self.tempdir() / 'minimal'
        shutil.copytree(EXAMPLES / 'minimal', plan)
        res = self.plan(plan, 'check', '--strict')
        self.assertEqual((res.code, counts(res.out)), (0, (0, 0)), res.text)
        self.assertIn('2 step files', res.out)
        self.assertIn('1 mentions checked', res.out)
        self.assertEqual([line.split()[:2] for line in self.plan(plan, 'ready', '--all').out.splitlines()],
                         [['READY', 'T-1'], ['blocked', 'T-2']])

    def test_the_unity_like_configuration_loads(self):
        """examples/unity-like.plan.toml loads without a warning, with the .meta companions and the protected folders;
        a new plan checked with it reports only what that plan lacks."""
        path = EXAMPLES / 'unity-like.plan.toml'
        cfg = PLAN.Config(tomllib.loads(path.read_text(encoding='utf-8')), 'unity-like.plan.toml')
        self.assertEqual(cfg.findings, [])
        self.assertEqual([c.text for c in cfg.companions], ['{path}.meta', '{dir}.meta'])
        self.assertEqual(cfg.git['protected'], ['ProjectSettings/**', 'Packages/**'])
        self.assertEqual(cfg.history['vcs'], 'nested-git')
        self.assertTrue({'scenes', 'playmode'} <= set(cfg.fields))
        root = self.tempdir()
        self.assertEqual(call_plan(None, 'init', root / 'plan', '--quiet').code, 0)
        res = self.plan(root / 'plan', '--config', path, 'check', '--json')
        doc = envelope(res, 'check')
        self.assertEqual(sorted({(f['code'], f['where']) for f in doc['errors'] + doc['warnings']}),
                         [('W-FILE-MISSING', 'art-style.md')])
        self.assertEqual(json.loads(res.out)['data']['counts']['runs'], 1)
