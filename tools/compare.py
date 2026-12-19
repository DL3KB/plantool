#!/usr/bin/env python3
"""Run two plan tool files side by side on one plan folder and compare what they print.

    python3 -I tools/compare.py --old TOOL --new TOOL --plan DIR [--config FILE] [--paths FILE] [--out DIR]

Both tool files (two versions of plan.py, say a baseline and a release) get the same read commands on DIR, as
`python3 -I TOOL --plan DIR <command>` would run them (the new tool also gets `--config FILE` when it is given):
  check; ready --all; brief <step> for every steps/<step>.md; run <n> for every [[run]] of stages/*.toml; who <path>
  for every line of --paths (one repository path per line; blank lines and lines starting with # are skipped; without
  --paths, every distinct may_change entry of the step files); graph --out <a folder below --out>.
The two tools run at the same time, each in one process of its own (python3 -I -B, so no bytecode is written; the
plan folder's parent as working folder; no PLAN_* variables): the process loads the tool file once and calls its
main() for each command with sys.argv set as on the command line.

Every call but graph gets one class:
  equal      the same exit code, stdout and stderr;
  superset   the same exit code, and every line the old tool printed is in the new tool's output, in the same order
             (stdout and stderr each), with lines added (+);
  different  anything else: the lines the old tool printed and the new one lacks (- missing; ~ present, but out of
             order), the lines added (+), and the exit codes when they differ.
check's last line is also read as counts ("46 step files, ...; 0 errors, 0 warnings"), each count old against new.
graph is compared by what it wrote: the nodes and edges of its graph.json (the JSON envelope's data, or the top
level), by type, and its dangling edges (an edge whose start or end is no node).

It writes only below --out (default: a new temporary folder; the report names it), each file atomically (a temporary
file, then os.replace): old/ and new/ (each call's stdout as check.txt, ready-all.txt, brief/<step>.txt, run/<n>.txt,
who/<k>.txt and graph.txt, its stderr next to it as <name>.err when there is any, and graph/, the files graph wrote),
report.txt (what stdout shows) and compare.json (every call with its arguments, file, class, exit codes and lines).
--out must be new or empty and outside the plan folder. Nothing is written into the plan folder; its files are
compared before and after the calls, and a change is reported.

Exit: 0 every call equal or superset, and the new graph has no dangling edge; 1 a call is different, the new graph
has a dangling edge or none could be read, or the plan folder changed; 2 usage error (nothing written); 4 a tool
could not be run, or Python is older than 3.11.
"""
import sys

if sys.version_info < (3, 11):
    sys.stderr.write('compare.py needs Python 3.11+, found %d.%d.%d\n' % tuple(sys.version_info[:3]))
    sys.exit(4)

import argparse
import collections
import concurrent.futures
import difflib
import hashlib
import json
import os
import re
import subprocess
import tempfile
import tomllib
from pathlib import Path

EXIT_OK, EXIT_DIFFERENT, EXIT_USAGE, EXIT_TOOL = 0, 1, 2, 4
SIDES = ('old', 'new')
FM_RE = re.compile(r'\A\ufeff?\+\+\+[ \t]*\r?\n(.*?)\r?\n\+\+\+[ \t]*(?:\r?\n|\Z)', re.S)    # a step's front matter

# The process that runs one tool: argv[1] the tool file; stdin a JSON list of argument lists; stdout a JSON list of
# [exit code, stdout, stderr], one per call, as the interpreter would give them for `python3 -I <tool> <arguments>`.
RUNNER = r'''
import contextlib, importlib.util, io, json, sys, traceback
tool = sys.argv[1]
calls = json.loads(sys.stdin.read())
spec = importlib.util.spec_from_file_location('compared_tool', tool)
module = importlib.util.module_from_spec(spec)
sys.modules['compared_tool'] = module
with contextlib.redirect_stdout(sys.stderr):        # what it prints as it loads stays out of the results
    spec.loader.exec_module(module)
if not callable(getattr(module, 'main', None)):
    sys.exit(tool + ': no main() to call')
results = []
for argv in calls:
    out, err = io.StringIO(), io.StringIO()
    sys.argv = [tool] + argv
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            code = module.main()
        except SystemExit as e:
            code = e.code
        except Exception as e:
            traceback.print_exception(type(e), e, e.__traceback__.tb_next)
            code = 1
        if code is None:
            code = 0
        elif not isinstance(code, int):
            print(code, file=sys.stderr)
            code = 1
    results.append([code, out.getvalue(), err.getvalue()])
sys.__stdout__.write(json.dumps(results))
'''


class UsageError(Exception):
    """A wrong argument: exit 2, nothing written."""


class ToolError(Exception):
    """A tool could not be run: exit 4."""


# ---------------------------------------------------------------- the calls

def natural_key(text):
    """T-2 before T-10."""
    return [int(part) if part.isdigit() else part for part in re.split(r'(\d+)', text)]


def front_matter(path):
    """A step file's front matter, or {} when it has none or it does not parse (the tools report those)."""
    try:
        m = FM_RE.match(path.read_text(encoding='utf-8'))
        return tomllib.loads(m.group(1).replace('\r\n', '\n')) if m else {}
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError):
        return {}


def plan_calls(plan, paths=None):
    """The read commands for both tools, in a fixed order, each as (argument list, output file name): check, ready
    --all, brief of every step file, run of every run the stages list, who of every path (default: every distinct
    may_change entry of the step files). graph comes last and is added by the caller (its --out differs per tool)."""
    steps = sorted((p for p in (plan / 'steps').glob('*.md') if p.is_file()), key=lambda p: natural_key(p.stem))
    runs = set()
    for p in sorted((plan / 'stages').glob('*.toml')):
        try:
            data = tomllib.loads(p.read_text(encoding='utf-8'))
        except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError):
            continue
        runs.update(r['id'] for r in data.get('run', []) if isinstance(r, dict) and type(r.get('id')) is int)
    if paths is None:
        paths = sorted({g for p in steps for g in front_matter(p).get('may_change', []) if isinstance(g, str)})
    width = max(3, len(str(len(paths))))
    return ([(['check'], 'check.txt'), (['ready', '--all'], 'ready-all.txt')]
            + [(['brief', p.stem], f'brief/{p.stem}.txt') for p in steps]
            + [(['run', str(n)], f'run/{n}.txt') for n in sorted(runs)]
            + [(['who', path], f'who/{str(k).zfill(width)}.txt') for k, path in enumerate(paths, 1)])


def read_paths(path):
    """--paths: one repository path per line; blank lines and lines starting with # are skipped."""
    try:
        lines = Path(path).read_text(encoding='utf-8').splitlines()
    except (OSError, UnicodeDecodeError) as e:
        raise UsageError(f'--paths {path}: cannot read it ({e.__class__.__name__})') from None
    return [line.strip() for line in lines if line.strip() and not line.lstrip().startswith('#')]


def run_tool(tool, calls, cwd):
    """Every call of one tool in one process: [(exit code, stdout, stderr)]; ToolError when it cannot run."""
    env = {k: v for k, v in os.environ.items() if not k.startswith('PLAN_')}
    try:
        p = subprocess.run([sys.executable, '-I', '-B', '-c', RUNNER, str(tool)], input=json.dumps(calls), cwd=cwd,
                           env=env, capture_output=True, text=True, encoding='utf-8', errors='replace')
    except OSError as e:
        raise ToolError(f'{tool}: cannot start Python: {e}') from None
    try:
        results = json.loads(p.stdout) if p.returncode == 0 else None
    except ValueError:
        results = None
    if not isinstance(results, list) or len(results) != len(calls):
        tail = '\n'.join((p.stderr or p.stdout).strip().splitlines()[-5:])
        raise ToolError(f'{tool}: could not be run (exit {p.returncode}): {tail}')
    return [tuple(r) for r in results]


# ---------------------------------------------------------------- comparing

def compare_lines(old, new):
    """(class, missing, moved, added) of two lists of lines. equal: the same lines. superset: old's lines are in new
    in the same order, added holds the others of new. different: missing are old's lines that new lacks, moved those
    that new holds elsewhere (out of order), added the lines of new that old lacks."""
    if old == new:
        return 'equal', [], [], []
    used, j = set(), 0
    for line in old:                   # old as a subsequence of new: the earliest match of each line
        while j < len(new) and new[j] != line:
            j += 1
        if j == len(new):
            break
        used.add(j)
        j += 1
    else:
        return 'superset', [], [], [line for k, line in enumerate(new) if k not in used]
    lacking, extra = [], []
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, old, new, autojunk=False).get_opcodes():
        if tag in ('delete', 'replace'):
            lacking += old[i1:i2]
        if tag in ('insert', 'replace'):
            extra += new[j1:j2]
    pool = collections.Counter(extra)
    missing, moved = [], []
    for line in lacking:
        if pool[line]:
            pool[line] -= 1
            moved.append(line)
        else:
            missing.append(line)
    taken, added = collections.Counter(moved), []
    for line in extra:
        if taken[line]:
            taken[line] -= 1
        else:
            added.append(line)
    return 'different', missing, moved, added


def compare_call(old, new):
    """One call's result: {class, exit, stdout, stderr}; old and new are (exit code, stdout, stderr)."""
    streams, classes = {}, []
    for k, name in ((1, 'stdout'), (2, 'stderr')):
        cls, missing, moved, added = compare_lines(old[k].splitlines(), new[k].splitlines())
        classes.append(cls)
        streams[name] = {'missing': missing, 'moved': moved, 'added': added}
    if old[0] != new[0] or 'different' in classes:
        cls = 'different'
    else:
        cls = 'superset' if 'superset' in classes else 'equal'
    return {'class': cls, 'exit': {'old': old[0], 'new': new[0]}, **streams}


def check_counts(text):
    """check's counts from its last line that has any: {name: number} ('46 step files' gives 'step files': 46)."""
    for line in reversed(text.splitlines()):
        found = {}
        for part in re.split(r'[,;]', line):
            m = re.fullmatch(r'\s*(\d+) (\D+?)\s*', part)
            if m:
                found[m.group(2)] = int(m.group(1))
        if found:
            return found
    return {}


def graph_counts(folder):
    """graph.json in folder: {nodes, edges, dangling, node_types, edge_types, dangling_edges (the first ten)}, or
    {error} when it is missing or not a graph."""
    path = Path(folder) / 'graph.json'
    try:
        doc = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, UnicodeDecodeError, ValueError) as e:
        return {'error': f'{path.name}: {"missing" if isinstance(e, FileNotFoundError) else "not JSON"}'}
    doc = doc.get('data', doc) if isinstance(doc, dict) else doc
    nodes, edges = (doc.get('nodes'), doc.get('edges')) if isinstance(doc, dict) else (None, None)
    if not isinstance(nodes, list) or not isinstance(edges, list) or not all(
            isinstance(x, dict) for x in nodes + edges):
        return {'error': f'{path.name}: no lists of nodes and edges'}
    ids = {n.get('id') for n in nodes}
    dangling = [e for e in edges if e.get('from') not in ids or e.get('to') not in ids]
    by_type = lambda items: dict(sorted(collections.Counter(str(x.get('type', '')) for x in items).items()))
    return {'nodes': len(nodes), 'edges': len(edges), 'dangling': len(dangling), 'node_types': by_type(nodes),
            'edge_types': by_type(edges),
            'dangling_edges': [f'{e.get("type")}: {e.get("from")} -> {e.get("to")}' for e in dangling[:10]]}


# ---------------------------------------------------------------- files

def write_text(path, text):
    """Write a file atomically: a temporary file in the same folder, then os.replace."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=f'.{path.name}.', suffix='.tmp', dir=path.parent)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8', newline='') as f:
            f.write(text)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def tree_digest(root):
    """{relative path: sha256} of every file below root, hidden ones included."""
    out = {}
    for folder, dirs, files in os.walk(root):
        dirs.sort()
        for name in sorted(files):
            p = Path(folder, name)
            try:
                out[p.relative_to(root).as_posix()] = hashlib.sha256(p.read_bytes()).hexdigest()
            except OSError:
                out[p.relative_to(root).as_posix()] = '?'
    return out


def file_sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def inside(path, folder):
    return path == folder or folder in path.parents


def out_folder(given, plan):
    """--out made ready: new or empty, outside the plan folder; default a new temporary folder."""
    if not given:
        return Path(tempfile.mkdtemp(prefix='compare-'))
    out = Path(given).absolute()
    if inside(out.resolve(), plan.resolve()):
        raise UsageError(f'--out {given}: inside the plan folder; nothing is written there')
    if out.exists() and (not out.is_dir() or any(out.iterdir())):
        raise UsageError(f'--out {given}: {"not a folder" if not out.is_dir() else "not empty"}; give a new or '
                         f'empty folder')
    out.mkdir(parents=True, exist_ok=True)
    return out


# ---------------------------------------------------------------- the report

def count_text(counts):
    return ', '.join(f'{name} {n}' for name, n in counts.items())


def counts_line(old, new):
    """check's counts compared: the equal ones, the changed ones and those only one side has."""
    parts = []
    same = {k: v for k, v in old.items() if new.get(k) == v}
    changed = [f'{k} {old[k]} -> {new[k]}' for k in old if k in new and new[k] != old[k]]
    for label, text in (('equal', count_text(same)), ('changed', ', '.join(changed)),
                        ('only old', count_text({k: v for k, v in old.items() if k not in new})),
                        ('only new', count_text({k: v for k, v in new.items() if k not in old}))):
        if text:
            parts.append(f'{label}: {text}')
    return 'counts: ' + ('; '.join(parts) or 'none')


def plural(n, word):
    return f'{n} {word}' + 's' * (n != 1)


def graph_line(name, g):
    """One tool's graph in a line: its nodes by type, its edges and dangling edges (and graph's exit code when it is
    not 0)."""
    code = f' (graph exit {g["exit"]})' if g.get('exit') else ''
    if 'error' in g:
        return f'{name}: {g["error"]}{code}'
    types = ', '.join(f'{n} {t}' for t, n in g['node_types'].items())
    return (f'{name}: {plural(g["nodes"], "node")}' + (f' ({types})' if types else '')
            + f', {plural(g["edges"], "edge")}, {g["dangling"]} dangling{code}')


def report_lines(head, rows, counts, graphs, changed):
    lines = list(head) + ['']
    for row in rows:
        r = row['result']
        if r['class'] == 'equal':
            continue
        what = [f'exit {r["exit"]["old"]} -> {r["exit"]["new"]}'] if r['exit']['old'] != r['exit']['new'] else []
        for name in ('stdout', 'stderr'):
            s, where = r[name], '' if name == 'stdout' else ' on stderr'
            for key, word in (('missing', 'missing'), ('moved', 'out of order'), ('added', 'added')):
                if s[key]:
                    what.append(f'{plural(len(s[key]), "line")} {word}{where}')
        lines.append(f'{" ".join(row["args"])}: {r["class"]} ({", ".join(what)})')
        for name in ('stdout', 'stderr'):
            tag = '' if name == 'stdout' else '[stderr] '
            for key, mark in (('missing', '-'), ('moved', '~'), ('added', '+')):
                lines += [f'  {tag}{mark} {line}' for line in r[name][key]]
        if row['args'] == ['check']:
            lines.append('  ' + counts_line(*counts))
    lines.append('graph:')
    lines += ['  ' + graph_line(side, graphs[side]) for side in SIDES]
    dangling = graphs['new'].get('dangling_edges', [])
    lines += [f'  dangling in new: {e}' for e in dangling]
    tally = collections.Counter(row['result']['class'] for row in rows)
    new_graph = graphs['new']
    graph_state = (new_graph['error'] if 'error' in new_graph else 'no dangling edge' if not new_graph['dangling']
                   else plural(new_graph['dangling'], 'dangling edge'))
    lines += ['', f'{plural(len(rows), "call")}: {tally["equal"]} equal, {tally["superset"]} superset, '
                  f'{tally["different"]} different; the new graph: {graph_state}; the plan folder: '
                  + (f'CHANGED ({", ".join(changed[:5])}{", ..." if len(changed) > 5 else ""})' if changed
                     else 'unchanged')]
    return lines


# ---------------------------------------------------------------- main

def parse_args(argv):
    ap = argparse.ArgumentParser(prog='compare.py', description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--old', required=True, help='the old tool file (for instance a baseline plan.py)')
    ap.add_argument('--new', required=True, help='the new tool file')
    ap.add_argument('--plan', required=True, help='the plan folder both tools read')
    ap.add_argument('--config', help='a configuration file for the new tool (passed as --config)')
    ap.add_argument('--paths', help='a file of repository paths for who, one per line (default: the may_change '
                                    'entries of the step files)')
    ap.add_argument('--out', help='a new or empty folder for the outputs (default: a new temporary folder)')
    return ap.parse_args(argv)


def main(argv=None):
    try:
        args = parse_args(argv)
    except SystemExit as e:
        return e.code if isinstance(e.code, int) else EXIT_USAGE
    try:
        return compare(args)
    except UsageError as e:
        print(f'compare.py: {e}', file=sys.stderr)
        return EXIT_USAGE
    except ToolError as e:
        print(f'compare.py: {e}', file=sys.stderr)
        return EXIT_TOOL


def compare(args):
    tools = {side: Path(getattr(args, side)).absolute() for side in SIDES}
    for side, tool in tools.items():
        if not tool.is_file():
            raise UsageError(f'--{side} {getattr(args, side)}: no such file')
    plan = Path(args.plan).absolute()
    if not plan.is_dir():
        raise UsageError(f'--plan {args.plan}: no such folder')
    config = Path(args.config).absolute() if args.config else None
    if config and not config.is_file():
        raise UsageError(f'--config {args.config}: no such file')
    paths = read_paths(args.paths) if args.paths else None
    out = out_folder(args.out, plan)

    calls = plan_calls(plan, paths)
    argvs = {}
    for side in SIDES:
        extra = ['--config', str(config)] if side == 'new' and config else []
        argvs[side] = [['--plan', str(plan)] + extra + args_ for args_, _ in calls]
        argvs[side].append(['--plan', str(plan)] + extra + ['graph', '--out', str(out / side / 'graph')])
    before = tree_digest(plan)
    with concurrent.futures.ThreadPoolExecutor(max_workers=len(SIDES)) as pool:
        futures = {side: pool.submit(run_tool, tools[side], argvs[side], plan.parent) for side in SIDES}
        results = {side: futures[side].result() for side in SIDES}
    after = tree_digest(plan)
    changed = sorted(k for k in before.keys() | after.keys() if before.get(k) != after.get(k))

    rows = []
    for k, (args_, name) in enumerate(calls):
        for side in SIDES:
            code, stdout, stderr = results[side][k]
            write_text(out / side / name, stdout)
            if stderr:
                write_text(out / side / (name[:-4] + '.err'), stderr)
        rows.append({'args': args_, 'file': name, 'result': compare_call(results['old'][k], results['new'][k])})
    graphs = {}
    for side in SIDES:
        code, stdout, stderr = results[side][-1]
        write_text(out / side / 'graph.txt', stdout)
        if stderr:
            write_text(out / side / 'graph.err', stderr)
        graphs[side] = graph_counts(out / side / 'graph')
        graphs[side]['exit'] = code
    counts = (check_counts(results['old'][0][1]), check_counts(results['new'][0][1]))

    head = [f'compare.py: old {tools["old"]} (sha256 {file_sha(tools["old"])[:12]}), new {tools["new"]} (sha256 '
            f'{file_sha(tools["new"])[:12]})',
            f'plan {plan}' + (f'; the new tool with --config {config}' if config else '')
            + (f'; who for {len(paths)} paths of {args.paths}' if paths is not None else
               '; who for the may_change entries'),
            f'outputs in {out}']
    lines = report_lines(head, rows, counts, graphs, changed)
    text = '\n'.join(lines) + '\n'
    tally = collections.Counter(row['result']['class'] for row in rows)
    doc = {'schema': 'compare/1',
           'old': {'tool': str(tools['old']), 'sha256': file_sha(tools['old'])},
           'new': {'tool': str(tools['new']), 'sha256': file_sha(tools['new'])},
           'plan': str(plan), 'config': str(config) if config else None, 'paths': args.paths, 'out': str(out),
           'summary': {'calls': len(rows), 'equal': tally['equal'], 'superset': tally['superset'],
                       'different': tally['different']},
           'calls': [{'args': row['args'], 'file': row['file'], **row['result']} for row in rows],
           'check_counts': {'old': counts[0], 'new': counts[1]},
           'graph': graphs, 'plan_changed': changed}
    write_text(out / 'compare.json', json.dumps(doc, ensure_ascii=False, indent=1) + '\n')
    write_text(out / 'report.txt', text)
    sys.stdout.write(text)
    bad_graph = 'error' in graphs['new'] or graphs['new']['dangling'] > 0
    return EXIT_DIFFERENT if tally['different'] or bad_graph or changed else EXIT_OK


if __name__ == '__main__':
    sys.exit(main())
