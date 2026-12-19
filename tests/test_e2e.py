"""A second project end to end (PT-19): a small static site, set up and built the way README's "Use in a new project"
tells a newcomer, through the command line: every call of the tool is a process of its own, run in the project's top
folder as `python3 -I tools/plan.py ...`, the project's copy of plan.py.

The scenario (built once, in setUpClass; each test checks one stage of it): a scratch git repository holds the site
(README.md, a page, a .gitignore that keeps the plan folder out); plan.py is copied to tools/plan.py and committed;
`init plan`; plan.toml gets [project] repo and step kinds; one decision; five steps in two runs, each edit followed by
`check`, which finds 0 errors and 0 warnings every time. Then run 1: `ready`, `brief`, `start T-1`, a commit with the
trailer, `tests-for`, `done T-1 <sha>`, `verify --run 1` (clean); `start T-2`, a commit with the trailer that also
changes README.md, outside T-2's may_change: `done` closes it with a warning (stderr, the change-log line, the event),
and `verify --run 1` reports it as an error (exit 1). Last `times --remaining` (checked against the hand-computed
ratios), `status`, `doctor` and `agents-md`. Git runs only in the temporary folder, in plantest's clean environment
(no global or system configuration, a fixed author, fixed dates); PLAN_TEST_NOW is the tool's clock."""
import json
import shutil
import statistics
import tempfile
from pathlib import Path

from plantest import (PLAN_PY, PlanTestCase, call_plan, counts, git, make_repo, read_front_matter, requires_git,
                      run_plan)
from test_output import envelope
from test_standalone import doctor_lines

TOOL = 'tools/plan.py'                  # as a newcomer types it in the project's top folder
DAY = '2026-03-02'
STOP = ['a page that is not UTF-8 text: stop and report']


def at(hhmm):
    """A time of the scenario's day, as PLAN_TEST_NOW and the git dates take it."""
    return f'{DAY}T{hhmm}:00+01:00'


def toml_list(items):
    return '[' + ', '.join(json.dumps(x) for x in items) + ']'


def step_file(sid, title, run, kind, hours, depends_on, may_change, tests, decisions=(), text=''):
    """A step file with every core field, as README's "Use in a new project" shows one."""
    return (f'+++\nid = "{sid}"\ntitle = "{title}"\nstage = "S1"\nrun = {run}\nkind = "{kind}"\nstatus = "open"\n'
            f'commit = ""\nhours = {toml_list(hours)}\ndepends_on = {toml_list(depends_on)}\nneeds = []\n'
            f'decisions = {toml_list(decisions)}\nmay_change = {toml_list(may_change)}\ntests = {toml_list(tests)}\n'
            f'stop_rules = {toml_list(STOP)}\n+++\n# {sid} {title}\n\n{text}\n')


STEPS = {
    'T-1': step_file('T-1', 'Read the pages', 1, 'build', [1.0, 2.0], [], ['src/pages.py', 'tests/test_pages.py'],
                     ['tests/test_pages.py'], ['D1'], 'Read each page under `pages/`; they are written in {D1}.'),
    'T-2': step_file('T-2', 'Render the pages', 1, 'build', [1.0, 2.0], ['T-1'],
                     ['src/render.py', 'tests/test_render.py'], ['tests/test_render.py'],
                     text='Turn each page into an HTML file under `site/`.'),
    'T-3': step_file('T-3', 'Write the style sheet', 1, 'build', [0.5, 1.0], [], ['site/style.css'], [],
                     text='One style sheet for every page.'),
    'T-4': step_file('T-4', 'Check the links', 2, 'build', [0.5, 1.5], ['T-2'], ['src/links.py', 'tests/test_links.py'],
                     ['tests/test_links.py'], text='Report each link between pages that names no page.'),
    'T-5': step_file('T-5', 'Write the guide', 2, 'docs', [0.5, 1.0], ['T-4'], ['docs/guide.md'], [],
                     text='How to write a page, build the site and check its links.'),
}
DECISION = ('\n[[decision]]\nid = "D1"\nvalue = "a"\nstatus = "binding"\nmeaning = "the page format: a) Markdown, '
            'b) HTML"\ndate = "2026-03-01"\n')


@requires_git
class NewProject(PlanTestCase):
    """The scenario of the module's docstring, built once; each test checks one stage."""

    @classmethod
    def setUpClass(cls):
        cls.root = Path(tempfile.mkdtemp(prefix='plantest-e2e-'))
        cls.addClassCleanup(shutil.rmtree, cls.root, True)
        site = cls.site = cls.root / 'site'
        plan = cls.plan_dir = site / 'plan'
        cls.checks = []                 # (after what, Result) of every check
        cls.r = {}                      # stage name: Result
        make_repo(site, {'README.md': '# A small static site\n', 'pages/index.md': '# Home\n',
                         '.gitignore': 'plan/\n'}, 'Start the site', date=at('08:00'))
        (site / 'tools').mkdir()
        shutil.copyfile(PLAN_PY, site / 'tools' / 'plan.py')
        git(site, 'add', '--', 'tools/plan.py')
        git(site, 'commit', '-q', '-m', 'Add the plan tool', env={'GIT_AUTHOR_DATE': at('08:10'),
                                                                   'GIT_COMMITTER_DATE': at('08:10')})
        # init, by the copy's full path as the temporary folder names it (on macOS through the /var link)
        cls.r['init'] = run_plan(None, 'init', 'plan', tool=site / 'tools' / 'plan.py', cwd=site)
        cls.check('init')
        toml = (plan / 'plan.toml').read_text(encoding='utf-8')
        cls.template = toml
        toml = toml.replace('# [project]\n# repo = ".."  ', '[project]\nrepo = ".."    ', 1).replace(
            '[history]', '[steps]\nkinds = ["build", "docs"]\nneed_may_change = ["build"]\n\n[history]', 1)
        (plan / 'plan.toml').write_text(toml, encoding='utf-8')
        cls.check('plan.toml: [project] repo and [steps] kinds')
        with open(plan / 'decisions.toml', 'a', encoding='utf-8') as f:
            f.write(DECISION)
        cls.check('decision D1')
        order = (plan / 'stages' / 'order.toml').read_text(encoding='utf-8')
        cls.write_steps(['T-1'], order.replace('steps = []', 'steps = ["T-1"]', 1))
        cls.check('T-1 in run 1')
        cls.write_steps(['T-2', 'T-3'], order.replace('steps = []', 'steps = ["T-1", "T-2", "T-3"]', 1))
        cls.check('T-2 and T-3 in run 1')
        cls.write_steps(['T-4', 'T-5'], order.replace('steps = []', 'steps = ["T-1", "T-2", "T-3"]', 1) +
                        '\n[[run]]\nid = 2\nstage = "S1"\ntitle = "The second run"\nsteps = ["T-4", "T-5"]\n')
        cls.check('run 2: T-4 and T-5')
        # run 1: an agent's two steps
        cls.r['ready'] = cls.tool('ready')
        cls.r['brief'] = cls.tool('brief', 'T-1')
        cls.r['start T-1'] = cls.tool('start', 'T-1', now=at('09:00'))
        cls.sha1 = cls.commit({'src/pages.py': 'def pages():\n    return []\n',
                               'tests/test_pages.py': 'def test_pages():\n    pass\n'}, 'Read the pages', 'T-1',
                              at('09:40'))
        cls.r['tests-for'] = cls.tool('tests-for', 'src/pages.py', 'tests/test_pages.py')
        cls.r['done T-1'] = cls.tool('done', 'T-1', cls.sha1[:7], now=at('09:45'))
        cls.check('done T-1')
        cls.r['verify after T-1'] = cls.tool('verify', '--run', '1')
        cls.r['start T-2'] = cls.tool('start', 'T-2', now=at('10:00'))
        cls.sha2 = cls.commit({'src/render.py': 'def render():\n    pass\n',
                               'tests/test_render.py': 'def test_render():\n    pass\n',
                               'README.md': '# A small static site\n\nBuild it with src/render.py.\n'},
                              'Render the pages', 'T-2', at('10:50'))
        cls.r['done T-2'] = cls.tool('done', 'T-2', cls.sha2[:7], now=at('11:00'))
        cls.check('done T-2, out of scope')
        cls.r['verify after T-2'] = cls.tool('verify', '--run', '1')
        cls.r['verify json'] = cls.tool('verify', '--run', '1', '--json')
        cls.r['times'] = cls.tool('times', '--remaining')
        cls.r['status'] = cls.tool('status', now=at('11:05'))
        cls.r['doctor'] = cls.tool('doctor')
        cls.r['agents-md'] = cls.tool('agents-md')
        cls.git_status = git(site, 'status', '--porcelain', '--untracked-files=all')

    @classmethod
    def tool(cls, *args, now=None):
        """`python3 -I tools/plan.py <args>` in the project's top folder, a process of its own."""
        return run_plan(None, *args, tool=TOOL, cwd=cls.site, env={'PLAN_TEST_NOW': now} if now else None)

    @classmethod
    def check(cls, after):
        cls.checks.append((after, cls.tool('check')))

    @classmethod
    def write_steps(cls, sids, order):
        """One edit: the step files and the run that lists them."""
        for sid in sids:
            (cls.plan_dir / 'steps' / f'{sid}.md').write_text(STEPS[sid], encoding='utf-8')
        (cls.plan_dir / 'stages' / 'order.toml').write_text(order, encoding='utf-8')

    @classmethod
    def commit(cls, files, subject, sid, when):
        """The agent's commit: exactly these paths, with the trailer that names the step (README: git commit
        --trailer); returns the full sha."""
        for rel, text in files.items():
            (cls.site / rel).parent.mkdir(parents=True, exist_ok=True)
            (cls.site / rel).write_text(text, encoding='utf-8')
        git(cls.site, 'add', '--', *files)
        git(cls.site, 'commit', '-q', '-m', subject, '--trailer', f'Plan-Step: {sid}',
            env={'GIT_AUTHOR_DATE': when, 'GIT_COMMITTER_DATE': when})
        return git(cls.site, 'rev-parse', 'HEAD').strip()

    def test_init_names_the_copy_as_typed_from_the_project(self):
        """init writes the plan folder; its next line names the project's copy relative to the project's top folder,
        without --plan (the lookup finds plan/ next to tools/), even when the copy was run by a full path through a
        link; the template holds the [project] lines a newcomer uncomments."""
        res = self.r['init']
        self.assertEqual((res.code, res.err), (0, ''), res.text)
        self.assertEqual(res.out.splitlines()[1], 'next: write the first step, plan/steps/T-1.md, list it in run 1 '
                                                  'of plan/stages/order.toml, then run python3 -I tools/plan.py check '
                                                  '(README.md: "Use in a new project")')      # NEW-14: plan/
        self.assertIn('# [project]\n# repo = ".."  ', self.template)
        self.assertIn('[project]\nrepo = ".."', (self.plan_dir / 'plan.toml').read_text(encoding='utf-8'))

    def test_check_is_clean_after_every_edit(self):
        """check: 0 errors and 0 warnings after init, after each edit and after each done (exit 0)."""
        self.assertEqual([after for after, _ in self.checks],
                         ['init', 'plan.toml: [project] repo and [steps] kinds', 'decision D1', 'T-1 in run 1',
                          'T-2 and T-3 in run 1', 'run 2: T-4 and T-5', 'done T-1', 'done T-2, out of scope'])
        for after, res in self.checks:
            with self.subTest(after=after):
                self.assertEqual((res.code, counts(res.out), res.err), (0, (0, 0), ''), res.text)
        self.assertTrue(self.checks[-1][1].out.startswith('5 step files, 0 done entries, 1 decisions, 2 runs; '),
                        self.checks[-1][1].out)

    def test_ready_and_the_brief(self):
        """ready lists T-1 and T-3 (T-2 waits for T-1); the brief shows D1's binding value where the text refers to
        it, the tests, and the size line last."""
        self.assertEqual(self.r['ready'], (0, 'READY   T-1          run 1  Read the pages  (1.0-2.0 h)\n'
                                              'READY   T-3          run 1  Write the style sheet  (0.5-1.0 h)\n', ''))
        brief = self.r['brief']
        self.assertEqual((brief.code, brief.err), (0, ''), brief.text)
        self.assertIn('they are written in D1 = a (binding, 2026-03-01).', brief.out)
        self.assertIn('## Tests\n- tests/test_pages.py\n', brief.out)
        self.assertRegex(brief.out.splitlines()[-1], r'^Brief size: \d+ bytes \(≈ \d+ tokens\); also read: rules\.md')

    def test_start_commit_and_done(self):
        """start sets T-1 in progress; tests-for names its test; done checks the commit and closes it without a
        warning; verify --run 1 passes; the events say when."""
        self.assertEqual(self.r['start T-1'], (0, 'T-1: in progress\n', ''))
        self.assertEqual(self.r['tests-for'].code, 0, self.r['tests-for'].text)
        self.assertIn('tests/test_pages.py  T-1', self.r['tests-for'].out)
        self.assertEqual(self.r['done T-1'], (0, f'T-1: done at {self.sha1[:7]}\n', ''))
        fm = read_front_matter(self.plan_dir / 'steps' / 'T-1.md')
        self.assertEqual((fm['status'], fm['commit']), ('done', self.sha1[:7]))
        text = (self.plan_dir / 'steps' / 'T-1.md').read_text(encoding='utf-8')
        self.assertTrue(text.endswith(f'\n## Change log\n- {DAY}: done at {self.sha1[:7]}\n'), text)
        res = self.r['verify after T-1']
        self.assertEqual((res.code, res.err), (0, ''), res.text)
        self.assertEqual(res.out.splitlines()[-1], 'verify --run 1: 1 commit: 1 scope checked, 0 scope not recorded, '
                                                   '0 naming no step; 0 errors, 0 warnings')
        events = [json.loads(line) for line in (self.plan_dir / 'events.jsonl').read_text(encoding='utf-8')
                  .splitlines()]
        self.assertEqual([(e['ts'], e['event'], e['step'], e['sha']) for e in events], [
            (at('09:00'), 'start', 'T-1', ''), (at('09:45'), 'done', 'T-1', self.sha1[:7]),
            (at('10:00'), 'start', 'T-2', ''), (at('11:00'), 'done', 'T-2', self.sha2[:7])])

    def test_an_out_of_scope_commit_is_a_warning_in_done_and_an_error_in_verify(self):
        """T-2's commit also changes README.md: done closes it (exit 0) and records the V-SCOPE warning on stderr, in
        the change-log line and in the done event; verify --run 1 reports it as an error (exit 1), in text and JSON."""
        finding = 'V-SCOPE README.md: outside the may_change of T-2'
        self.assertEqual(self.r['done T-2'], (0, f'T-2: done at {self.sha2[:7]}\n',
                                              f'warning: commit {self.sha2[:7]}: {finding}\n'))
        text = (self.plan_dir / 'steps' / 'T-2.md').read_text(encoding='utf-8')
        self.assertTrue(text.endswith(f'\n## Change log\n- {DAY}: done at {self.sha2[:7]} [warnings: {finding}]\n'),
                        text)
        last = json.loads((self.plan_dir / 'events.jsonl').read_text(encoding='utf-8').splitlines()[-1])
        self.assertEqual((last['event'], last['step'], last['note']), ('done', 'T-2', finding))
        res = self.r['verify after T-2']
        self.assertEqual((res.code, res.err), (1, ''), res.text)
        self.assertEqual(res.out.splitlines()[-2:], [
            f'ERROR: commit {self.sha2[:7]}: {finding}',
            'verify --run 1: 2 commits: 2 scope checked, 0 scope not recorded, 0 naming no step; 1 error, 0 warnings'])
        doc = envelope(self.r['verify json'], 'verify')
        self.assertEqual([(f['code'], f['where'], f['step']) for f in doc['errors']],
                         [('V-SCOPE', f'commit {self.sha2[:7]}', 'T-2')])
        self.assertEqual(doc['warnings'], [])
        self.assertEqual([c['sha'] for c in doc['data']['commits']], [self.sha1, self.sha2])

    def test_the_remaining_time(self):
        """times --remaining: the build steps' ratios (45 and 60 minutes against a midpoint of 1.5 h) give the
        median for T-3 and T-4; T-5, a docs step, has no reference. The numbers are computed here by hand."""
        res = self.r['times']
        self.assertEqual((res.code, res.err), (0, ''), res.text)
        ratios = [45 / 90, 60 / 90]
        median, low, high = statistics.median(ratios), min(ratios), max(ratios)

        def h(x):
            return f'{round(x, 2):g}'

        t3, t4 = 0.75, 1.0                                       # the midpoints of their hours
        self.assertEqual(res.out.splitlines()[1:], [
            f'  run 1    1 open step, 0.5-1 h estimated: {h(median * t3)} h ({h(low * t3)}-{h(high * t3)} h)',
            f'  run 2    2 open steps, 1-2.5 h estimated: {h(median * t4)} h ({h(low * t4)}-{h(high * t4)} h); '
            f'no reference: docs (T-5, 0.5-1 h)',
            f'  total    3 open steps, 1.5-3.5 h estimated: {h(median * (t3 + t4))} h ({h(low * (t3 + t4))}-'
            f'{h(high * (t3 + t4))} h); no reference: docs (T-5, 0.5-1 h)'])
        self.assertIn(' 1.02 h (0.88-1.17 h)', res.out)

    def test_status_doctor_and_agents_md(self):
        """status names run 1 with T-3 ready and the same remaining time as times; doctor finds the setup clean (10
        ok); agents-md names the project's copy without --plan; the project's work tree holds only committed work
        (the plan folder is ignored, as README advises)."""
        status = self.r['status']
        self.assertEqual((status.code, status.err), (0, ''), status.text)
        self.assertIn('next run 1 (S1): The first run\n  ready: T-3\n', status.out)
        self.assertIn('remaining (all runs): 3 open steps, 1.5-3.5 h estimated: 1.02 h (0.88-1.17 h); no reference: '
                      'docs (T-5, '
                      '0.5-1 h)', status.out)
        doctor = self.r['doctor']
        self.assertEqual((doctor.code, doctor.err), (0, ''), doctor.text)
        lines, summary = doctor_lines(doctor.out)
        self.assertEqual({k: v[0] for k, v in lines.items() if v[0] != 'ok'}, {})
        self.assertEqual(summary, 'doctor: 10 ok, 0 warnings, 0 problems, 0 skipped')
        self.assertTrue(lines['plan folder'][1].endswith('(../plan next to the folder that holds plan.py)'),
                        lines['plan folder'])
        self.assertIn('([project] repo = "..")', lines['project repository'][1])
        block = self.r['agents-md']
        self.assertEqual((block.code, block.err), (0, ''), block.text)
        self.assertLessEqual(len(block.out.splitlines()), 10)
        self.assertIn('run its tool as `python3 -I tools/plan.py <command>`', block.out)
        self.assertNotIn('--plan', block.out)
        self.assertEqual(self.git_status, '')

    def test_a_step_that_no_run_lists_says_where_to_list_it(self):
        """A newcomer who writes a step file before listing it in its run: E-RUN-MISMATCH names the run and the
        file to add it to (a run the stages do not have: says so), not 'run None'."""
        plan = self.tempdir() / 'plan'
        shutil.copytree(self.plan_dir, plan)
        for sid, run in (('T-6', 2), ('T-7', 3)):
            (plan / 'steps' / f'{sid}.md').write_text(
                STEPS['T-3'].replace('"T-3"', f'"{sid}"').replace('run = 1', f'run = {run}'), encoding='utf-8')
        res = call_plan(plan, 'check')
        self.assertEqual(res.code, 1, res.text)
        self.assertEqual([line for line in res.out.splitlines() if 'E-RUN' in line or 'run =' in line], [
            'ERROR: steps/T-6.md: run = 2 but run 2 does not list it: add "T-6" to its steps in stages/order.toml',
            'ERROR: steps/T-7.md: run = 3 but the stages have no run 3, and no run lists it'])
        self.assertNotIn('None', res.out)
