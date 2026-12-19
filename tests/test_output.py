"""The output contract (PT-8): --json on every read command (the envelope, the order rule, exit codes), argparse
errors, --strict and --quiet, the goldens of every read command, identical bytes across runs and across shuffled
files and entries, natural id order (T-9 before T-10).

The JSON shape is checked by this module's own validator (validate, envelope): the envelope's keys in their order,
each finding, and each command's data, key by key and in order."""
import json
import random
import re
import shutil
import subprocess
import sys
import tempfile
import tomllib
import unittest
from pathlib import Path
from typing import NamedTuple
from unittest import mock

from plantest import (FIXTURES, PLAN_PY, PlanTestCase, Result, call_plan, clean_env, link_plan, load_module,
                      read_front_matter, requires_git, run_many, run_plan, scratch_history, tree_bytes)

PLAN = load_module(PLAN_PY)

# ---------------------------------------------------------------- the validator


class Maybe(NamedTuple):
    """null or the schema."""
    schema: object


class Mapping(NamedTuple):
    """An object with any keys, each value fitting the schema."""
    values: object


class OneOf(NamedTuple):
    """One of these values."""
    values: tuple


ANY = object()
NUM = (int, float)
TEXT = Maybe(str)
FINDING = {'code': str, 'where': str, 'step': str, 'msg': str}
STEP = {'id': str, 'title': TEXT, 'stage': TEXT, 'run': Maybe(int), 'kind': TEXT, 'status': str,
        'hours': Maybe([NUM])}
BLOCKER = {'kind': OneOf(('dep', 'decision', 'external', 'waits', 'gate')), 'id': str, 'reason': str}
READINESS = {'blockers': [BLOCKER], 'notes': [BLOCKER], 'gates': [BLOCKER]}
QUEUE = {'id': str, 'since': TEXT, 'age': Maybe(int), 'steps': [str], 'topic': TEXT}
REMAINING = {'id': Maybe(int), 'steps': [str], 'hours': Maybe([NUM]),
             'remaining': Maybe({'median': NUM, 'low': NUM, 'high': NUM}),
             'no_reference': [{'kind': TEXT, 'steps': [str], 'hours': [NUM]}], 'no_estimate': [str]}
SNAPSHOT = {'sha': str, 'time': TEXT, 'label': str}
SIZE = {'bytes': int, 'tokens': int}
NEXT_RUN = {'id': int, 'stage': TEXT, 'title': TEXT, 'ready': [str], 'in_progress': [{'id': str, 'since': TEXT}],
            'decisions': [{'id': str, 'since': TEXT, 'age': Maybe(int), 'steps': [str]}],
            'externals': [{'id': str, 'title': TEXT, 'status': TEXT, 'steps': [str]}],
            'waiting': [{'id': str, 'on': TEXT, 'note': TEXT, 'steps': [str]}],
            'dependencies': [{'id': str, 'status': str, 'run': Maybe(int), 'steps': [str]}],
            'gates': [{'id': str, 'title': TEXT, 'status': TEXT, 'steps': [str]}]}
DATA = {
    'check': {'counts': {'step_files': int, 'done_entries': int, 'decisions': int, 'externals': int, 'runs': int,
                         'sections': Mapping(int)},
              'mentions': int, 'suppressions': int},
    'ready': {'steps': [dict(STEP, ready=bool, **READINESS)]},
    'brief': dict(
        step=dict(STEP, commit=TEXT),
        wait=Maybe({'on': TEXT, 'kind': Maybe(OneOf(('decision', 'external'))), 'status': TEXT, 'note': TEXT}),
        resumed=Maybe({'ts': TEXT, 'by': TEXT, 'note': TEXT}), preamble=TEXT, fields=Mapping(ANY), needs=[ANY],
        **READINESS,
        depends_on=[{'id': str, 'title': TEXT, 'status': str, 'commit': TEXT}],
        decisions=[{'name': str, 'id': TEXT, 'value': ANY, 'status': TEXT, 'date': TEXT, 'decided_by': TEXT,
                    'meaning': TEXT}],
        sections=[{'section': str, 'field': str, 'number': (int, str), 'text': TEXT}],
        may_change=[str], tests=[str], stop_rules=[str],
        brief_sections=[{'field': str, 'heading': str, 'value': ANY}], text=str, dependents=[str],
        size={'brief': SIZE, 'also_read': [{'file': str, **SIZE}], 'total': SIZE, 'max_tokens': Maybe(int)}),
    'run': {'run': {'id': int, 'stage': TEXT, 'title': TEXT, 'review': [str], 'look': TEXT},
            'steps': [dict(STEP, commit=TEXT, fields=Mapping(ANY), ready=bool, **READINESS)], 'hours': Maybe([NUM])},
    'who': {'path': str, 'steps': [dict(STEP, via=str)]},
    'tests-for': {'all': bool, 'paths': [str], 'tests': [{'name': str, 'steps': [str]}],
                  'steps': [dict(STEP, tests=[str], covers=[{'path': str, 'via': str, 'companion': TEXT}])],
                  'left_out': [str], 'unmatched': [str]},
    'deps': {'step': str, 'upstream': [STEP], 'downstream': [STEP]},
    'affects': {'id': str, 'type': OneOf(('decision', 'external', 'section', 'step')), 'target': ANY,
                'steps': [STEP]},
    'graph': {'nodes': [ANY], 'edges': [{'from': str, 'to': str, 'type': str}]},
    'log': {'run': Maybe(int), 'range': TEXT, 'commits': [
        {'sha': str, 'parents': [str], 'author_date': str, 'commit_date': str, 'subject': str,
         'steps': [{'id': str, 'via': OneOf(('trailer', 'recorded')), 'known': bool}]}]},
    'verify': {'step': TEXT, 'sha': TEXT, 'run': Maybe(int), 'range': TEXT, 'commits': [
        {'sha': str, 'parents': [str], 'author_date': str, 'commit_date': str, 'subject': str,
         'steps': [{'id': str, 'via': OneOf(('trailer', 'recorded', 'given')), 'known': bool}],
         'scope': OneOf(('checked', 'not recorded', 'no step', 'plan only', 'merge'))}],
        'counts': {'commits': int, 'scope_checked': int, 'scope_not_recorded': int, 'no_step': int,
                   'plan_only': int}},
    'times': {'source': Maybe(OneOf(('events', 'git'))), 'run': Maybe(int), 'steps': [
        {'id': str, 'run': Maybe(int), 'kind': TEXT, 'status': OneOf(('done',)), 'hours': Maybe([NUM]),
         'start': TEXT, 'end': TEXT, 'minutes': Maybe(int), 'source': Maybe(OneOf(('events', 'git'))),
         'includes_waiting': bool, 'between_runs': bool, 'ratio': Maybe(NUM), 'note': str}],
        'runs': [{'id': int, 'start': str, 'end': str, 'minutes': int, 'includes_waiting': bool, 'steps': int}],
        'gaps': [{'from': int, 'to': int, 'minutes': Maybe(int)}],
        'kinds': [{'kind': TEXT, 'steps': int, 'median': Maybe(NUM), 'low': Maybe(NUM), 'high': Maybe(NUM)}],
        'remaining': {'runs': [REMAINING], 'total': REMAINING}},
    'status': {'today': str, 'source': Maybe(OneOf(('events', 'git'))), 'run': Maybe(int), 'runs': [
        {'id': int, 'stage': TEXT, 'title': TEXT, 'steps': [str],
         'counts': {'open': int, 'in_progress': int, 'waits': int, 'done': int, 'dropped': int, 'other': int},
         'hours': Maybe([NUM]),
         'actual': Maybe({'steps': int, 'minutes': int, 'estimate': NUM, 'ratio': NUM, 'includes_waiting': bool})}],
        'next': Maybe(NEXT_RUN), 'then': Maybe(NEXT_RUN),
        'decisions': [QUEUE],
        'last_verify': Maybe({'ts': ANY, 'event': ANY, 'step': ANY, 'sha': ANY, 'by': ANY, 'note': ANY}),
        'remaining': {'runs': [REMAINING], 'total': REMAINING}},
    'decisions': {'open': bool, 'decisions': [
        {'id': str, 'value': ANY, 'status': ANY, 'means': Maybe(OneOf(('in_force', 'open', 'replaced', 'not_ours'))),
         'date': ANY, 'decided_by': str, 'superseded_by': ANY, 'aliases': ANY, 'topic': ANY, 'meaning': ANY}],
        'queue': [QUEUE]},
    'diff': {'run': Maybe(int), 'span': Maybe({'start': str, 'end': TEXT}), 'from': Maybe(SNAPSHOT),
             'to': Maybe(SNAPSHOT), 'snapshots': [SNAPSHOT], 'steps': [str],
             'files': [{'path': str, 'change': str, 'step': TEXT}], 'diff': TEXT, 'note': TEXT},
    'doctor': {'tool': {'version': str, 'sha256': str, 'path': str},
               'checks': [{'name': OneOf(tuple(PLAN.DOCTOR_CHECKS)), 'status': OneOf(tuple(PLAN.DOCTOR_STATUS)),
                           'value': TEXT, 'msg': str}],
               'counts': {'ok': int, 'warning': int, 'problem': int, 'skipped': int}},
    'agents-md': {'call': str, 'plan': str, 'trailer': str, 'lines': [str]},
}
TARGETS = {     # affects: the target's shape by data.type
    'decision': {'id': str, 'value': ANY, 'status': TEXT, 'meaning': TEXT},
    'external': {'id': str, 'title': TEXT, 'kind': TEXT, 'status': TEXT, 'mode': str},
    'section': {'section': str, 'number': (int, str), 'title': TEXT},
    'step': STEP,
}
NODES = {       # graph: a node's shape by its type
    'step': {'id': str, 'type': str, 'title': TEXT, 'stage': TEXT, 'run': Maybe(int), 'kind': TEXT, 'status': str,
             'hours': Maybe([NUM])},
    'decision': {'id': str, 'type': str, 'value': ANY, 'status': TEXT, 'meaning': TEXT},
    'external': {'id': str, 'type': str, 'title': TEXT, 'kind': TEXT, 'status': TEXT, 'mode': str},
    'glob': {'id': str, 'type': str},
    'test': {'id': str, 'type': str},
    'section': {'id': str, 'type': str, 'section': str, 'number': (int, str), 'title': TEXT},
}
ENVELOPE = ['schema', 'command', 'ok', 'errors', 'warnings', 'data']


def validate(value, schema, path='$'):
    """Raise AssertionError, naming the place, when value does not fit schema: a dict schema is an object with
    exactly these keys in this order, [s] a list of s, Maybe(s) null or s, Mapping(s) an object of s, OneOf a fixed
    set of values, a type or a tuple of types the JSON type (a bool is no number)."""
    if schema is ANY:
        return
    if isinstance(schema, Maybe):
        if value is not None:
            validate(value, schema.schema, path)
    elif isinstance(schema, Mapping):
        if not isinstance(value, dict):
            raise AssertionError(f'{path}: {value!r} is no object')
        for k, v in value.items():
            validate(v, schema.values, f'{path}.{k}')
    elif isinstance(schema, OneOf):
        if value not in schema.values:
            raise AssertionError(f'{path}: {value!r} is not one of {schema.values}')
    elif isinstance(schema, dict):
        if not isinstance(value, dict):
            raise AssertionError(f'{path}: {value!r} is no object')
        if list(value) != list(schema):
            raise AssertionError(f'{path}: the keys {list(value)} are not {list(schema)}')
        for k, s in schema.items():
            validate(value[k], s, f'{path}.{k}')
    elif isinstance(schema, list):
        if not isinstance(value, list):
            raise AssertionError(f'{path}: {value!r} is no list')
        for i, x in enumerate(value):
            validate(x, schema[0], f'{path}[{i}]')
    else:
        types = schema if isinstance(schema, tuple) else (schema,)
        if isinstance(value, bool) != (bool in types) or not isinstance(value, types):
            raise AssertionError(f'{path}: {value!r} is not {types}')


def natural(s):
    """The tests' own natural order: digit runs as numbers (T-9 before T-10)."""
    return [(1, int(t)) if t.isdigit() else (0, t) for t in re.findall(r'[0-9]+|[^0-9]+', s)], s


def finding_order(f):
    return natural(f['where']), f['code'], natural(f['step']), f['msg']


def reject_constant(name):
    raise AssertionError(f'{name} is not JSON')


def envelope(res, command):
    """The JSON document of a --json call that exited 0 or 1, checked: the envelope, ok against the exit code, the
    findings (codes by severity, natural order), the command's data (or null when ok is false), nothing on stderr."""
    if res.code not in (0, 1):
        raise AssertionError(f'exit {res.code}: no JSON expected\n{res.text}')
    doc = json.loads(res.out, parse_constant=reject_constant)
    if list(doc) != ENVELOPE:
        raise AssertionError(f'the envelope keys are {list(doc)}')
    validate(doc, {'schema': OneOf(('plan/1',)), 'command': OneOf((command,)), 'ok': OneOf((res.code == 0,)),
                   'errors': [FINDING], 'warnings': [FINDING], 'data': ANY})
    for key, letter in (('errors', 'E'), ('warnings', 'W')):       # a git check (V-...) is either
        if not all(f['code'].startswith((letter + '-', 'V-')) for f in doc[key]):
            raise AssertionError(f'{key}: {doc[key]}')
        if doc[key] != sorted(doc[key], key=finding_order):
            raise AssertionError(f'{key} are not in natural order: {doc[key]}')
    if res.err:
        raise AssertionError(f'stderr is not empty: {res.err}')
    data = doc['data']
    if data is None:
        if doc['ok'] or not doc['errors']:
            raise AssertionError('data is null, but ok is true or there is no error')
        return doc
    validate(data, DATA[command], '$.data')
    if command == 'affects':
        validate(data['target'], TARGETS[data['type']], '$.data.target')
    if command == 'graph':
        for i, node in enumerate(data['nodes']):
            validate(node, NODES[node['type']], f'$.data.nodes[{i}]')
            if not node['id'].startswith(node['type'] + ':'):
                raise AssertionError(f'node {node["id"]} is not named <type>:<id>')
        ids = [n['id'] for n in data['nodes']]
        if len(ids) != len(set(ids)):
            raise AssertionError('a node id twice')
        dangling = [e for e in data['edges'] if e['from'] not in ids or e['to'] not in ids]
        if dangling:
            raise AssertionError(f'dangling edges: {dangling}')
    return doc


# ---------------------------------------------------------------- the goldens of every read command

GOLDENS = [     # (fixture, arguments, golden file in tests/golden/<fixture>/)
    ('rich-sample', ('check',), 'check.txt'),
    ('rich-sample', ('check', '--json'), 'check.json'),
    ('rich-sample', ('ready',), 'ready.txt'),
    ('rich-sample', ('ready', '--all'), 'ready-all.txt'),
    ('rich-sample', ('ready', '--all', '--json'), 'ready-all.json'),
    ('rich-sample', ('brief', 'T-3'), 'brief-T-3.txt'),
    ('rich-sample', ('brief', 'T-3', '--json'), 'brief-T-3.json'),
    ('rich-sample', ('brief', 'T-4'), 'brief-T-4.txt'),
    ('rich-sample', ('run', '1'), 'run-1.txt'),
    ('rich-sample', ('run', '1', '--json'), 'run-1.json'),
    ('rich-sample', ('run', '2'), 'run-2.txt'),
    ('rich-sample', ('who', 'Assets/Scenes/Harbor.unity'), 'who-Harbor.txt'),
    ('rich-sample', ('who', 'Assets/Scenes/Harbor.unity', '--json'), 'who-Harbor.json'),
    ('rich-sample', ('deps', 'T-3'), 'deps-T-3.txt'),
    ('rich-sample', ('deps', 'T-3', '--json'), 'deps-T-3.json'),
    ('rich-sample', ('affects', 'D4'), 'affects-D4.txt'),
    ('rich-sample', ('affects', 'W1', '--json'), 'affects-W1.json'),
    ('rich-sample', ('affects', 'OC-1'), 'affects-OC-1.txt'),
    ('rich-sample', ('affects', 'OC-1', '--json'), 'affects-OC-1.json'),
    ('rich-sample', ('affects', 'T-1'), 'affects-T-1.txt'),
    ('rich-sample', ('affects', 'T-1', '--json'), 'affects-T-1.json'),
    ('rich-sample', ('graph',), 'graph.txt'),
    ('rich-sample', ('graph', '--json'), 'graph.json'),
    ('rich-sample', ('graph', '--mermaid'), 'graph.md'),
    ('gates', ('ready', '--all', '--json'), 'ready-all.json'),
    ('gates', ('brief', 'PACK', '--json'), 'brief-PACK.json'),
    ('gates', ('run', '2', '--json'), 'run-2.json'),
    ('gates', ('affects', 'checklist-signed'), 'affects-checklist-signed.txt'),
    ('gates', ('affects', 'checklist-signed', '--json'), 'affects-checklist-signed.json'),
    ('gates', ('graph', '--mermaid'), 'graph.md'),
    ('d8', ('graph',), 'graph.txt'),
    ('d8', ('graph', '--json'), 'graph.json'),
    ('refs', ('brief', 'T-1'), 'brief-T-1.txt'),
    ('refs', ('brief', 'T-1', '--raw'), 'brief-T-1-raw.txt'),
    ('refs', ('brief', 'T-1', '--json'), 'brief-T-1.json'),
    ('refs', ('brief', 'T-1', '--raw', '--json'), 'brief-T-1-raw.json'),
]
READ_CALLS = {  # every read command, in text and as JSON, on the two richest fixtures
    'rich-sample': [('check',), ('ready', '--all'), ('ready', '--run', '2'), ('brief', 'T-3'), ('brief', 'T-4'),
                    ('run', '1'), ('run', '2'), ('who', 'Assets/Scenes/Harbor.unity'), ('who', 'Docs/x.md'),
                    ('tests-for', 'Assets/Scenes/Harbor.unity.meta', 'Assets/Beacon/Fog/Mist.cs', 'Docs/x.md'),
                    ('tests-for', 'Assets/Scenes/Harbor.unity', '--all'),
                    ('deps', 'T-3'), ('affects', 'D4'), ('affects', 'W1'), ('affects', 'OC-1'), ('affects', 'T-1'),
                    ('graph',), ('graph', '--mermaid'), ('agents-md',)],
    'gates': [('check',), ('ready', '--all'), ('brief', 'T-2'), ('brief', 'PACK'), ('brief', 'REV-1'), ('run', '1'),
              ('run', '2'), ('run', '3'), ('who', 'src/lanterns/red.cs'), ('tests-for', 'src/lanterns/red.cs'),
              ('deps', 'PACK'), ('affects', 'Q2'),
              ('affects', 'model-blue'), ('affects', 'workshop-ready'), ('affects', 'T-3'), ('graph',),
              ('agents-md',)],
    'refs': [('brief', 'T-1'), ('brief', 'T-1', '--raw'), ('brief', 'T-2'), ('affects', 'X3'), ('graph',)],
}


class FixtureCopies(PlanTestCase):
    """One temporary copy of each fixture for the whole class (read commands only), checked byte-identical at the
    end."""
    NAMES = ('rich-sample', 'gates', 'd8', 'refs')

    @classmethod
    def setUpClass(cls):
        cls.root = Path(tempfile.mkdtemp(prefix='plantest-'))
        cls.copies = {name: cls.root / name for name in cls.NAMES}
        for name, dst in cls.copies.items():
            shutil.copytree(FIXTURES / name, dst)
        cls.before = tree_bytes(cls.root)

    @classmethod
    def tearDownClass(cls):
        try:
            if tree_bytes(cls.root) != cls.before:
                raise AssertionError('a read command changed a fixture copy')
        finally:
            shutil.rmtree(cls.root, ignore_errors=True)


class Goldens(FixtureCopies):
    def test_every_read_command_is_pinned(self):
        """The goldens of every read command (text, --json, --mermaid) on the committed fixtures; each JSON golden
        also passes the validator."""
        for fixture, args, golden in GOLDENS:
            with self.subTest(fixture=fixture, args=args):
                res = call_plan(self.copies[fixture], *args)
                self.assertEqual((res.code, res.err), (0, ''), res.text)
                if '--json' in args:
                    envelope(res, args[0])
                self.assertGolden(f'{fixture}/{golden}', res.out)

    def test_the_command_line_gives_the_same_bytes(self):
        """call_plan (in this process) equals separate processes, on a sample of the goldens."""
        for fixture, args, _ in GOLDENS[::5]:
            with self.subTest(fixture=fixture, args=args):
                self.assertEqual(tuple(run_plan(self.copies[fixture], *args)),
                                 tuple(call_plan(self.copies[fixture], *args)))


class JsonShape(FixtureCopies):
    def test_every_read_command_gives_the_envelope(self):
        for fixture, calls in READ_CALLS.items():
            for args in calls:
                with self.subTest(fixture=fixture, args=args):
                    res = call_plan(self.copies[fixture], *args, '--json')
                    doc = envelope(res, args[0])
                    self.assertTrue(doc['ok'])

    def test_json_before_or_after_the_command_is_the_same(self):
        plan = self.copies['gates']
        for args in (('ready', '--all'), ('graph',), ('brief', 'PACK')):
            with self.subTest(args=args):
                self.assertEqual(call_plan(plan, '--json', *args), call_plan(plan, *args, '--json'))

    def test_the_json_agrees_with_the_text(self):
        """ready, run, who, deps and affects name the same steps as text and as JSON; ready, run and who in the same
        order. The text of deps and affects keeps v0's order (deps walks the dependencies, affects of a step lists
        its dependents as found) and their JSON plan order (the order rule), so those two compare as sets; the
        goldens pin both orders (deps-T-3.txt and deps-T-3.json)."""
        for fixture, calls in READ_CALLS.items():
            for args in calls:
                if args[0] not in ('ready', 'run', 'who', 'deps', 'affects'):
                    continue
                with self.subTest(fixture=fixture, args=args):
                    text = call_plan(self.copies[fixture], *args).out
                    data = json.loads(call_plan(self.copies[fixture], *args, '--json').out)['data']
                    if args[0] == 'ready':
                        marks = [(line.split()[1], line.startswith('READY')) for line in text.splitlines()
                                 if re.match(r'(READY|blocked) ', line)]
                        self.assertEqual(marks, [(s['id'], s['ready']) for s in data['steps']])
                    elif args[0] == 'run':
                        self.assertEqual([line.split()[0] for line in text.splitlines()[1:]
                                          if re.match(r'  \S', line) and not line.startswith(('  hours ', '  review ',
                                                                                              '  look '))],
                                         [s['id'] for s in data['steps']])
                    elif args[0] == 'who':
                        self.assertEqual([line.split()[0] for line in text.splitlines() if ' via ' in line],
                                         [s['id'] for s in data['steps']])
                    elif args[0] == 'deps':
                        up, down = text.split('downstream (depend on it):\n')
                        self.assertEqual(sorted(line.split()[0] for line in up.splitlines()[1:]),
                                         sorted(s['id'] for s in data['upstream']))
                        self.assertEqual(sorted(line.split()[0] for line in down.splitlines()),
                                         sorted(s['id'] for s in data['downstream']))
                    else:
                        steps = [line.split()[0] for line in text.splitlines() if line.startswith('  ')]
                        self.assertEqual(sorted(steps), sorted(s['id'] for s in data['steps']))

    def test_the_validator_rejects_what_it_should(self):
        good = json.loads(call_plan(self.copies['rich-sample'], 'ready', '--all', '--json').out)
        broken = [dict(reversed(list(good.items()))),                                 # the key order
                  dict(good, data={'steps': [dict(good['data']['steps'][0], ready='yes')]}),
                  dict(good, data={'steps': [{k: v for k, v in good['data']['steps'][0].items() if k != 'kind'}]}),
                  dict(good, errors=[{'code': 'W-X', 'where': '', 'step': '', 'msg': 'm'}])]
        for doc in broken:
            with self.subTest(doc=list(doc)):
                with self.assertRaises(AssertionError):
                    envelope(Result(0, json.dumps(doc), ''), 'ready')
        validate(good['data'], DATA['ready'])

    def test_data_values_from_toml_are_json(self):
        """A TOML date becomes ISO text; nan and inf, which JSON cannot hold, become text."""
        plan = self.fixture('rich-sample')
        p = plan / 'decisions.toml'
        p.write_text(p.read_text(encoding='utf-8').replace('date = "2026-01-12"', 'date = 2026-01-12', 1),
                     encoding='utf-8')
        step = plan / 'steps' / 'T-3.md'
        step.write_text(step.read_text(encoding='utf-8').replace('hours = [2.0, 4.0]', 'hours = [nan, inf]'),
                        encoding='utf-8')
        res = call_plan(plan, 'brief', 'T-3', '--json')
        self.assertEqual((res.code, res.err), (0, ''), res.text)
        doc = json.loads(res.out, parse_constant=reject_constant)
        self.assertEqual(doc['data']['step']['hours'], ['nan', 'inf'])
        self.assertEqual([d['date'] for d in doc['data']['decisions']], ['2026-01-12', '2026-01-12'])


# ---------------------------------------------------------------- exit codes, --strict, --quiet, stdout and stderr

class ExitCodes(PlanTestCase):
    def test_argparse_errors_give_2(self):
        """Each in this process (main() returns argparse's code); two of them also as separate processes, where
        sys.exit(main()) gives the code."""
        plan = self.fixture('rich-sample')
        cases = ((), ('nosuch',), ('ready', '--bogus'), ('brief',), ('run', 'x'), ('ready', '--run', 'x'),
                 ('done', 'T-3', 'abc1234', '--json'), ('--json',), ('check', '--strict=1'))
        for args in cases:
            with self.subTest(args=args):
                res = self.plan(plan, *args)
                self.assertEqual((res.code, res.out), (2, ''), res.text)
                self.assertIn('usage: ', res.err)
                self.assertNoTraceback(res)
        for args in (cases[1], cases[6]):
            with self.subTest(args=args, process=True):
                res = self.cli(plan, *args)
                self.assertEqual((res.code, res.out), (2, ''), res.text)
                self.assertIn('usage: plan.py ', res.err)
                self.assertNoTraceback(res)

    def test_an_unknown_stage_is_a_usage_error(self):
        """check --stage with a stage the plan does not have: exit 2 and the plan's stages, not a pass that checked
        nothing (the run 1 review's BEH-5: a typo in the launch gate passed)."""
        plan = self.fixture('rich-sample')
        for args in (('check', '--stage', 'ZZ'), ('check', '--strict', '--stage', 'a'),
                     ('check', '--stage', 'A', '--stage', 'B', '--json')):
            with self.subTest(args=args):
                res = self.plan(plan, *args)
                self.assertEqual((res.code, res.out, res.err),
                                 (2, '', f'plan.py: check --stage {args[-1] if args[-1] != "--json" else "B"}: no such '
                                         f'stage (the stages: A)\n'))
        res = self.plan(plan, 'check', '--stage', 'A')
        self.assertEqual(res.code, 0, res.text)

    def test_an_unexpected_exception_is_one_line_and_exit_4(self):
        """A defect of plan.py: one line naming it and the place, exit 4 (not 1, which means findings), no JSON."""
        plan = self.fixture('rich-sample')
        with mock.patch.dict(PLAN.COMMANDS, ready=mock.Mock(side_effect=ZeroDivisionError('a defect'))):
            for args in (('ready',), ('ready', '--json')):
                with self.subTest(args=args):
                    res = self.plan(plan, *args)
                    self.assertEqual((res.code, res.out), (4, ''), res.text)
                    self.assertRegex(res.err, r'\Aplan\.py: internal error: ZeroDivisionError: a defect \(plan\.py '
                                              r'line \d+, in main\); please report it\n\Z')

    def test_an_unknown_step_or_run_is_a_usage_error(self):
        plan = self.fixture('rich-sample')
        for args, err in ((('brief', 'T-9'), 'plan.py: brief T-9: no step file for T-9\n'),
                          (('run', '9'), 'plan.py: run 9: no run 9 (the runs: 1, 2)\n'),
                          (('ready', '--run', '9'), 'plan.py: ready --run 9: no run 9 (the runs: 1, 2)\n')):
            for extra in ((), ('--json',)):
                with self.subTest(args=args + extra):
                    res = call_plan(plan, *args, *extra)
                    self.assertEqual((res.code, res.out, res.err), (2, '', err))

    def test_an_unknown_id_exits_1(self):
        """A section number the plan does not have is an unknown id too (the run 1 review's BEH-4: affects OC-99
        printed 'OC-99 missing' and exited 0)."""
        plan = self.fixture('rich-sample')
        for args, msg in ((('deps', 'T-9'), 'T-9: no step file and no done.toml entry'),
                          (('affects', 'Z9'), 'Z9: not a decision, external, own call (OC-<n>) or step'),
                          (('affects', 'OC-99'), 'OC-99: own call 99 is not in own-calls.md'),
                          (('affects', 'OC-x'), 'OC-x: own call x is not in own-calls.md')):
            with self.subTest(args=args):
                res = call_plan(plan, *args)
                self.assertEqual((res.code, res.out, res.err), (1, '', f'ERROR: {msg}\n'))
                doc = envelope(call_plan(plan, *args, '--json'), args[0])
                self.assertEqual((doc['ok'], doc['data']), (False, None))
                self.assertEqual(doc['errors'], [{'code': 'E-ID-UNKNOWN', 'where': '', 'step': '', 'msg': msg}])

    def test_a_step_id_that_reads_as_a_missing_section_number_stays_a_step(self):
        """With a section prefix that step ids share ('T-'), affects T-4 (no section 4) still answers for the step."""
        plan = self.fixture('rich-sample')
        toml = (plan / 'plan.toml').read_text(encoding='utf-8')
        (plan / 'plan.toml').write_text(toml.replace('prefix = "OC-"', 'prefix = "T-"'), encoding='utf-8')
        doc = envelope(call_plan(plan, 'affects', 'T-4', '--json'), 'affects')
        self.assertEqual((doc['data']['type'], doc['data']['target']['id']), ('step', 'T-4'))
        doc = envelope(call_plan(plan, 'affects', 'T-1', '--json'), 'affects')     # own call 1 exists: the section
        self.assertEqual(doc['data']['type'], 'section')
        res = call_plan(plan, 'affects', 'T-9')
        self.assertEqual((res.code, res.err), (1, 'ERROR: T-9: own call 9 is not in own-calls.md\n'))

    def test_brief_of_a_step_with_an_ambiguous_name_as_json(self):
        res = call_plan(self.fixture('d3'), 'brief', 'T-1', '--json')
        doc = envelope(res, 'brief')
        self.assertEqual((res.code, doc['ok'], doc['data']), (1, False, None))
        self.assertEqual(doc['errors'], [{'code': 'E-DECISION-ALIAS', 'where': 'decisions.toml', 'step': '',
                                          'msg': 'alias D1 of D2 is also a decision id'}])

    def test_check_strict_counts_warnings(self):
        plan = self.fixture('two-step')
        self.assertEqual(call_plan(plan, 'check', '--strict').code, 0)
        step = plan / 'steps' / 'T-2.md'
        step.write_text(step.read_text(encoding='utf-8').replace('stop_rules = []', 'stop_rules = []\nshade = 1'),
                        encoding='utf-8')
        res = call_plan(plan, 'check')
        self.assertEqual(res.code, 0, res.text)
        self.assertIn('warning: steps/T-2.md: unknown field shade\n', res.out)
        strict = call_plan(plan, 'check', '--strict')
        self.assertEqual((strict.code, strict.out), (1, res.out))
        doc = envelope(call_plan(plan, 'check', '--strict', '--json'), 'check')
        self.assertEqual((doc['ok'], doc['errors'], [w['code'] for w in doc['warnings']]),
                         (False, [], ['W-FIELD-UNKNOWN']))
        self.assertTrue(envelope(call_plan(plan, 'check', '--json'), 'check')['ok'])

    def test_ready_exits_0_when_nothing_is_ready(self):
        plan = self.fixture('gates')
        res = call_plan(plan, 'ready', '--run', '3')
        self.assertEqual((res.code, res.out), (0, 'nothing ready\n'), res.text)
        doc = envelope(call_plan(plan, 'ready', '--run', '3', '--json'), 'ready')
        self.assertEqual((doc['ok'], doc['data']), (True, {'steps': []}))

    def test_state_changes_have_no_json(self):
        plan = self.fixture('rich-sample')
        before = tree_bytes(plan)
        for args in (('--json', 'done', 'T-3', 'abc1234'), ('--json', 'snapshot', 'x'),
                     ('--json', 'wait', 'T-3', '--on', 'D4'), ('--json', 'resume', 'T-3')):
            with self.subTest(args=args):
                res = self.plan(plan, *args)
                self.assertEqual((res.code, res.out), (2, ''), res.text)
                self.assertTrue(res.err.startswith(f'plan.py: {args[1]} has no --json output'), res.err)
        self.assertEqual(tree_bytes(plan), before)

    def test_a_malformed_file_gives_no_json(self):
        plan = self.fixture('rich-sample')
        (plan / 'decisions.toml').write_text('x = = 1\n', encoding='utf-8')
        res = call_plan(plan, 'ready', '--json')
        self.assertEqual((res.code, res.out, res.err), (2, '', 'decisions.toml:1:5: not valid TOML: Invalid value\n'))

    def test_config_warnings_go_into_the_envelope(self):
        """Text: the unknown key on stderr (check prints it with its findings); --json: in warnings, stderr empty."""
        plan = self.fixture('rich-sample')
        (plan / 'plan.toml').write_text((plan / 'plan.toml').read_text(encoding='utf-8') + '\n[gadgets]\nx = 1\n',
                                        encoding='utf-8')
        warn = {'code': 'W-CONFIG-KEY', 'where': 'plan.toml', 'step': '', 'msg': 'unknown key [gadgets]'}
        for args in (('ready',), ('brief', 'T-3'), ('graph',), ('check',)):
            with self.subTest(args=args):
                text = call_plan(plan, *args)
                self.assertEqual(text.code, 0, text.text)
                self.assertIn('warning: plan.toml: unknown key [gadgets]\n', text.out if args == ('check',) else
                              text.err)
                doc = envelope(call_plan(plan, *args, '--json'), args[0])
                self.assertEqual(doc['warnings'], [warn])

    @unittest.skipUnless('en_US.ISO8859-1' in subprocess.run(['locale', '-a'], capture_output=True, text=True,
                                                             errors='replace').stdout.split(),
                         'the locale en_US.ISO8859-1 is missing')
    def test_the_output_is_utf8_whatever_the_locale(self):
        """Under a Latin-1 locale, check prints the same UTF-8 bytes as under a UTF-8 locale (the run 1 review's
        TST-2: '„' in a message stopped plan.py with a UnicodeEncodeError, and -I ignores PYTHONIOENCODING)."""
        plan = self.fixture('d2')
        for args in (('check',), ('check', '--json')):
            runs = {}
            for loc in ('en_US.UTF-8', 'en_US.ISO8859-1'):
                runs[loc] = subprocess.run([sys.executable, '-I', str(PLAN_PY), '--plan', str(plan), *args],
                                           cwd=plan.parent, env=clean_env({'LC_ALL': loc, 'LANG': loc}),
                                           capture_output=True, timeout=60)
            with self.subTest(args=args):
                utf8, latin = runs['en_US.UTF-8'], runs['en_US.ISO8859-1']
                self.assertEqual((utf8.returncode, utf8.stderr), (1, b''))
                self.assertIn('„'.encode('utf-8'), utf8.stdout)
                self.assertEqual((latin.returncode, latin.stdout, latin.stderr), (1, utf8.stdout, b''))

    @requires_git
    def test_quiet_leaves_out_summary_and_confirmation_lines(self):
        """(PT-10: done verifies the commit, so the plan points at a scratch history; its c2, a commit of T-2, stands
        where the invented abc1234 stood.)"""
        history = scratch_history(self.tempdir())
        plan, a = link_plan(self.fixture('two-step'), history.repo, {'a1b2c3d': history.one}), history.two[:7]
        self.assertEqual(tuple(call_plan(plan, 'check', '--quiet')), (0, '', ''))
        self.assertEqual(tuple(call_plan(plan, '--quiet', 'check')), (0, '', ''))
        self.assertEqual(call_plan(plan, 'check', '--quiet', '--json'), call_plan(plan, 'check', '--json'))
        self.assertEqual(call_plan(plan, 'ready', '--quiet'), call_plan(plan, 'ready'))
        res = self.plan(plan, 'done', 'T-2', a, '--quiet')
        self.assertEqual((res.code, res.out, res.err), (0, '', ''))
        self.assertEqual(read_front_matter(plan / 'steps' / 'T-2.md')['commit'], a)
        res = self.plan(plan, '--quiet', 'done', 'T-2', a)
        self.assertEqual((res.code, res.out, res.err), (0, '', ''))
        step = plan / 'steps' / 'T-2.md'
        step.write_text(step.read_text(encoding='utf-8').replace('tests = []', 'tests = []\nshade = 1'),
                        encoding='utf-8')
        res = call_plan(plan, 'check', '--quiet')
        self.assertEqual((res.code, res.out), (0, 'warning: steps/T-2.md: unknown field shade\n'))


# ---------------------------------------------------------------- the same bytes: runs, files, entries, natural order

def shuffle_tables(text, rng):
    """A TOML text with its [[...]] tables in a shuffled order (the text before the first one stays first)."""
    parts = re.split(r'(?m)^(?=\[\[)', text)
    head, tables = parts[0], [t if t.endswith('\n') else t + '\n' for t in parts[1:]]
    rng.shuffle(tables)
    return head + ''.join(tables)


def shuffle_front_matter(text, rng):
    """A step file with the lines of its front matter in a shuffled order (each line one key = value)."""
    _, fm, body = text.split('+++\n', 2)
    lines = fm.splitlines()
    assert all(re.match(r'^\w+ = ', line) for line in lines), lines
    rng.shuffle(lines)
    return '+++\n' + '\n'.join(lines) + '\n+++\n' + body


class SameBytes(FixtureCopies):
    """The read commands run on class-wide copies of the fixtures (FixtureCopies checks that they stay
    byte-identical); the shuffled copies are new folders."""
    NAMES = ('rich-sample', 'gates', 'd2', 'd3', 'd5', 'd6', 'globs', 'minor-ids', 'refs')

    def shuffled_copy(self, name, seed):
        """A copy of a fixture written file by file in a shuffled order, with the [[...]] tables of its TOML files
        (plan.toml aside) and the front-matter lines of its steps shuffled: the same plan."""
        rng = random.Random(seed)
        src, dst = FIXTURES / name, self.tempdir() / name
        files = sorted(p for p in src.rglob('*') if p.is_file())
        rng.shuffle(files)
        for p in files:
            rel = p.relative_to(src)
            text = p.read_text(encoding='utf-8')
            if rel.parts[0] == 'steps':
                text = shuffle_front_matter(text, rng)
            elif p.suffix == '.toml' and rel.name != 'plan.toml':
                text = shuffle_tables(text, rng)
                self.assertEqual(tomllib.loads(text).keys(), tomllib.loads(p.read_text(encoding='utf-8')).keys())
            (dst / rel).parent.mkdir(parents=True, exist_ok=True)
            (dst / rel).write_text(text, encoding='utf-8')
        self.assertNotEqual(tree_bytes(dst), tree_bytes(src))
        return dst

    def test_two_runs_give_identical_bytes(self):
        """Two separate processes (each with its own string hash seed), each running every call through main():
        the same bytes, text and JSON."""
        plan = self.copies['rich-sample']
        calls = [('check', '--json'), ('ready', '--all', '--json'), ('brief', 'T-3', '--json'), ('run', '1', '--json'),
                 ('who', 'Assets/Scenes/Harbor.unity', '--json'), ('deps', 'T-4', '--json'),
                 ('affects', 'D2', '--json'), ('graph', '--json'), ('graph',), ('graph', '--mermaid')]
        first, second = (run_many([('--plan', plan) + args for args in calls], cwd=plan.parent) for _ in range(2))
        for args, a, b in zip(calls, first, second):
            with self.subTest(args=args):
                self.assertEqual(a.code, 0, a.text)
                self.assertEqual(b, a)

    def test_shuffled_files_and_entries_give_identical_bytes(self):
        """The JSON of every read command, and the text of all of them but check (whose text lists findings as it
        finds them), are byte-identical on a copy whose files were written in another order and whose entries and
        front-matter lines are shuffled."""
        for fixture, calls in READ_CALLS.items():
            calls = [args + extra for args in calls for extra in ((), ('--json',)) if args[0] != 'check' or extra]
            plain = {args: call_plan(self.copies[fixture], *args) for args in calls}
            for seed in (1, 2):
                shuffled = self.shuffled_copy(fixture, seed)
                for args in calls:
                    with self.subTest(fixture=fixture, seed=seed, args=args):
                        self.assertEqual(call_plan(shuffled, *args), plain[args])

    def test_shuffled_entries_give_the_same_findings_in_json(self):
        """Fixtures with findings: check --json lists them in natural order, whatever the order of the entries."""
        for fixture in ('d2', 'd3', 'd5', 'd6', 'globs', 'minor-ids'):
            plain = call_plan(self.copies[fixture], 'check', '--json')
            self.assertTrue(json.loads(plain.out)['errors'] or json.loads(plain.out)['warnings'], fixture)
            for seed in (3, 4):
                with self.subTest(fixture=fixture, seed=seed):
                    self.assertEqual(call_plan(self.shuffled_copy(fixture, seed), 'check', '--json'), plain)

    def test_t9_comes_before_t10(self):
        """Natural id order: T-9 before T-10, D9 before D10, src/a9 before src/a10, Case9 before Case10 (plain text
        order would put each 10 first). T-9 and T-10 are in no run, so they come after the runs' steps."""
        plan = self.fixture('two-step')
        t2 = (plan / 'steps' / 'T-2.md').read_text(encoding='utf-8')
        for n in (10, 9):
            (plan / 'steps' / f'T-{n}.md').write_text(
                t2.replace('id = "T-2"', f'id = "T-{n}"').replace('decisions = ["Q1"]', f'decisions = ["D{n}"]')
                  .replace('may_change = ["src/**"]', f'may_change = ["src/a{n}/**"]')
                  .replace('tests = []', f'tests = ["Case{n}"]').replace('Uses Q1 a.', f'Uses D{n} b.'),
                encoding='utf-8')
            with open(plan / 'decisions.toml', 'a', encoding='utf-8') as f:
                f.write(f'\n[[decision]]\nid = "D{n}"\nvalue = "b"\nstatus = "binding"\nmeaning = "m"\n'
                        f'date = "2026-01-0{n % 9 + 1}"\n')
        self.assertEqual(sorted(['T-9', 'T-10']), ['T-10', 'T-9'])
        check = envelope(call_plan(plan, 'check', '--json'), 'check')
        self.assertEqual([(f['code'], f['step']) for f in check['errors']],
                         [('E-RUN-MISMATCH', 'T-9'), ('E-RUN-MISMATCH', 'T-10')])
        ready = envelope(call_plan(plan, 'ready', '--json'), 'ready')
        self.assertEqual([s['id'] for s in ready['data']['steps']], ['T-2', 'T-9', 'T-10'])
        nodes = [n['id'] for n in envelope(call_plan(plan, 'graph', '--json'), 'graph')['data']['nodes']]
        self.assertEqual(nodes, ['step:T-1', 'step:T-2', 'step:T-9', 'step:T-10', 'decision:D9', 'decision:D10',
                                 'decision:Q1', 'glob:src/**', 'glob:src/a9/**', 'glob:src/a10/**', 'test:Case9',
                                 'test:Case10'])
        self.assertEqual([line.split()[1] for line in call_plan(plan, 'ready').out.splitlines()],
                         ['T-2', 'T-9', 'T-10'])
