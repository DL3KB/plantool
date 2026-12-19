#!/usr/bin/env python3
"""Fill the git-ignored tests/local/ with a real project's data, for regression tests that stay local.

SRC (default: handoff/src under the repository root) is read only. Its parts are found by their structure; the
options name them instead:
  <x>/plan/          the plan folder (it holds decisions.toml); exactly one such folder one level below SRC
  <x>/tools/plan.py  the baseline tool (v0) that checks it; exactly one
  <name>.txt         the commit log as '@@commit <sha>' records (git log --name-status; its '#' header says how it
                     was made); exactly one directly in SRC
  <folder>/          the run scripts, named <prefix>-run<N>.js; --runs picks them by N (default 3,5,6,7)

It writes only these paths in DEST (default: tests/local/):
  real-plan/         the plan folder without history.md, .history/, archive/, graph/, .git/ and .DS_Store files;
                     mirrored: a file that is not in the source goes
  real-commits.txt   the commit log, verbatim
  run-scripts/<name> each picked run script, verbatim
  v0/plan.py         the baseline tool, verbatim
  v0-golden/         the baseline's output on real-plan, mirrored: index.json lists every call (its arguments,
                     exit code, stderr and stdout file); the calls are check, ready, ready --all, brief of every
                     step file, run of every run, and who of every distinct may_change entry
  __init__.py        only when it is missing: it makes tests/local/ a package, so that
                     python3 -I -m unittest discover -s tests runs the local tests
Nothing else in DEST is read, written or removed (real.plan.toml, real-plan.expected and the local test modules
are written by hand). A second run gives identical bytes. Exit codes: 0 done; 2 usage error, or SRC is not as
described (then nothing is written).
"""
import sys

if sys.version_info < (3, 11):
    sys.exit('fill_local.py needs Python 3.11+, found %d.%d.%d' % tuple(sys.version_info[:3]))

import argparse
import contextlib
import functools
import importlib.util
import io
import itertools
import json
import os
import re
import tempfile
import tomllib
import traceback
import warnings
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_SRC = ROOT / 'handoff' / 'src'
DEFAULT_DEST = ROOT / 'tests' / 'local'
DEFAULT_RUNS = '3,5,6,7'

LEAVE_OUT_TOP = frozenset({'history.md', '.history', 'archive', 'graph', '.git'})   # top level of the plan folder
LEAVE_OUT_ANY = frozenset({'.DS_Store'})                                              # at any depth
FM_RE = re.compile(r'\A\+\+\+[ \t]*\n(.*?)\n\+\+\+[ \t]*\n?(.*)\Z', re.S)            # a step file's front matter
SCRIPT_RE = re.compile(r'^.+-run(\d+)\.js$')
INIT_TEXT = ('"""Local tests on a real project\'s data (git-ignored). tools/fill_local.py fills this folder;\n'
             'tests/test_local.py describes it."""\n')

# The baseline's read commands that never change the plan object they load (checked by reading its code); during a
# batch they share one loaded plan. check records its findings on the plan, so it always gets a fresh one.
SHARED_READS = frozenset({'ready', 'brief', 'run', 'who'})
_module_ids = itertools.count(1)


class SourceError(Exception):
    """SRC is not as described, or an option names something that is not there: exit 2."""


# ---------------------------------------------------------------- finding the parts of SRC

def rel(path, base):
    try:
        return Path(path).relative_to(base).as_posix()
    except ValueError:
        return str(path)


def exactly_one(found, what, base, option):
    if len(found) != 1:
        names = ', '.join(rel(p, base) for p in found) or 'none'
        raise SourceError(f'{base}: expected exactly one {what}, found {len(found)}: {names} (name it with {option})')
    return found[0]


def is_commit_log(path):
    """A text file whose first line after its '#' header starts a '@@commit <sha>' record."""
    try:
        with open(path, encoding='utf-8') as f:
            for line in f:
                if not line.startswith('#'):
                    return line.startswith('@@commit ')
    except (OSError, UnicodeDecodeError):
        return False
    return False


def run_number(path):
    m = SCRIPT_RE.match(path.name)
    return int(m.group(1)) if m else None


def find_inputs(src, opts):
    """(plan folder, tool, commit log, [run scripts]) inside src, or as the options name them."""
    if opts.plan_dir:
        plan = Path(opts.plan_dir)
        if not (plan / 'decisions.toml').is_file():
            raise SourceError(f'{plan}: not a plan folder (no decisions.toml)')
    else:
        plan = exactly_one(sorted(p.parent for p in src.glob('*/plan/decisions.toml') if p.is_file()),
                           '<x>/plan/decisions.toml', src, '--plan-dir')
    if opts.tool:
        tool = Path(opts.tool)
        if not tool.is_file():
            raise SourceError(f'{tool}: no such file')
    else:
        tool = exactly_one(sorted(p for p in src.glob('*/tools/plan.py') if p.is_file()),
                           '<x>/tools/plan.py', src, '--tool')
    if opts.log:
        log = Path(opts.log)
        if not is_commit_log(log):
            raise SourceError(f'{log}: not a commit log (no @@commit record after its # header)')
    else:
        log = exactly_one(sorted(p for p in src.glob('*.txt') if p.is_file() and is_commit_log(p)),
                          'commit log (*.txt with @@commit records)', src, '--log')
    if opts.scripts:
        folder = Path(opts.scripts)
        if not folder.is_dir():
            raise SourceError(f'{folder}: no such folder')
    else:
        folder = exactly_one(sorted({p.parent for p in src.glob('*/*.js') if p.is_file() and run_number(p)}),
                             'folder of run scripts (<prefix>-run<N>.js)', src, '--scripts')
    try:
        wanted = [int(n) for n in opts.runs.split(',') if n.strip()]
    except ValueError:
        raise SourceError(f'--runs {opts.runs!r}: numbers separated by commas, such as {DEFAULT_RUNS}') from None
    scripts = []
    for n in wanted:
        hits = sorted(p for p in folder.glob('*.js') if p.is_file() and run_number(p) == n)
        scripts.append(exactly_one(hits, f'run script for run {n}', folder, '--scripts or --runs'))
    return plan.resolve(), tool.resolve(), log.resolve(), [p.resolve() for p in scripts]


# ---------------------------------------------------------------- the copies

def plan_files(plan):
    """{relative path: bytes} of the plan folder's regular files (links are skipped), without the left-out names."""
    files = {}
    for dirpath, dirnames, filenames in os.walk(plan):
        here = Path(dirpath)
        top = here == plan
        dirnames[:] = sorted(d for d in dirnames
                             if d not in LEAVE_OUT_ANY and not (top and d in LEAVE_OUT_TOP)
                             and not os.path.islink(os.path.join(dirpath, d)))
        for name in sorted(filenames):
            p = here / name
            if name in LEAVE_OUT_ANY or (top and name in LEAVE_OUT_TOP) or p.is_symlink() or not p.is_file():
                continue
            files[p.relative_to(plan).as_posix()] = p.read_bytes()
    return files


def write_file(path, data):
    """Write bytes atomically and durably, only when they differ: a temporary file, flushed and fsynced, then
    os.replace, then the folder fsynced (as plan.py's write_text_atomic); True when written."""
    path = Path(path)
    if path.is_file() and not path.is_symlink() and path.read_bytes() == data:
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix='.' + path.name + '.', suffix='.tmp')
    try:
        with os.fdopen(fd, 'wb') as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp, 0o644)
        os.replace(tmp, path)
    except BaseException:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(tmp)
        raise
    with contextlib.suppress(OSError):
        dfd = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(dfd)
        finally:
            os.close(dfd)
    return True


def mirror(folder, files):
    """Make folder hold exactly files ({relative path: bytes}); returns (written, removed)."""
    folder = Path(folder)
    written = 0
    for name, data in sorted(files.items()):
        target = folder / name
        for parent in reversed(target.relative_to(folder).parents):       # a file where a folder must go
            p = folder / parent
            if p != folder and (p.is_symlink() or (p.exists() and not p.is_dir())):
                p.unlink()
        if target.is_dir() and not target.is_symlink():
            remove_tree(target)
        written += write_file(target, data)
    removed = 0
    for dirpath, dirnames, filenames in os.walk(folder, topdown=False):
        here = Path(dirpath)
        for name in filenames + [d for d in dirnames if os.path.islink(os.path.join(dirpath, d))]:
            p = here / name
            if p.relative_to(folder).as_posix() not in files:
                p.unlink()
                removed += 1
        if here != folder and not any(here.iterdir()):
            here.rmdir()
    return written, removed


def remove_tree(folder):
    for dirpath, dirnames, filenames in os.walk(folder, topdown=False):
        for name in filenames + [d for d in dirnames if os.path.islink(os.path.join(dirpath, d))]:
            os.unlink(os.path.join(dirpath, name))
        os.rmdir(dirpath)


# ---------------------------------------------------------------- the baseline's goldens

def front_matter(path):
    """A step file's front matter, or {} when it has none or it does not parse (the tool reports those)."""
    try:
        m = FM_RE.match(path.read_text(encoding='utf-8'))
        return tomllib.loads(m.group(1)) if m else {}
    except (UnicodeDecodeError, tomllib.TOMLDecodeError):
        return {}


def golden_calls(plan):
    """The calls whose output the goldens keep, in a fixed order."""
    steps = sorted(p for p in (plan / 'steps').glob('*.md') if p.is_file())
    runs, globs = set(), set()
    for p in sorted((plan / 'stages').glob('*.toml')):
        try:
            data = tomllib.loads(p.read_text(encoding='utf-8'))
        except (tomllib.TOMLDecodeError, UnicodeDecodeError):
            continue
        runs.update(r['id'] for r in data.get('run', []) if isinstance(r, dict) and type(r.get('id')) is int)
    for p in steps:
        entries = front_matter(p).get('may_change', [])
        if isinstance(entries, list):
            globs.update(g for g in entries if isinstance(g, str))
    return ([['check'], ['ready'], ['ready', '--all']] + [['brief', p.stem] for p in steps]
            + [['run', str(n)] for n in sorted(runs)] + [['who', g] for g in sorted(globs)])


def golden_names(calls):
    """The stdout file of each call: check.txt, ready-all.txt, brief/<step>.txt, run/<n>.txt, who/<k>.txt."""
    width = max(3, len(str(sum(1 for c in calls if c[0] == 'who'))))
    k, names = 0, []
    for args in calls:
        if args[0] == 'brief':
            names.append(f'brief/{args[1]}.txt')
        elif args[0] == 'run':
            names.append(f'run/{args[1]}.txt')
        elif args[0] == 'who':
            k += 1
            names.append(f'who/{str(k).zfill(width)}.txt')
        else:
            names.append('-'.join(a.lstrip('-') for a in args) + '.txt')
    return names


def load_tool(path):
    """The tool file as a module of its own; its main() does not run (it sits behind the __main__ guard)."""
    name = f'_fill_local_tool_{next(_module_ids)}'
    spec = importlib.util.spec_from_file_location(name, str(path))
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    saved = sys.dont_write_bytecode
    sys.dont_write_bytecode = True                    # no __pycache__/ next to the tool
    try:
        spec.loader.exec_module(module)
    except BaseException:
        sys.modules.pop(name, None)
        raise
    finally:
        sys.dont_write_bytecode = saved
    return module


def share_loads(module, state):
    """Speed for a batch of the baseline's read commands: one loaded plan per folder for SHARED_READS, and a memo
    for its pure glob translator. A tool without these names runs unchanged."""
    plan_class = getattr(module, 'Plan', None)
    if isinstance(plan_class, type):
        loaded = {}

        def plan(root, *more, **kw):
            if state['cmd'] not in SHARED_READS or more or kw:
                return plan_class(root, *more, **kw)
            key = os.path.abspath(root)
            if key not in loaded:
                loaded[key] = plan_class(root)
            return loaded[key]
        module.Plan = plan
    glob_rx = getattr(module, 'glob_rx', None)
    if callable(glob_rx):
        module.glob_rx = functools.lru_cache(maxsize=None)(glob_rx)


def exit_status(value, err):
    """What the interpreter makes of sys.exit(value): None is 0, an int is itself, anything else is printed, 1."""
    if value is None:
        return 0
    if isinstance(value, int):
        return int(value)
    print(value, file=err)
    return 1


def neutral(text, tool, plan):
    """The tool's and the plan's paths, should the tool print them, as <TOOL> and <PLAN>: goldens hold no path of
    this machine and do not depend on DEST."""
    return text.replace(str(tool), '<TOOL>').replace(str(plan), '<PLAN>')


def run_tool(tool, plan, calls):
    """Run `python3 -I <tool> --plan <plan> <args>` for every args in calls inside this process; returns a
    (exit code, stdout, stderr) per call, as the command line gives them (see neutral(); a traceback starts at the
    tool's main()). The tool is loaded once, and share_loads() saves the reloading of the plan."""
    tool, plan = Path(tool).resolve(), Path(plan).resolve()
    module = load_tool(tool)
    state = {'cmd': None}
    results = []
    try:
        share_loads(module, state)
        for args in calls:
            out, err = io.StringIO(), io.StringIO()
            saved = sys.argv
            sys.argv = [str(tool), '--plan', str(plan)] + [str(a) for a in args]
            state['cmd'] = str(args[0]) if args else None
            code = 0
            try:
                with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err), warnings.catch_warnings():
                    warnings.simplefilter('ignore', ResourceWarning)
                    try:
                        module.main()
                    except SystemExit as e:
                        code = exit_status(e.code, err)
                    except Exception as e:                    # as the interpreter would: a traceback and 1
                        traceback.print_exception(type(e), e, e.__traceback__.tb_next)
                        code = 1
            finally:
                sys.argv = saved
            results.append((code, neutral(out.getvalue(), tool, plan), neutral(err.getvalue(), tool, plan)))
    finally:
        sys.modules.pop(module.__name__, None)
    return results


def golden_files(tool, plan):
    """{relative path: bytes} of v0-golden/: index.json and one stdout file per call."""
    calls = golden_calls(plan)
    names = golden_names(calls)
    results = run_tool(tool, plan, calls)
    files, index = {}, []
    for args, name, (code, out, err) in zip(calls, names, results):
        files[name] = out.encode('utf-8')
        index.append({'args': args, 'exit': code, 'stdout': name, 'stderr': err})
    text = ('{\n "tool": "v0/plan.py",\n "plan": "real-plan",\n "calls": [\n'      # paths relative to DEST
            + ',\n'.join('  ' + json.dumps(c, ensure_ascii=False) for c in index) + '\n ]\n}\n')
    files['index.json'] = text.encode('utf-8')
    return files, results


# ---------------------------------------------------------------- main

def inside(path, folder):
    return path == folder or folder in path.parents


def main(argv=None):
    ap = argparse.ArgumentParser(prog='fill_local.py', description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('src', nargs='?', default=str(DEFAULT_SRC), help='source folder (default: %(default)s)')
    ap.add_argument('--dest', default=str(DEFAULT_DEST), help='folder to fill (default: %(default)s)')
    ap.add_argument('--plan-dir', help='the plan folder, instead of the one found in SRC')
    ap.add_argument('--tool', help='the baseline plan.py, instead of the one found in SRC')
    ap.add_argument('--log', help='the commit log, instead of the one found in SRC')
    ap.add_argument('--scripts', help='the folder of run scripts, instead of the one found in SRC')
    ap.add_argument('--runs', default=DEFAULT_RUNS, help='the run scripts to copy, by run number (default: '
                                                         '%(default)s)')
    opts = ap.parse_args(argv)
    src, dest = Path(opts.src), Path(opts.dest)
    try:
        if not src.is_dir() and not (opts.plan_dir and opts.tool and opts.log and opts.scripts):
            raise SourceError(f'{src}: no such folder')
        plan, tool, log, scripts = find_inputs(src, opts)
        dest = dest.resolve()
        for out in (dest / 'real-plan', dest / 'v0-golden'):           # the two mirrored folders
            if out.is_symlink() or (out.exists() and not out.is_dir()):
                raise SourceError(f'{out}: in the way (not a folder)')
            for source in (plan, tool, log, *scripts):
                if inside(source, out) or inside(out, source):
                    raise SourceError(f'{out} and {source} overlap: choose another --dest')
    except SourceError as e:
        print(f'fill_local.py: {e}', file=sys.stderr)
        return 2
    base = src.resolve()
    print(f'source {base}: plan {rel(plan, base)}, tool {rel(tool, base)}, log {rel(log, base)}, run scripts '
          + ', '.join(rel(p, base) for p in scripts))
    dest.mkdir(parents=True, exist_ok=True)
    files = plan_files(plan)
    w, r = mirror(dest / 'real-plan', files)
    print(f'real-plan/         {len(files)} files, {w} written, {r} removed')
    w = write_file(dest / 'real-commits.txt', log.read_bytes())
    print(f'real-commits.txt   {"written" if w else "unchanged"}')
    w = sum(write_file(dest / 'run-scripts' / p.name, p.read_bytes()) for p in scripts)
    print(f'run-scripts/       {len(scripts)} files, {w} written')
    w = write_file(dest / 'v0' / 'plan.py', tool.read_bytes())
    print(f'v0/plan.py         {"written" if w else "unchanged"}')
    goldens, results = golden_files(dest / 'v0' / 'plan.py', dest / 'real-plan')
    w, r = mirror(dest / 'v0-golden', goldens)
    codes = sorted({c for c, _, _ in results})
    print(f'v0-golden/         {len(results)} calls (exit codes {", ".join(map(str, codes)) or "-"}), {w} written, '
          f'{r} removed')
    init = dest / '__init__.py'
    if init.exists() or init.is_symlink():
        print('__init__.py        kept')
    else:
        write_file(init, INIT_TEXT.encode('utf-8'))
        print('__init__.py        written')
    return 0


if __name__ == '__main__':
    sys.exit(main())
