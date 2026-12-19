"""Valid TOML of the wrong shape (PT-7: a finding, never a traceback). Every key of a stage, a run, a decision, an
external, a done entry and a step is set in turn to a value of each TOML type (5, "x", [], [1], [["x"]], {a = 1},
true),
and every read command runs on each such plan, as text and as JSON: no exception, an exit code of the command's
documented set (PLAN.md section 5.4), and on exit 0 or 1 with --json one JSON document in the plan/1 envelope (the
run 1 review's SAF-1, SAF-2, BEH-2 and BEH-3: 18 such plans crashed 114 of 1,760 commands). A value of the wrong type
is check's finding (E-FIELD-TYPE, E-STAGE-FIELD, ...); the other commands answer with what they can read, and their
JSON shows such a value as it is.

The plan is rich-sample with an externals.toml (a start external that stage A and T-3 need, a gate T-3 lists), a
done.toml (T-0, the first step of run 1, which T-1 depends on) and T-3 holding every optional field; it is built from
its tables here. Each
variant changes one file of one plan folder and puts it back afterwards; check runs on a load of its own, the other
commands share one load (they only read it), check --json last."""
import contextlib
import io
import json
import shutil
import tempfile
import tomllib
import unittest
from pathlib import Path

from plantest import FIXTURES, PLAN_PY, PlanTestCase, call_plan, load_module, plan_args

PLAN = load_module(PLAN_PY)
VALUES = (5, 'x', [], [1], [['x']], {'a': 1}, True)
# Every read command, with the exit codes PLAN.md section 5.4 allows it; check --json comes last (see above).
CALLS = [(('ready',), (0,)), (('ready', '--all'), (0,)), (('ready', '--all', '--json'), (0,)),
         (('ready', '--run', '1'), (0, 2)), (('ready', '--run', '2', '--json'), (0, 2)), (('run', '1'), (0, 2)),
         (('run', '2'), (0, 2)), (('run', '1', '--json'), (0, 2)), (('who', 'Assets/Beacon/Gulls/Gull.cs'), (0,)),
         (('who', 'Docs/Harbor.md', '--json'), (0,)), (('deps', 'T-3'), (0, 1)), (('deps', 'T-4', '--json'), (0, 1)),
         (('affects', 'D4'), (0, 1)), (('affects', 'D3', '--json'), (0, 1)), (('affects', 'parts'), (0, 1)),
         (('affects', 'OC-1', '--json'), (0, 1)), (('affects', 'T-0'), (0, 1)), (('graph',), (0,)),
         (('graph', '--json'), (0,)), (('graph', '--mermaid'), (0,)), (('times', '--source', 'events'), (0,)),
         (('times', '--source', 'events', '--by-kind', '--remaining'), (0,)), (('status', '--source', 'events'), (0,)),
         (('status', '--source', 'events', '--json'), (0,)), (('decisions',), (0,)),
         (('decisions', '--open', '--json'), (0,)), (('tests-for', 'Assets/Beacon/Gulls/Gull.cs', 'T-3.meta'), (0,)),
         (('tests-for', 'Docs/Harbor.md', '--json'), (0,))]
CALLS += [(('brief', s), (0, 1, 2)) for s in ('T-1', 'T-2', 'REV-1', 'T-3', 'T-4')]
CALLS += [(('brief', 'T-3', '--json'), (0, 1, 2)), (('brief', 'T-4', '--json'), (0, 1, 2))]
CHECKS = [(('check',), (0, 1)), (('check', '--json'), (0, 1))]
WAITING = [(('brief', 'T-3'), (0, 1, 2)), (('brief', 'T-3', '--json'), (0, 1, 2)),
           (('status', '--source', 'events', '--json'), (0,)), (('resume', 'T-3'), (0,))]
ENVELOPE = ['schema', 'command', 'ok', 'errors', 'warnings', 'data']


def toml(v):
    """A TOML value as text: strings as JSON writes them (valid TOML basic strings for these texts)."""
    if isinstance(v, bool):
        return 'true' if v else 'false'
    if isinstance(v, str):
        return json.dumps(v, ensure_ascii=False)
    if isinstance(v, list):
        return '[' + ', '.join(toml(x) for x in v) + ']'
    if isinstance(v, dict):
        return '{ ' + ', '.join(f'{k} = {toml(x)}' for k, x in v.items()) + ' }'
    return repr(v)


def text_of(content):
    """A file's text: a step (front matter, text), a TOML file {key: [table, ...] or value}, or text as it is."""
    if isinstance(content, tuple):
        return '+++\n' + ''.join(f'{k} = {toml(v)}\n' for k, v in content[0].items()) + '+++\n' + content[1]
    if isinstance(content, dict):
        arrays = {k: v for k, v in content.items() if isinstance(v, list) and v and all(isinstance(x, dict) for x in v)}
        return ''.join(f'{k} = {toml(v)}\n' for k, v in content.items() if k not in arrays) + ''.join(
            f'[[{k}]]\n' + ''.join(f'{f} = {toml(x)}\n' for f, x in e.items()) + '\n' for k, v in arrays.items()
            for e in v)
    return content


def base():
    """The plan as {file: content} (see text_of)."""
    src = FIXTURES / 'rich-sample'
    files = {p.relative_to(src).as_posix(): p.read_text(encoding='utf-8') for p in sorted(src.rglob('*'))
             if p.is_file()}
    for rel in [r for r in files if r.startswith('steps/')]:
        _, fm, text = files[rel].split('+++\n', 2)
        files[rel] = (tomllib.loads(fm), text)
    files['decisions.toml'] = {'decision': tomllib.loads(files['decisions.toml'])['decision']}
    files['decisions.toml']['decision'][3].update(aliases=['W4'], decided_by='developer')
    stage = tomllib.loads(files['stages/A.toml'])
    stage['stage'][0].update(needs=['parts'], gates=[])
    stage['run'][0]['steps'].insert(0, 'T-0')
    files['stages/A.toml'] = stage
    files['externals.toml'] = {'external': [
        {'id': 'parts', 'title': 'The lamp parts', 'kind': 'resource', 'status': 'met', 'mode': 'start',
         'since': '2026-01-02', 'met_on': '2026-01-04', 'note': 'delivered'},
        {'id': 'paint-ok', 'title': 'The paint approval', 'kind': 'approval', 'status': 'open', 'mode': 'gate'}]}
    files['done.toml'] = {'step': [{'id': 'T-0', 'title': 'The old lamp', 'status': 'done', 'commit': 'abc1234',
                                    'kind': 'build', 'hours': [1.0, 2.0], 'stage': 'A', 'run': 1,
                                    'replaced_by': 'T-1'}]}
    files['steps/T-3.md'][0].update(needs=['parts'], gates=['paint-ok'], replaced_by='T-4',
                                    wait={'on': 'D4', 'note': 'until the gulls are approved'})
    files['steps/T-1.md'][0]['depends_on'].append('T-0')        # brief T-1 shows the done entry's fields
    return files


def variants(files):
    """(name, file, its changed content) for each key of each table set to each value of VALUES that differs from
    its own."""
    where = [('stage A', 'stages/A.toml', 'stage', 0), ('run 1', 'stages/A.toml', 'run', 0),
             ('decision D3', 'decisions.toml', 'decision', 2), ('decision D4', 'decisions.toml', 'decision', 3),
             ('external parts', 'externals.toml', 'external', 0), ('done T-0', 'done.toml', 'step', 0)]
    out = []
    for name, rel, key, i in where:
        entry = files[rel][key][i]
        extra = {'decision': ('superseded_by',), 'run': ('review', 'look')}.get(key, ())
        for k in list(entry) + [k for k in extra if k not in entry]:
            for v in VALUES:
                if entry.get(k) != v:
                    changed = json.loads(json.dumps(files[rel]))
                    changed[key][i][k] = v
                    out.append((f'{name}: {k} = {toml(v)}', rel, changed))
    fm, text = files['steps/T-3.md']
    for k in fm:
        for v in VALUES:
            if fm[k] != v:
                out.append((f'step T-3: {k} = {toml(v)}', 'steps/T-3.md', (dict(fm, **{k: v}), text)))
    return out


class WrongShapes(PlanTestCase):
    @classmethod
    def setUpClass(cls):
        cls.root = Path(tempfile.mkdtemp(prefix='plantest-'))
        cls.files = base()
        cls.plan_dir = cls.root / 'plan'
        for rel, content in cls.files.items():
            (cls.plan_dir / rel).parent.mkdir(parents=True, exist_ok=True)
            (cls.plan_dir / rel).write_text(text_of(content), encoding='utf-8')
        cls.args = {argv: plan_args(*argv) for argv, _ in CALLS + CHECKS + WAITING}

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.root, ignore_errors=True)

    def run_on(self, plan, argv):
        """A read command on a loaded plan, as main() runs it (Fatal gives its exit code): (exit code, stdout)."""
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            try:
                code = PLAN.COMMANDS[argv[0]](plan, self.args[argv])
            except PLAN.Fatal as e:
                code = e.code
        return code, out.getvalue()

    def assertEnvelope(self, code, out, command):
        doc = json.loads(out)
        self.assertEqual((list(doc), doc['schema'], doc['command'], doc['ok']), (ENVELOPE, 'plan/1', command,
                                                                                 code == 0))
        for f in doc['errors'] + doc['warnings']:
            self.assertEqual(list(f), ['code', 'where', 'step', 'msg'])
            self.assertTrue(all(isinstance(x, str) for x in f.values()), f)

    def test_the_base_plan_checks_clean(self):
        res = call_plan(self.plan_dir, 'check')
        self.assertEqual((res.code, res.err), (0, ''), res.text)
        self.assertIn('; 0 errors, 0 warnings;', res.out)

    def test_every_read_command_on_every_wrong_shape(self):
        cases = variants(self.files)
        self.assertGreater(len(cases), 300)
        cfg = PLAN.load_config(str(self.plan_dir / 'plan.toml'), str(self.plan_dir))
        for name, rel, content in cases:
            path = self.plan_dir / rel
            path.write_text(text_of(content), encoding='utf-8')
            try:
                for argv, codes in CHECKS[:1] + CALLS + CHECKS[1:]:
                    with self.subTest(variant=name, args=argv):
                        try:
                            if argv == ('check',):
                                plan = PLAN.Plan(str(self.plan_dir), cfg)
                            elif argv == CALLS[0][0]:
                                plan = PLAN.Plan(str(self.plan_dir), cfg)        # shared by the rest
                            code, out = self.run_on(plan, argv)
                        except PLAN.Fatal as e:            # the load stopped: no shape of valid TOML may stop it
                            code, out = e.code, e.msg
                        self.assertIn(code, codes, out)
                        if '--json' in argv and code in (0, 1):
                            self.assertEnvelope(code, out, argv[0])
            finally:
                path.write_text(text_of(self.files[rel]), encoding='utf-8')

    def test_a_waiting_step_with_every_wait_shape(self):
        """PT-14: T-3 waits, its wait table set to each value and each of its keys (on, note, was) to each value;
        brief (text and JSON) and status read it; resume (a write, put back afterwards) exits 0 and leaves T-3
        parseable, open or in progress, without its wait table; then brief reads a resume event of odd values."""
        fm, text = self.files['steps/T-3.md']
        good = {'on': 'D4', 'note': 'until the gulls are approved', 'was': 'in_progress'}
        waits = [v for v in VALUES] + [dict(good, **{k: v}) for k in good for v in VALUES]
        events = self.plan_dir / 'events.jsonl'
        cfg = PLAN.load_config(str(self.plan_dir / 'plan.toml'), str(self.plan_dir))
        path = self.plan_dir / 'steps/T-3.md'
        try:
            for wait in waits:
                path.write_text(text_of((dict(fm, status='waits', wait=wait), text)), encoding='utf-8')
                events.unlink(missing_ok=True)
                plan = PLAN.Plan(str(self.plan_dir), cfg)
                for argv, codes in WAITING:
                    with self.subTest(wait=toml(wait), args=argv):
                        if argv[0] == 'resume':
                            plan = PLAN.Plan(str(self.plan_dir), cfg)
                        code, out = self.run_on(plan, argv)
                        self.assertIn(code, codes, out)
                        if '--json' in argv:
                            self.assertEnvelope(code, out, argv[0])
                        if argv == ('brief', 'T-3'):
                            self.assertTrue(out.startswith('Waits'), out)
                with self.subTest(wait=toml(wait), after='resume'):
                    after = tomllib.loads(path.read_text(encoding='utf-8').split('+++\n')[1])
                    self.assertEqual((after['status'] in ('open', 'in_progress'), 'wait' in after), (True, False))
                    events.write_text(json.dumps({'ts': 5, 'event': 'resume', 'step': 'T-3', 'by': [1], 'note': {}})
                                      + '\n', encoding='utf-8')
                    code, out = self.run_on(PLAN.Plan(str(self.plan_dir), cfg), ('brief', 'T-3'))
                    self.assertTrue(out.startswith('Resumed at a time not recorded after a wait\n'), out)
        finally:
            path.write_text(text_of(self.files['steps/T-3.md']), encoding='utf-8')
            events.unlink(missing_ok=True)


if __name__ == '__main__':
    unittest.main()
