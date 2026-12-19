"""Shared helpers for plantool's tests (not a test module itself: unittest only collects test*.py).

- run_plan / PlanTestCase.cli: run plan.py as a subprocess (python -I plan.py --plan DIR ...), with an environment
  stripped of GIT_* and PLAN_* variables and git's global and system config switched off: for the tests where the
  command line itself is under test (a process start costs about 55 ms, an in-process call about 3 ms).
- call_plan / PlanTestCase.plan: the same call inside the test process (main(argv) of plan.py v1 or convert/notes.py,
  a fresh load of the plan every call), with the same working folder and the same clean environment for the call.
  run_many: several calls in one separate process (its own string hash seed). plan_args: the Namespace plan.py's
  parser makes of a command line, for calling a cmd_* function directly.
- PlanTestCase.fixture: a temporary copy of tests/fixtures/<name>; tests never write into tests/fixtures/ or
  tests/local/ themselves.
- PlanTestCase.assertGolden: compare with tests/golden/<rel>; PLAN_UPDATE_GOLDEN=1 rewrites the golden instead.
- findings / counts / naming / ready_marks / who_steps: read the text output of check, ready and who.
- tree_bytes, read_front_matter, make_repo, commit_files: byte-identical checks, step files, scratch git repos.
- tests/local/ (git-ignored; tools/fill_local.py fills it): the REAL_* and V0_* paths, requires_local (skip unless
  a part of it exists), read_goldens (the baseline's outputs kept in v0-golden/), load_module (import a tools/ file).
"""
import contextlib
import difflib
import importlib.util
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import tomllib
import unittest
from pathlib import Path
from typing import NamedTuple

TESTS = Path(__file__).resolve().parent
ROOT = TESTS.parent
PLAN_PY = ROOT / 'plan.py'
FIXTURES = TESTS / 'fixtures'
GOLDEN = TESTS / 'golden'
LOCAL = TESTS / 'local'          # git-ignored local data; tests that need it skip when it is missing
# Written by tools/fill_local.py (python3 -I tools/fill_local.py refreshes them; the same bytes every time):
REAL_PLAN = LOCAL / 'real-plan'             # a real plan folder, without history.md, .history/, archive/, graph/
REAL_COMMITS = LOCAL / 'real-commits.txt'   # its project's commit log: '@@commit' records (format in its header)
RUN_SCRIPTS = LOCAL / 'run-scripts'         # some of its run scripts, under their own names
V0_PY = LOCAL / 'v0' / 'plan.py'            # the baseline tool (v0) exactly as it was frozen
V0_GOLDEN = LOCAL / 'v0-golden'             # v0's output on real-plan/: index.json and one stdout file per call
# Written by hand, never touched by tools/fill_local.py (and so are the local test modules, tests/local/test_*.py):
REAL_TOML = LOCAL / 'real.plan.toml'        # the real plan's plan.toml for v1
REAL_EXPECTED = LOCAL / 'real-plan.expected'    # the findings v1 must report on real-plan/
FILL_LOCAL = ROOT / 'tools' / 'fill_local.py'
CONVERT_NOTES = ROOT / 'convert' / 'notes.py'
UPDATE_GOLDEN = os.environ.get('PLAN_UPDATE_GOLDEN') == '1'
TIMEOUT = 60
GIT_DATE = '2026-01-01T12:00:00+00:00'

requires_git = unittest.skipUnless(shutil.which('git'), 'git not found')


def requires_local(*names, base=None):
    """Skip a test or a class unless every <base>/<name> exists (base: tests/local/, filled by tools/fill_local.py)."""
    base = Path(base) if base is not None else LOCAL
    missing = [name for name in names if not (base / name).exists()]
    where = base.relative_to(ROOT).as_posix() if base.is_relative_to(ROOT) else str(base)
    return unittest.skipIf(bool(missing), f'{where}/{missing[0]} is missing (python3 -I tools/fill_local.py fills '
                                          f'tests/local/)' if missing else '')


class Result(NamedTuple):
    code: int
    out: str
    err: str

    @property
    def text(self):
        """stdout and stderr together, for failure messages and searches."""
        return self.out + ('\n' + self.err if self.err else '')


def git_programs():
    """The folder of git's own programs (`git --exec-path`) when it holds git itself, else ''. clean_env puts it first
    on PATH: the tests then start the same git directly, not through a launcher (macOS's /usr/bin/git starts it
    through xcrun, about 6 ms more per call, and the suite makes over a thousand calls)."""
    exe = shutil.which('git')
    if not exe:
        return ''
    try:
        out = subprocess.run([exe, '--exec-path'], capture_output=True, text=True, timeout=TIMEOUT).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return ''
    return out if out and os.access(os.path.join(out, 'git'), os.X_OK) else ''


GIT_PROGRAMS = git_programs()


def clean_env(extra=None):
    """The environment for plan.py and git: no GIT_* or PLAN_* leaking in, no global or system git config; git's own
    programs first on PATH (git_programs)."""
    env = {k: v for k, v in os.environ.items() if not k.startswith(('GIT_', 'PLAN_'))}
    if GIT_PROGRAMS:
        env['PATH'] = os.pathsep.join([GIT_PROGRAMS, env.get('PATH', '')])
    env.update({
        'GIT_CONFIG_NOSYSTEM': '1', 'GIT_CONFIG_GLOBAL': os.devnull, 'GIT_TERMINAL_PROMPT': '0',
        'GIT_AUTHOR_NAME': 'Plan Test', 'GIT_AUTHOR_EMAIL': 'plan-test@example.invalid',
        'GIT_COMMITTER_NAME': 'Plan Test', 'GIT_COMMITTER_EMAIL': 'plan-test@example.invalid',
    })
    env.update(extra or {})
    return env


def run_plan(plan_dir, *args, tool=PLAN_PY, cwd=None, env=None, timeout=TIMEOUT):
    """Run `python -I <tool> [--plan plan_dir] args...`; cwd defaults to the plan folder's parent."""
    cmd = [sys.executable, '-I', str(tool)]
    if plan_dir is not None:
        cmd += ['--plan', str(plan_dir)]
    cmd += [str(a) for a in args]
    if cwd is None:
        cwd = Path(plan_dir).parent if plan_dir is not None else tempfile.gettempdir()
    p = subprocess.run(cmd, cwd=cwd, env=clean_env(env), capture_output=True, text=True, encoding='utf-8',
                       errors='replace', timeout=timeout)
    return Result(p.returncode, p.stdout, p.stderr)


def plan_args(*argv, tool=PLAN_PY):
    """The argparse Namespace that plan.py makes of a command line (every option with its default), for calling a
    cmd_* function of a loaded plan.py directly: PLAN.cmd_check(plan, plan_args('check')). The parser is the one
    main() uses (cli_parser: built once per process; parsing leaves it as it was), so a call costs no parser build."""
    module = load_module(tool)
    return (module.cli_parser() if hasattr(module, 'cli_parser') else module.parser()).parse_args(
        [str(a) for a in argv])


def call_plan(plan_dir, *args, tool=PLAN_PY, cwd=None, env=None):
    """run_plan inside this process: main(['--plan', plan_dir, *args]) of the tool (plan.py v1 or convert/notes.py:
    main(argv) returns the exit code and loads the plan afresh, so no state is shared between calls), with stdout and
    stderr captured. As in run_plan, the call runs in cwd (default: the plan folder's parent, so a relative path
    resolves as on the command line) with the environment clean_env(env) (no GIT_* or PLAN_* variables of this
    process); both are restored afterwards. argparse's exit (code 2) is caught."""
    module = load_module(tool)
    argv = (['--plan', str(plan_dir)] if plan_dir is not None else []) + [str(a) for a in args]
    if cwd is None:
        cwd = Path(plan_dir).parent if plan_dir is not None else tempfile.gettempdir()
    saved = dict(os.environ)
    out, err = io.StringIO(), io.StringIO()
    try:
        set_environ(clean_env(env))
        with contextlib.chdir(cwd), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = module.main(argv)
            except SystemExit as e:
                code = e.code if isinstance(e.code, int) else 2
    finally:
        set_environ(saved)
    return Result(code, out.getvalue(), err.getvalue())


def set_environ(target):
    """Make os.environ equal target ({name: value}) with as few changes as it takes: each change of os.environ is a
    putenv or unsetenv call, and call_plan runs thousands of times in the suite."""
    for k in [k for k in os.environ if k not in target]:
        del os.environ[k]
    for k, v in target.items():
        if os.environ.get(k) != v:
            os.environ[k] = v


MANY = """
import contextlib, importlib.util, io, json, sys
spec = importlib.util.spec_from_file_location('tool_under_test', sys.argv[1])
tool = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tool)
results = []
for argv in json.loads(sys.argv[2]):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            code = tool.main(argv)
        except SystemExit as e:
            code = e.code if isinstance(e.code, int) else 2
    results.append([code, out.getvalue(), err.getvalue()])
sys.stdout.write(json.dumps(results))
"""


def run_many(calls, tool=PLAN_PY, cwd=None):
    """Several calls of the tool's main(argv) in one separate process (python -I -B, so with a string hash seed of
    its own), each with stdout and stderr captured: [Result, ...]. For what must not depend on the process, at the
    cost of one start. calls: argument lists (with --plan when wanted)."""
    p = subprocess.run([sys.executable, '-I', '-B', '-c', MANY, str(tool),
                        json.dumps([[str(a) for a in c] for c in calls])], cwd=cwd or tempfile.gettempdir(),
                       env=clean_env(), capture_output=True, text=True, encoding='utf-8', timeout=TIMEOUT)
    if p.returncode:
        raise AssertionError(f'the helper process failed ({p.returncode}):\n{p.stderr}')
    return [Result(*r) for r in json.loads(p.stdout)]


# ---------------------------------------------------------------- reading the text output

FINDING = re.compile(r'^(ERROR|warning): ?(.*)$')
SUMMARY = re.compile(r'(\d+) errors?, (\d+) warnings?')


def findings(text):
    """(errors, warnings) of check's text output: the lines after 'ERROR: ' and 'warning: '."""
    errors, warnings = [], []
    for line in text.splitlines():
        m = FINDING.match(line)
        if m:
            (errors if m.group(1) == 'ERROR' else warnings).append(m.group(2))
    return errors, warnings


def counts(text):
    """(errors, warnings) from check's summary line, or None when there is none."""
    found = SUMMARY.findall(text)
    return (int(found[-1][0]), int(found[-1][1])) if found else None


def naming(lines, *tokens):
    """The lines that name every token as a whole id: 'T-1' matches 'steps/T-1.md:3' but not 'T-10'."""
    rxs = [re.compile(r'(?<![\w-])' + re.escape(t) + r'(?![\w-])') for t in tokens]
    return [line for line in lines if all(rx.search(line) for rx in rxs)]


def ready_marks(text):
    """{step: 'READY' or 'blocked'} from ready's lines ('READY  T-1   run 1 ...', 'blocked T-2 ...')."""
    out = {}
    for line in text.splitlines():
        m = re.match(r'^(READY|blocked)\s+(\S+)', line)
        if m:
            out[m.group(2)] = m.group(1)
    return out


def who_steps(text):
    """The step ids who lists ('T-1          open     run 1  via src/**')."""
    return [line.split()[0] for line in text.splitlines() if ' via ' in line and line.strip()]


# ---------------------------------------------------------------- files

def tree_bytes(root):
    """{relative path: bytes} of every file below root, hidden ones included: for byte-identical checks."""
    root = Path(root)
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in sorted(root.rglob('*')) if p.is_file()}


FM_RE = re.compile(r'\A\+\+\+[ \t]*\n(.*?)\n\+\+\+[ \t]*\n?(.*)\Z', re.S)


def read_front_matter(path):
    """A step file's front matter as a dict; raises ValueError when it is missing or not valid TOML."""
    m = FM_RE.match(Path(path).read_text(encoding='utf-8'))
    if not m:
        raise ValueError(f'{path}: no +++ front matter')
    try:
        return tomllib.loads(m.group(1))
    except tomllib.TOMLDecodeError as e:
        raise ValueError(f'{path}: front matter is not valid TOML: {e}') from None


def write_atomic(path, text):
    """Write a golden: a hidden temporary file of its own in the same folder, flushed and fsynced, then os.replace;
    on an error the temporary file goes and the old golden stays."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=f'.{path.name}.', suffix='.tmp', dir=path.parent)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8', newline='\n') as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp, 0o644)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


class Golden(NamedTuple):
    args: tuple     # the command line after --plan <folder>, such as ('brief', 'T-1')
    code: int
    out: str
    err: str


def read_goldens(folder=None):
    """The calls kept in a golden folder that tools/fill_local.py wrote (default: tests/local/v0-golden/), in
    call order."""
    folder = Path(folder) if folder is not None else V0_GOLDEN
    index = json.loads((folder / 'index.json').read_text(encoding='utf-8'))
    return [Golden(tuple(c['args']), c['exit'], (folder / c['stdout']).read_text(encoding='utf-8'), c['stderr'])
            for c in index['calls']]


def load_module(path):
    """Import a Python file that is not on sys.path, such as tools/fill_local.py, as a module of its own (once per
    file), without writing bytecode next to it."""
    path = Path(path).resolve()
    name = '_plantest_' + re.sub(r'\W', '_', path.relative_to(ROOT).as_posix() if path.is_relative_to(ROOT)
                                 else path.as_posix())
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    saved = sys.dont_write_bytecode
    sys.dont_write_bytecode = True
    sys.modules[name] = module
    try:
        spec.loader.exec_module(module)
    except BaseException:
        sys.modules.pop(name, None)
        raise
    finally:
        sys.dont_write_bytecode = saved
    return module


# ---------------------------------------------------------------- scratch git repositories

def git(cwd, *args, env=None):
    """Run git with an argument list in cwd; returns stdout; raises AssertionError with git's output on failure."""
    p = subprocess.run(['git', *map(str, args)], cwd=cwd, env=clean_env(env), capture_output=True, text=True,
                       encoding='utf-8', errors='replace', timeout=TIMEOUT)
    if p.returncode:
        raise AssertionError(f'git {" ".join(map(str, args))} failed ({p.returncode}):\n{p.stdout}{p.stderr}')
    return p.stdout


def commit_files(repo, files, message, date=GIT_DATE):
    """Write {relative path: text} into repo, stage exactly those paths, commit; returns the full sha."""
    for rel, text in files.items():
        p = Path(repo) / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding='utf-8', newline='\n')
    git(repo, 'add', '--', *files)
    git(repo, 'commit', '-q', '-m', message, env={'GIT_AUTHOR_DATE': date, 'GIT_COMMITTER_DATE': date})
    return git(repo, 'rev-parse', 'HEAD').strip()


def make_repo(repo, files, message, branch='main', date=GIT_DATE):
    """A new scratch repository on `branch` with one commit of `files`; returns that commit's sha."""
    Path(repo).mkdir(parents=True, exist_ok=True)
    git(repo, 'init', '-q', '-b', branch)
    git(repo, 'config', 'commit.gpgsign', 'false')
    return commit_files(repo, files, message, date)


# An invented history for the tests that close steps with done (done verifies the commit first): replayed by
# tests/replay.py, the work tree checked out. c1 carries the trailer of the fixtures' step T-1, c2 and c3 that of T-2;
# every path is under src/, the may_change of those steps.
HISTORY_LOG = """# Three commits for the steps T-1 and T-2 of the fixtures.
@@commit 1111111111111111111111111111111111111111
@@parents
@@author-date 2026-01-02T10:00:00+01:00
@@commit-date 2026-01-02T10:00:00+01:00
@@subject The first step
@@body
Plan-Step: T-1
@@end-body

A\tsrc/one.txt
@@commit 2222222222222222222222222222222222222222
@@parents 1111111111111111111111111111111111111111
@@author-date 2026-01-02T11:00:00+01:00
@@commit-date 2026-01-02T11:00:00+01:00
@@subject The second step
@@body
Plan-Step: T-2
@@end-body

A\tsrc/two.txt
@@commit 3333333333333333333333333333333333333333
@@parents 2222222222222222222222222222222222222222
@@author-date 2026-01-02T12:00:00+01:00
@@commit-date 2026-01-02T12:00:00+01:00
@@subject The second step, a second commit
@@body
Plan-Step: T-2
@@end-body

M\tsrc/two.txt
"""


class History(NamedTuple):
    repo: Path
    one: str        # full shas: c1 (T-1), c2 and c3 (T-2)
    two: str
    three: str


def scratch_history(root):
    """HISTORY_LOG replayed into root/repo on branch main (one git fast-import), its work tree checked out."""
    import replay                      # replay imports this module
    records = replay.parse_log(HISTORY_LOG)
    shas = replay.replay(records, Path(root) / 'repo', checkout=True)
    return History(Path(root) / 'repo', *(shas[r.sha] for r in records))


def link_plan(plan_dir, repo, recorded=None):
    """Point a plan copy at a scratch repository: [project] repo = <repo> (absolute) in its plan.toml (an old repo
    line goes), and each recorded commit old -> new ({old: new}) replaced in its done file."""
    toml = Path(plan_dir) / 'plan.toml'
    text = re.sub(r'(?m)^repo = .*\n', '', toml.read_text(encoding='utf-8'))
    line = f'repo = {json.dumps(str(repo))}\n'
    text = text.replace('[project]\n', '[project]\n' + line, 1) if '[project]\n' in text else \
        text + ('' if text.endswith('\n') else '\n') + '[project]\n' + line
    toml.write_text(text, encoding='utf-8')
    done = Path(plan_dir) / 'done.toml'
    if recorded and done.is_file():
        text = done.read_text(encoding='utf-8')
        for old, new in recorded.items():
            text = text.replace(f'"{old}"', f'"{new}"')
        done.write_text(text, encoding='utf-8')
    return plan_dir


# ---------------------------------------------------------------- the test case

class PlanTestCase(unittest.TestCase):
    maxDiff = None
    history = None              # HistoryCase: the class's scratch history

    def tempdir(self):
        """A new temporary folder, removed after the test."""
        d = Path(tempfile.mkdtemp(prefix='plantest-'))
        self.addCleanup(shutil.rmtree, d, True)
        return d

    def fixture(self, name, parent=None, dest_name=None):
        """A copy of tests/fixtures/<name> in a temporary folder (or under parent); returns the copy's path."""
        dst = Path(parent or self.tempdir()) / (dest_name or name)
        shutil.copytree(FIXTURES / name, dst)
        return dst

    def plan(self, plan_dir, *args, tool=PLAN_PY, cwd=None, env=None, timeout=TIMEOUT):
        """plan.py or convert/notes.py on a plan folder, in this process (call_plan: the same working folder and
        environment as the command line); any other tool, such as a copy of plan.py, as a separate process."""
        if Path(tool) in (PLAN_PY, CONVERT_NOTES):
            return call_plan(plan_dir, *args, tool=tool, cwd=cwd, env=env)
        return run_plan(plan_dir, *args, tool=tool, cwd=cwd, env=env, timeout=timeout)

    def cli(self, plan_dir, *args, **kw):
        """The tool as a separate process (run_plan): for the tests where the command line itself is under test."""
        return run_plan(plan_dir, *args, **kw)

    def linked(self, name, history):
        """A copy of a fixture pointed at a scratch history (link_plan; T-1 of the done file records its c1)."""
        return link_plan(self.fixture(name), history.repo, {'a1b2c3d': history.one})

    def assertNoTraceback(self, res):
        """No traceback, and no 'internal error' line (plan.py's main() turns an unexpected exception into one)."""
        self.assertNotIn('Traceback (most recent call last)', res.text, res.text)
        self.assertNotIn('internal error', res.text, res.text)

    def assertGolden(self, rel, actual, replace=None):
        """actual (with each key of replace swapped for its value) equals tests/golden/<rel>.
        PLAN_UPDATE_GOLDEN=1 writes the golden instead; list every changed golden in the commit message."""
        for old, new in (replace or {}).items():
            actual = actual.replace(str(old), new)
        path = GOLDEN / rel
        if UPDATE_GOLDEN:
            if not path.exists() or path.read_text(encoding='utf-8') != actual:
                write_atomic(path, actual)
            return
        if not path.exists():
            self.fail(f'golden {path.relative_to(ROOT)} is missing: run the suite with PLAN_UPDATE_GOLDEN=1')
        expected = path.read_text(encoding='utf-8')
        if actual != expected:
            diff = ''.join(difflib.unified_diff(expected.splitlines(True), actual.splitlines(True),
                                                f'golden/{rel}', 'actual'))
            self.fail(f'output differs from golden/{rel} (PLAN_UPDATE_GOLDEN=1 rewrites it):\n{diff}')


_SHARED = {}


def shared(key, build):
    """What build() returns, built once and shared by the test classes that ask for key until their module's tests
    end: build returns (a temporary folder, the value); unittest's module cleanup removes the folder then, and a
    class of a later module that asks for the same key gets a fresh build."""
    if key not in _SHARED:
        folder, value = build()
        _SHARED[key] = value
        unittest.addModuleCleanup(_unshare, key, folder)
    return _SHARED[key]


def _unshare(key, folder):
    _SHARED.pop(key, None)
    shutil.rmtree(folder, ignore_errors=True)


class HistoryCase(PlanTestCase):
    """A PlanTestCase whose class shares one scratch history (scratch_history, built once in setUpClass):
    cls.history, and cls.a, cls.b, the short shas of c2 and c3 (T-2's commits)."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.history_root = Path(tempfile.mkdtemp(prefix='plantest-history-'))
        cls.history = scratch_history(cls.history_root)
        cls.a, cls.b = cls.history.two[:7], cls.history.three[:7]

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.history_root, ignore_errors=True)
        super().tearDownClass()
