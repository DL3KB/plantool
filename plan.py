#!/usr/bin/env python3
"""plan.py: check a plan of small step files, ask it what is ready, brief a step; one file, standard library only.

A plan folder holds plan.toml (the project's configuration), decisions.toml, stages/*.toml, steps/<id>.md and the
files its plan.toml names. README.md describes the format, every plan.toml key, the commands and the exit codes.

Commands (python3 -I plan.py <command> -h for details):
  check [--stage S] [--scan FILE ...]   validate everything; exit 1 on errors
  ready [--all]                         open steps whose dependencies are done, in run order
  brief <step>                          what a build agent reads: the step, its decisions' binding values, its sections
  done <step> <sha>                     mark a step done (front matter + change log)
  who <path>                            steps allowed to change a repository path
  affects <id>                          steps that use a decision or a numbered section, or depend on a step
  deps <step>                           upstream and downstream steps
  run <n>                               the steps of a run in order
  graph [--out DIR]                     graph.json + graph.md (Mermaid per stage, indexes, hours)
  snapshot <label>                      copy the plan into .history/ before edits
The plan folder: --plan DIR, else $PLAN_DIR, else the nearest folder upwards from the working directory that holds a
plan.toml, else ../plan next to this file. The configuration: --config FILE, else $PLAN_CONFIG, else
<plan folder>/plan.toml.
Exit codes: 0 ok; 1 findings; 2 usage or configuration error; 3 refused state change; 4 environment.
"""
import sys

# ---------------------------------------------------------------- version gate
# The first code that runs. This file must compile under Python 3.9 (no match statement, no except*, no f-string
# that reuses its quotes or holds a backslash inside braces), so that an old Python reaches this line.
if sys.version_info < (3, 11):
    sys.stderr.write('plan.py needs Python 3.11+, found %d.%d.%d\n' % tuple(sys.version_info[:3]))
    sys.exit(4)

import argparse  # noqa: E402  (after the version gate on purpose)
import copy  # noqa: E402
import datetime  # noqa: E402
import glob  # noqa: E402
import json  # noqa: E402
import os  # noqa: E402
import re  # noqa: E402
import shutil  # noqa: E402
import tomllib  # noqa: E402
from typing import NamedTuple  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_PLAN = os.path.normpath(os.path.join(HERE, '..', 'plan'))

# ---------------------------------------------------------------- exit codes and findings

EXIT_OK, EXIT_FINDINGS, EXIT_USAGE, EXIT_REFUSED, EXIT_ENV = 0, 1, 2, 3, 4


class Finding(NamedTuple):
    """One result of a check.

    code: 'E-<AREA>-<WHAT>' for an error, 'W-<AREA>-<WHAT>' for a warning ('V-<WHAT>' for the git checks, whose
    severity depends on the command); severity: 'error' or 'warning'; where: a plan-relative file (':<line>' when
    known) or ''; step: the step id or ''; msg: the message without the place."""
    code: str
    severity: str
    where: str
    step: str
    msg: str

    def text(self):
        return f'{self.where}: {self.msg}' if self.where else self.msg

    def line(self):
        """The text-output line: 'ERROR: <where>: <msg>' or 'warning: <where>: <msg>'."""
        return ('ERROR: ' if self.severity == 'error' else 'warning: ') + self.text()

    def as_dict(self):
        """The JSON form (section 5.4 of the build plan): the severity is the list the finding is in."""
        return {'code': self.code, 'where': self.where, 'step': self.step, 'msg': self.msg}


def error(code, where, msg, step=''):
    return Finding(code, 'error', where, step, msg)


def warning(code, where, msg, step=''):
    return Finding(code, 'warning', where, step, msg)


def exit_code(findings, strict=False):
    """The exit code of a command that reports findings: 1 when one is an error (with strict: when there is any),
    else 0."""
    if any(f.severity == 'error' for f in findings) or (strict and findings):
        return EXIT_FINDINGS
    return EXIT_OK


class Fatal(Exception):
    """Stops a command: main() prints msg on stderr and exits with code (EXIT_USAGE, EXIT_REFUSED or EXIT_ENV)."""

    def __init__(self, code, msg):
        super().__init__(msg)
        self.code, self.msg = code, msg


# ---------------------------------------------------------------- configuration: plan.toml

REQUIRED = None                    # a key without a default
STEP_STATUS = ('open', 'in_progress', 'waits', 'done', 'dropped')     # fixed
DONE_STATUS = ('done', 'in_progress', 'dropped')                      # entries of the done file
DECISION_MEANINGS = ('in_force', 'open', 'replaced', 'not_ours')      # what a decision status means to the tool
HISTORY_VCS = ('nested-git', 'project-git', 'none')
CONFIG_KEYS = {                    # [table] key: (type, default)
    'tool': {'version': ('str', ''), 'sha256': ('str', '')},
    'project': {'name': ('str', ''), 'repo': ('str', ''), 'branch': ('str', '')},
    'ids': {'step': ('list[str]', REQUIRED)},
    'steps': {'kinds': ('list[str]', []), 'proceed_past_waits': ('list[str]', []),
              'need_may_change': ('list[str]', []), 'close_without_commit': ('list[str]', [])},
    'decisions': {'letters': ('str', 'abcde'), 'connectors': ('list[str]', ['+', 'and', 'or', ',', '/']),
                  'separators': ('list[str]', []), 'sub_answers': ('str', ''),
                  'ignore': ('str', 'plan-check: ignore'),
                  'status': ('table[str]', {'binding': 'in_force', 'open': 'open', 'superseded': 'replaced',
                                            'info': 'not_ours'})},
    'files': {'scan': ('list[str]', []), 'done': ('str', 'done.toml')},
    'git': {'trailer': ('str', 'Plan-Step'), 'companions': ('list[str]', []), 'protected': ('list[str]', [])},
    'history': {'vcs': ('str', 'none'), 'track': ('list[str]', [])},
    'brief': {'preamble': ('str', ''), 'empty': ('table[str]', {})},
}
ARRAY_KEYS = {                     # [[array]] key: (type, default)
    'sections': {'id': ('str', REQUIRED), 'file': ('str', REQUIRED), 'heading': ('str', REQUIRED),
                 'name': ('str', ''), 'title': ('str', ''), 'prefix': ('str', ''), 'mention': ('str', '')},
    'forbid': {'pattern': ('str', REQUIRED), 'message': ('str', REQUIRED)},
}
FIELD_KEYS = {'type': ('str', REQUIRED), 'required': ('bool', False), 'enum': ('list', []), 'ref': ('str', ''),
              'text': ('bool', False), 'brief': ('str', ''), 'brief_section': ('str', ''), 'run': ('bool', False)}
FIELD_TYPES = ('str', 'int', 'float', 'bool', 'list[str]', 'list[int]', 'list[float]', 'table')
BRIEF_EMPTY = {'depends_on': 'nothing', 'decisions': 'none named', 'may_change': '(nothing listed)',
               'tests': 'none listed', 'stop_rules': 'none'}
TYPE_WORDS = {'str': 'a string', 'bool': 'true or false', 'int': 'an integer', 'float': 'a number',
              'table': 'a table', 'list': 'a list', 'list[str]': 'a list of strings', 'list[int]': 'a list of integers',
              'list[float]': 'a list of numbers', 'table[str]': 'a table of strings'}
SCALARS = {'str': (str,), 'bool': (bool,), 'int': (int,), 'float': (int, float), 'table': (dict,), 'list': (list,)}


def is_type(kind, v):
    """True when the TOML value v has the schema type kind ('str', 'list[int]', 'table[str]', ...)."""
    if kind.endswith(']'):
        outer, inner = kind[:-1].split('[', 1)
        if outer == 'list':
            return isinstance(v, list) and all(is_type(inner, x) for x in v)
        return isinstance(v, dict) and all(is_type(inner, x) for x in v.values())
    if isinstance(v, bool) and kind in ('int', 'float'):
        return False
    return isinstance(v, SCALARS[kind])


def compile_rx(pattern, what, flags=0):
    try:
        return re.compile(pattern, flags)
    except re.error as e:
        raise Fatal(EXIT_USAGE, f'{what} is not a valid regular expression ({e}): {pattern}') from None


class Config:
    """plan.toml, checked and filled with defaults. Unknown keys are warnings (W-CONFIG-KEY, in self.findings);
    a wrong type, a missing required key or a bad pattern raises Fatal (exit 2)."""

    def __init__(self, data, name='plan.toml'):
        self.name = name               # how messages name the file: plan.toml, or the --config path
        self.findings = []
        for key in data:
            if key not in CONFIG_KEYS and key not in ARRAY_KEYS and key != 'fields':
                self._unknown(f'[{key}]')
        t = {table: self._fill(f'[{table}]', self._table(data, table), keys) for table, keys in CONFIG_KEYS.items()}
        self.tool, self.project, self.ids, self.steps = t['tool'], t['project'], t['ids'], t['steps']
        self.decisions, self.files, self.git = t['decisions'], t['files'], t['git']
        self.history, self.brief = t['history'], t['brief']
        self.sections = [self._fill(f'[[sections]] {i}:', s, ARRAY_KEYS['sections'])
                         for i, s in enumerate(self._array(data, 'sections'), 1)]
        self.forbid = [self._fill(f'[[forbid]] {i}:', s, ARRAY_KEYS['forbid'])
                       for i, s in enumerate(self._array(data, 'forbid'), 1)]
        self.fields = {}               # project fields, in file order
        for fname, spec in self._table(data, 'fields').items():
            if not isinstance(spec, dict):
                self._fail(f'[fields] {fname} must be a table such as {{ type = "str" }}')
            self.fields[fname] = self._fill(f'[fields] {fname}:', spec, FIELD_KEYS)
        self._derive()

    def _fail(self, msg):
        raise Fatal(EXIT_USAGE, f'{self.name}: {msg}')

    def _unknown(self, what):
        self.findings.append(warning('W-CONFIG-KEY', self.name, f'unknown key {what}'))

    def _table(self, data, table):
        raw = data.get(table, {})
        if not isinstance(raw, dict):
            self._fail(f'[{table}] must be a table')
        return raw

    def _array(self, data, table):
        raw = data.get(table, [])
        if not is_type('list', raw) or not all(isinstance(x, dict) for x in raw):
            self._fail(f'[[{table}]] must be an array of tables')
        return raw

    def _fill(self, where, raw, keys):
        for k in raw:
            if k not in keys:
                self._unknown(f'{where} {k}')
        out = {}
        for k, (kind, default) in keys.items():
            if k in raw:
                if not is_type(kind, raw[k]):
                    self._fail(f'{where} {k} must be {TYPE_WORDS[kind]}')
                out[k] = raw[k]
            elif default is REQUIRED:
                self._fail(f'{where} {k} is required')
            else:
                out[k] = copy.deepcopy(default)
        return out

    def _derive(self):
        pats = self.ids['step']
        if not pats:
            self._fail('[ids] step needs at least one pattern, such as step = [\'T-\\d+\']')
        what = self.name + ': [ids] step'
        for p in pats:
            compile_rx(p, what)
        alt = '|'.join('(?:' + p + ')' for p in pats)
        self.step_id_rx = compile_rx(alt, what)
        self.step_mention_rx = compile_rx(r'(?<![\w/.-])(' + alt + r')(?![\w-])', what)
        kinds = self.steps['kinds']
        for key in ('proceed_past_waits', 'need_may_change', 'close_without_commit'):
            for k in self.steps[key]:
                if kinds and k not in kinds:
                    self._fail(f'[steps] {key} names the kind {k!r}, which is not in [steps] kinds')
        d = self.decisions
        if not d['letters'] or not all(c.isalpha() for c in d['letters']):
            self._fail('[decisions] letters must be answer letters, such as "abcde"')
        if not d['connectors'] or not all(d['connectors']):
            self._fail('[decisions] connectors must be non-empty strings')
        for st, meaning in d['status'].items():
            if meaning not in DECISION_MEANINGS:
                self._fail(f'[decisions] status {st} = {meaning!r}: the meaning must be one of '
                           f'{", ".join(DECISION_MEANINGS)}')
        if d['sub_answers']:
            compile_rx(d['sub_answers'], f'{self.name}: [decisions] sub_answers')
        if self.history['vcs'] not in HISTORY_VCS:
            self._fail(f'[history] vcs must be one of {", ".join(HISTORY_VCS)}')
        for k in self.brief['empty']:
            if k not in BRIEF_EMPTY:
                self._unknown(f'[brief] empty {k}')
        self.brief_empty = dict(BRIEF_EMPTY, **{k: v for k, v in self.brief['empty'].items() if k in BRIEF_EMPTY})
        seen = set()
        for s in self.sections:
            if s['id'] in seen or s['id'] in ('step', 'decision'):
                self._fail(f'[[sections]] id {s["id"]!r} is used twice or is a reserved reference kind')
            seen.add(s['id'])
            s['heading_rx'] = compile_rx(s['heading'], f'{self.name}: [[sections]] {s["id"]} heading', re.M)
            s['mention_rx'] = compile_rx(s['mention'], f'{self.name}: [[sections]] {s["id"]} mention') \
                if s['mention'] else None
            if s['heading_rx'].groups < 1 or (s['mention_rx'] is not None and s['mention_rx'].groups < 1):
                self._fail(f'[[sections]] {s["id"]}: heading and mention need a group for the number, such as '
                           f"'^## S-(\\d+)'")
            s['name'] = s['name'] or s['id'].replace('_', ' ')
            s['title'] = s['title'] or s['name'][:1].upper() + s['name'][1:] + 's'
        for f in self.forbid:
            f['rx'] = compile_rx(f['pattern'], f'{self.name}: [[forbid]] pattern')
        for fname, spec in self.fields.items():
            if fname in CORE_FIELDS or fname.startswith('_'):
                self._fail(f'[fields] {fname} is a core field (or starts with _); a project field needs another name')
            if spec['type'] not in FIELD_TYPES:
                self._fail(f'[fields] {fname}: type {spec["type"]!r} is not one of {", ".join(FIELD_TYPES)}')
            if spec['ref'] and spec['ref'] not in ('step', 'decision') and spec['ref'] not in seen:
                self._fail(f'[fields] {fname}: ref {spec["ref"]!r} is neither step, decision nor a [[sections]] id')

    def section(self, sid):
        return next((s for s in self.sections if s['id'] == sid), None)

    def all_fields(self):
        """Core fields, then project fields: {name: spec}."""
        return dict(CORE_FIELDS, **self.fields)

    def meaning(self, status):
        """What a decision status means: in_force, open, replaced, not_ours, or None for an unknown status."""
        return self.decisions['status'].get(status)


def find_plan_dir(flag):
    """--plan DIR, else $PLAN_DIR, else the nearest folder upwards from the working directory with a plan.toml, else
    ../plan next to plan.py when that holds one."""
    if flag:
        return flag
    if os.environ.get('PLAN_DIR'):
        return os.environ['PLAN_DIR']
    d = os.getcwd()
    while True:
        if os.path.isfile(os.path.join(d, 'plan.toml')):
            return d
        parent = os.path.dirname(d)
        if parent == d:
            break
        d = parent
    if os.path.isfile(os.path.join(DEFAULT_PLAN, 'plan.toml')):
        return DEFAULT_PLAN
    raise Fatal(EXIT_USAGE, 'no plan folder found: pass --plan DIR, set PLAN_DIR, or work inside a folder that holds '
                            'a plan.toml')


def load_config(flag, plan_dir):
    """--config FILE, else $PLAN_CONFIG, else <plan folder>/plan.toml."""
    path = flag or os.environ.get('PLAN_CONFIG') or ''
    name = path
    if not path:
        path, name = os.path.join(plan_dir, 'plan.toml'), 'plan.toml'
        if not os.path.isfile(path):
            raise Fatal(EXIT_USAGE, f'{plan_dir}: no plan.toml (the minimal one is two lines: [ids] and '
                                    f"step = ['<id pattern>']; see README.md)")
    try:
        with open(path, 'rb') as f:
            data = tomllib.load(f)
    except OSError as e:
        raise Fatal(EXIT_USAGE, f'{name}: cannot read it ({e.strerror})') from None
    except tomllib.TOMLDecodeError as e:
        raise Fatal(EXIT_USAGE, f'{name}: not valid TOML: {e}') from None
    return Config(data, name)


# ---------------------------------------------------------------- schema: step fields

CORE_FIELDS = {
    'id': {'type': 'str', 'required': True},
    'title': {'type': 'str', 'required': True},
    'stage': {'type': 'str', 'required': True},
    'run': {'type': 'int', 'required': True},
    'kind': {'type': 'str', 'required': True},
    'status': {'type': 'str', 'required': True, 'enum': list(STEP_STATUS)},
    'commit': {'type': 'str', 'required': True},
    'hours': {'type': 'list[float]', 'required': True},
    'depends_on': {'type': 'list[str]', 'required': True, 'ref': 'step'},
    'needs': {'type': 'list[str]', 'required': True},
    'decisions': {'type': 'list[str]', 'required': True, 'ref': 'decision'},
    'may_change': {'type': 'list[str]', 'required': True},
    'tests': {'type': 'list[str]', 'required': True},
    'stop_rules': {'type': 'list[str]', 'required': True, 'text': True},
    'gates': {'type': 'list[str]'},
    'replaced_by': {'type': 'str', 'ref': 'step'},
    'wait': {'type': 'table'},
}
CORE_FIELDS = {k: dict({key: default for key, (kind, default) in FIELD_KEYS.items()}, **v)
               for k, v in CORE_FIELDS.items()}


def section_key(s):
    """A section number as written in a heading or a mention: an int when it is all digits."""
    s = s or ''
    return int(s) if s.isdigit() else s


def check_step_fields(plan, sid, e, where):
    """The schema checker for one step file: every core and project field with its type, required, enum and
    reference; unknown fields warn; the per-kind rules of [steps]."""
    cfg = plan.cfg
    for f in e:
        if not f.startswith('_') and f not in CORE_FIELDS and f not in cfg.fields:
            plan.warn('W-FIELD-UNKNOWN', where, f'unknown field {f}', sid)
    for f, spec in cfg.all_fields().items():
        if f not in e:
            if spec['required']:
                plan.err('E-FIELD-MISSING', where, f'missing field {f}', sid)
            continue
        v = e[f]
        if not is_type(spec['type'], v):
            plan.err('E-FIELD-TYPE', where, f'field {f} should be {spec["type"]}', sid)
            continue
        values = v if isinstance(v, list) else [v]
        if f == 'kind' and cfg.steps['kinds'] and v not in cfg.steps['kinds']:
            plan.err('E-KIND', where, f'kind {v!r} not in {cfg.steps["kinds"]}', sid)
        elif f == 'status' and v not in STEP_STATUS:
            plan.err('E-STATUS', where, f'status {v!r} not in {list(STEP_STATUS)}', sid)
        elif spec['enum']:
            for x in values:
                if x not in spec['enum']:
                    plan.err('E-FIELD-ENUM', where, f'field {f}: {x!r} not in {spec["enum"]}', sid)
        ref = spec['ref']
        if ref == 'step':
            for x in values:
                if x not in plan.all_ids():
                    code = 'E-DEP-UNKNOWN' if f == 'depends_on' else 'E-FIELD-REF'
                    plan.err(code, where, f'{f} {x} is unknown', sid)
        elif ref == 'decision':
            for x in values:
                did = plan.aliases.get(x, x)
                if did not in plan.decisions:
                    plan.err('E-DECISION-UNKNOWN', where, f'decision {x} is not in decisions.toml', sid)
                elif cfg.meaning(plan.decisions[did].get('status')) == 'replaced':
                    plan.err('E-DECISION-REPLACED', where, f'uses superseded decision {x} '
                                                           f'(by {plan.decisions[did].get("superseded_by")})', sid)
        elif ref:
            sec, known = cfg.section(ref), plan.sections.get(ref)
            for x in values:
                if known and x not in known:
                    plan.err('E-FIELD-REF', where, f'{sec["name"]} {x} is not in {sec["file"]}', sid)
    kind, status = e.get('kind'), e.get('status')
    if status == 'done' and not e.get('commit'):
        plan.err('E-DONE-NO-COMMIT', where, 'done without a commit', sid)
    h = e.get('hours')
    if is_type('list[float]', h) and (len(h) != 2 or h[0] > h[1]):
        plan.err('E-HOURS', where, 'hours must be [low, high]', sid)
    if kind in cfg.steps['need_may_change'] and status == 'open' and not e.get('may_change'):
        plan.warn('W-SCOPE-MISSING', where, f'an open {kind} step without may_change', sid)


# ---------------------------------------------------------------- loading

FM_RE = re.compile(r'\A\+\+\+[ \t]*\n(.*?)\n\+\+\+[ \t]*\n?(.*)\Z', re.S)


class Plan:
    def __init__(self, root, cfg):
        self.root, self.cfg = root, cfg
        self.findings = []
        self.decisions, self.aliases = {}, {}
        self.steps, self.done = {}, {}
        self.stages, self.runs, self.order = {}, {}, []
        self.sections = {}             # [[sections]] id -> {number: text}
        self._load()

    def err(self, code, where, msg, step=''):
        self.findings.append(error(code, where, msg, step))

    def warn(self, code, where, msg, step=''):
        self.findings.append(warning(code, where, msg, step))

    def path(self, *p):
        return os.path.join(self.root, *p)

    def _toml(self, path):
        try:
            with open(path, 'rb') as f:
                return tomllib.load(f)
        except FileNotFoundError:
            return None
        except tomllib.TOMLDecodeError as e:
            self.err('E-TOML', os.path.relpath(path, self.root), f'TOML error: {e}')
            return None

    def _load(self):
        d = self._toml(self.path('decisions.toml')) or {}
        for e in d.get('decision', []):
            i = e.get('id')
            if not i:
                self.err('E-DECISION-ID', 'decisions.toml', f'an entry without id: {e}')
                continue
            if i in self.decisions:
                self.err('E-DECISION-DUP', 'decisions.toml', f'duplicate id {i}')
            self.decisions[i] = e
            for a in e.get('aliases', []) or []:
                self.aliases[a] = i
        done_file = self.cfg.files['done']
        dn = self._toml(self.path(done_file)) or {}
        for e in dn.get('step', []):
            if e.get('id'):
                if e['id'] in self.done:
                    self.err('E-DONE-DUP', done_file, f'duplicate id {e["id"]}', e['id'])
                self.done[e['id']] = e
        sd = self.path('stages')
        if os.path.isdir(sd):
            for fn in sorted(os.listdir(sd)):
                if not fn.endswith('.toml'):
                    continue
                t = self._toml(os.path.join(sd, fn)) or {}
                if 'order' in t:
                    self.order = t['order']
                for s in t.get('stage', []):
                    if s.get('id') in self.stages:
                        self.err('E-STAGE-DUP', f'stages/{fn}', f'duplicate stage {s.get("id")}')
                    self.stages[s.get('id')] = dict(s, _file=fn)
                for r in t.get('run', []):
                    if r.get('id') in self.runs:
                        self.err('E-RUN-DUP', f'stages/{fn}', f'duplicate run {r.get("id")}')
                    self.runs[r.get('id')] = dict(r, _file=fn)
        st = self.path('steps')
        if os.path.isdir(st):
            for fn in sorted(os.listdir(st)):
                if not fn.endswith('.md'):
                    continue
                with open(os.path.join(st, fn), encoding='utf-8') as f:
                    text = f.read()
                m = FM_RE.match(text)
                if not m:
                    self.err('E-FRONT-MATTER', f'steps/{fn}', 'no +++ front matter at the top')
                    continue
                try:
                    fm = tomllib.loads(m.group(1))
                except tomllib.TOMLDecodeError as e:
                    self.err('E-TOML', f'steps/{fn}', f'front matter TOML error: {e}')
                    continue
                fm['_file'] = fn
                fm['_body'] = m.group(2)
                sid = fm.get('id')
                if sid != fn[:-3]:
                    self.err('E-STEP-ID', f'steps/{fn}', f'id {sid!r} does not match the file name')
                if sid in self.steps:
                    self.err('E-STEP-DUP', f'steps/{fn}', f'duplicate id {sid}')
                self.steps[sid] = fm
        for sec in self.cfg.sections:
            texts = self.sections[sec['id']] = {}
            p = self.path(sec['file'])
            if not os.path.isfile(p):
                continue
            with open(p, encoding='utf-8') as f:
                text = f.read()
            heads = list(sec['heading_rx'].finditer(text))
            for i, h in enumerate(heads):
                end = heads[i + 1].start() if i + 1 < len(heads) else len(text)
                n = section_key(h.group(1))
                if n in texts:
                    self.err('E-SECTION-DUP', sec['file'], f'{sec["prefix"]}{n} twice')
                texts[n] = text[h.start():end].strip()

    # ------------------------------------------------------------ helpers

    def all_ids(self):
        return set(self.steps) | set(self.done)

    def is_done(self, sid):
        if sid in self.steps:
            return self.steps[sid].get('status') == 'done'
        if sid in self.done:
            return self.done[sid].get('status', 'done') == 'done'
        return False

    def status(self, sid):
        if sid in self.steps:
            return self.steps[sid].get('status', '?')
        if sid in self.done:
            return self.done[sid].get('status', 'done')
        return 'unknown'

    def title(self, sid):
        e = self.steps.get(sid) or self.done.get(sid) or {}
        return e.get('title', '')

    def stage_rank(self, stage):
        return self.order.index(stage) if stage in self.order else len(self.order)

    def runs_in_order(self):
        return sorted(self.runs.values(), key=lambda r: (self.stage_rank(r.get('stage')), r.get('id', 0)))

    def ordered_step_ids(self):
        out, seen = [], set()
        for r in self.runs_in_order():
            for s in r.get('steps', []):
                if s not in seen:
                    out.append(s)
                    seen.add(s)
        for s in sorted(self.all_ids()):
            if s not in seen:
                out.append(s)
        return out

    def letters_class(self):
        return '[' + ''.join(re.escape(c) for c in self.cfg.decisions['letters']) + ']'

    def decision_value_letters(self, did):
        """The answer letters of a choice value such as "b+c", or None for a text value."""
        v = str(self.decisions[did].get('value', '')).strip().replace(' ', '')
        lc = self.letters_class()
        return set(v.split('+')) if re.fullmatch(f'{lc}(?:\\+{lc})*', v) else None

    def mention_regex(self):
        ids = sorted(set(self.decisions) | set(self.aliases), key=len, reverse=True)
        if not ids:
            return None
        alt = '|'.join(re.escape(i) for i in ids)
        lc = self.letters_class()
        conn = '|'.join(re.escape(c) for c in self.cfg.decisions['connectors'])
        return re.compile(r'(?<![\w/.-])(' + alt + r')\s+(' + lc + r'(?:\s*(?:' + conn + r')\s*' + lc + r')*)(?![\w-])')

    def mentioned_letters(self, text):
        """The single answer letters of a mention's value part; the letters inside connector words do not count."""
        return set(re.findall(r'(?<![A-Za-z])' + self.letters_class() + r'(?![A-Za-z])', text))

    def section_of(self, x):
        """(section, number) when x names a numbered section by its prefix, such as '<prefix>3', else (None, None)."""
        for sec in self.cfg.sections:
            if sec['prefix'] and x.startswith(sec['prefix']) and len(x) > len(sec['prefix']):
                return sec, section_key(x[len(sec['prefix']):])
        return None, None

    def section_fields(self, sid):
        """The project fields that refer to the section with this id."""
        return [f for f, spec in self.cfg.fields.items() if spec['ref'] == sid]

    def upstream(self, sid):
        out, todo = [], list((self.steps.get(sid) or {}).get('depends_on', []))
        while todo:
            x = todo.pop()
            if x in out:
                continue
            out.append(x)
            todo.extend((self.steps.get(x) or {}).get('depends_on', []))
        return out

    def downstream(self, sid):
        rev = {}
        for s, e in self.steps.items():
            for d in e.get('depends_on', []):
                rev.setdefault(d, []).append(s)
        out, todo = [], list(rev.get(sid, []))
        while todo:
            x = todo.pop()
            if x in out:
                continue
            out.append(x)
            todo.extend(rev.get(x, []))
        return out


# ---------------------------------------------------------------- check

def scan_text(plan, where, text, rx, used=None, step=''):
    """Forbidden lines, decision mentions against their binding values, section numbers and step ids in a text."""
    cfg = plan.cfg
    ignore = cfg.decisions['ignore']
    for ln, line in enumerate(text.splitlines(), 1):
        if ignore and ignore in line:
            continue
        at = f'{where}:{ln}'
        for rule in cfg.forbid:
            if rule['rx'].search(line):
                plan.err('E-FORBID', at, rule['message'], step)
        if rx:
            for m in rx.finditer(line):
                did = plan.aliases.get(m.group(1), m.group(1))
                # single letters only: the letters inside connector words are not answers
                letters = plan.mentioned_letters(m.group(2))
                e = plan.decisions[did]
                st = e.get('status')
                if cfg.meaning(st) == 'replaced':
                    plan.err('E-MENTION-REPLACED', at, f'mentions „{m.group(0).strip()}“ but {did} is {st}'
                                                       f' (by {e.get("superseded_by") or "?"})', step)
                    continue
                allowed = plan.decision_value_letters(did)
                if allowed is not None and not letters <= allowed:
                    plan.err('E-MENTION-VALUE', at, f'mentions „{m.group(0).strip()}“ but {did} = {e.get("value")}'
                                                    f' ({st})', step)
                if used is not None:
                    used.add(did)
        for sec in cfg.sections:
            known = plan.sections.get(sec['id'])
            if sec['mention_rx'] is None or not known:
                continue
            for m in sec['mention_rx'].finditer(line):
                for g in m.groups():
                    if g and section_key(g) not in known:
                        plan.err('E-SECTION-MENTION', at, f'{sec["name"]} {g} does not exist in {sec["file"]}', step)
        if plan.steps or plan.done:
            for m in cfg.step_mention_rx.finditer(line):
                if m.group(1) not in plan.all_ids():
                    plan.warn('W-STEP-MENTION', at, f'mentions {m.group(1)}, which is neither a step file nor in '
                                                    f'{cfg.files["done"]}', step)


def read_text(path):
    with open(path, encoding='utf-8') as f:
        return f.read()


def cmd_check(plan, args):
    cfg = plan.cfg
    rx = plan.mention_regex()
    done_file = cfg.files['done']
    # decisions
    for did, e in plan.decisions.items():
        for f in ('value', 'status', 'meaning', 'date'):
            if not str(e.get(f, '')).strip():
                plan.err('E-DECISION-FIELD', 'decisions.toml', f'{did}: missing {f}')
        if cfg.meaning(e.get('status')) is None:
            plan.err('E-DECISION-STATUS', 'decisions.toml',
                     f'{did}: status {e.get("status")!r} not in {sorted(cfg.decisions["status"])}')
        elif cfg.meaning(e.get('status')) == 'replaced' and e.get('superseded_by') not in plan.decisions:
            plan.err('E-DECISION-SUPERSEDED-BY', 'decisions.toml',
                     f'{did}: superseded_by {e.get("superseded_by")!r} is not a decision')
    # the done file
    for sid, e in plan.done.items():
        if e.get('status', 'done') not in DONE_STATUS:
            plan.err('E-DONE-STATUS', done_file, f'{sid}: status {e.get("status")!r} not in {list(DONE_STATUS)}', sid)
        if sid in plan.steps:
            plan.err('E-DONE-TWICE', done_file, f'{sid}: both in {done_file} and steps/', sid)
        if not cfg.step_id_rx.fullmatch(str(sid)):
            plan.err('E-STEP-ID-PATTERN', done_file, f'{sid}: the id matches no [ids] step pattern', sid)
    # stages and runs
    if not plan.order:
        plan.warn('W-ORDER-MISSING', 'stages/order.toml', 'no order list')
    run_of = {}
    for rid, r in plan.runs.items():
        where = f'stages/{r["_file"]}'
        if r.get('stage') not in plan.stages:
            plan.err('E-RUN-STAGE', where, f'run {rid} has unknown stage {r.get("stage")!r}')
        for s in r.get('steps', []):
            if s not in plan.all_ids():
                plan.err('E-RUN-STEP', where, f'run {rid} lists {s}, which has no step file and no {done_file} entry')
            if s in run_of:
                plan.err('E-RUN-TWICE', where, f'{s} is in run {run_of[s]} and run {rid}', s)
            run_of[s] = rid
    for sid in plan.done:
        if sid not in run_of:
            plan.warn('W-DONE-NO-RUN', done_file, f'{sid}: in no run', sid)
    # steps
    only = set(args.stage or [])
    for sid, e in plan.steps.items():
        if only and e.get('stage') not in only:
            continue
        where = f'steps/{e["_file"]}'
        if not cfg.step_id_rx.fullmatch(str(sid)):
            plan.err('E-STEP-ID-PATTERN', where, f'the id {sid!r} matches no [ids] step pattern', sid)
        check_step_fields(plan, sid, e, where)
        if run_of.get(sid) != e.get('run'):
            plan.err('E-RUN-MISMATCH', where, f'run = {e.get("run")} but the stages list it in run {run_of.get(sid)}',
                     sid)
        r = plan.runs.get(e.get('run'))
        if r and r.get('stage') != e.get('stage'):
            plan.err('E-STAGE-MISMATCH', where, f'stage {e.get("stage")} but run {e.get("run")} belongs to '
                                                f'{r.get("stage")}', sid)
        if sid in plan.upstream(sid):
            plan.err('E-DEP-CYCLE', where, 'depends on itself through a cycle', sid)
        used = set()
        scan_text(plan, where, e.get('_body', ''), rx, used, sid)
        for s in e.get('stop_rules', []):
            scan_text(plan, where + ' (stop_rules)', s, rx, used, sid)
        missing = sorted(used - {plan.aliases.get(d, d) for d in e.get('decisions', [])})
        if missing:
            plan.warn('W-DECISION-UNNAMED', where, f'the text names {", ".join(missing)}; add to front matter '
                                                   f'decisions', sid)
    # the scanned files ([files] scan) and the section files
    reported = set()
    for pat in cfg.files['scan']:
        if any(c in pat for c in '*?['):
            for rel in sorted(glob.glob(pat, root_dir=plan.root)):
                if os.path.isfile(plan.path(rel)):
                    scan_text(plan, rel, read_text(plan.path(rel)), rx)
        elif os.path.isfile(plan.path(pat)):
            scan_text(plan, pat, read_text(plan.path(pat)), rx)
        elif not only:
            plan.warn('W-FILE-MISSING', pat, 'missing (named in [files] scan)')
            reported.add(pat)
    for sec in cfg.sections:
        if not only and sec['file'] not in reported and not os.path.isfile(plan.path(sec['file'])):
            plan.warn('W-FILE-MISSING', sec['file'], f'missing (named in [[sections]] {sec["id"]})')
            reported.add(sec['file'])
    for f in args.scan or []:
        scan_text(plan, f, read_text(f), rx)
    findings = cfg.findings + plan.findings
    warnings = [f for f in findings if f.severity == 'warning']
    errors = [f for f in findings if f.severity == 'error']
    for f in warnings + errors:
        print(f.line())
    counts = [f'{len(plan.steps)} step files', f'{len(plan.done)} done entries', f'{len(plan.decisions)} decisions',
              f'{len(plan.runs)} runs'] + [f'{len(plan.sections[s["id"]])} {s["name"]}s' for s in cfg.sections]
    print(f'{", ".join(counts)}; {len(errors)} errors, {len(warnings)} warnings')
    return exit_code(findings)


# ---------------------------------------------------------------- queries

def cmd_ready(plan, args):
    shown = 0
    for sid in plan.ordered_step_ids():
        e = plan.steps.get(sid)
        if not e or e.get('status') != 'open':
            continue
        blockers = [d for d in e.get('depends_on', []) if not plan.is_done(d)]
        if blockers and not args.all:
            continue
        mark = 'READY  ' if not blockers else 'blocked'
        hours = e.get('hours', ['?', '?'])
        line = f'{mark} {sid:12} run {e.get("run")}  {e.get("title")}  ({hours[0]}-{hours[-1]} h)'
        if blockers:
            line += f'  waits for: {", ".join(blockers)}'
        if e.get('needs'):
            line += f'  needs: {"; ".join(e["needs"])}'
        print(line)
        shown += 1
    if not shown:
        print('nothing ready')
    return 0


def cmd_brief(plan, args):
    cfg = plan.cfg
    e = plan.steps.get(args.step)
    if not e:
        print(f'no step file for {args.step}', file=sys.stderr)
        return 1
    print(f'# Brief for {args.step}: {e.get("title")}  (stage {e.get("stage")}, run {e.get("run")}, {e.get("kind")}, '
          f'status {e.get("status")})')
    print()
    if cfg.brief['preamble']:
        print(cfg.brief['preamble'].rstrip('\n'))
    print(f'Hours: {e.get("hours")}' + ''.join(f'   {spec["brief"]}: {e.get(f)}'
                                               for f, spec in cfg.fields.items() if spec['brief']))
    if e.get('needs'):
        print('Outside prerequisites: ' + '; '.join(e['needs']))
    empty = cfg.brief_empty
    print('\n## Depends on')
    deps = e.get('depends_on', []) or []
    if not deps:
        print(f'- {empty["depends_on"]}')
    for d in deps:
        c = (plan.steps.get(d) or plan.done.get(d) or {}).get('commit', '')
        print(f'- {d} {plan.title(d)}: {plan.status(d)}{" at " + c if c else ""}')
    print('\n## Decisions this step relies on (binding values)')
    ids = list(e.get('decisions', []))
    if not ids:
        print(f'- {empty["decisions"]}')
    for d in ids:
        did = plan.aliases.get(d, d)
        x = plan.decisions.get(did)
        if not x:
            print(f'- {d}: UNKNOWN (not in decisions.toml)')
            continue
        print(f'- {did} = {x.get("value")} ({x.get("status")}, {x.get("date")}): {x.get("meaning")}')
    for f, spec in cfg.fields.items():
        sec = cfg.section(spec['ref'])
        if sec is None or not e.get(f):
            continue
        print(f'\n## {sec["title"]}')
        texts = plan.sections.get(sec['id'], {})
        for n in (e[f] if isinstance(e[f], list) else [e[f]]):
            print(texts.get(n, f'## {sec["prefix"]}{n}: MISSING in {sec["file"]}'))
            print()
    print('\n## May change')
    for g in e.get('may_change', []) or [empty['may_change']]:
        print(f'- {g}')
    print('\n## Tests\n' + ('\n'.join(f'- {t}' for t in e.get('tests', [])) or f'- {empty["tests"]}'))
    print('\n## Stop rules\n' + ('\n'.join(f'- {s}' for s in e.get('stop_rules', [])) or f'- {empty["stop_rules"]}'))
    for f, spec in cfg.fields.items():
        v = e.get(f)
        if spec['brief_section'] and v:
            body = '\n'.join(f'- {x}' for x in v) if isinstance(v, list) else str(v)
            print(f'\n## {spec["brief_section"]}\n' + body)
    print('\n## The step\n' + e.get('_body', '').strip())
    down = plan.downstream(args.step)
    if down:
        print('\n## Later steps that depend on this one (edit their text directly if your work changes what they need)')
        print(', '.join(down))
    return 0


def set_front_field(text, field, value):
    pat = re.compile(r'^(' + re.escape(field) + r'\s*=\s*)("[^"\n]*")', re.M)
    m = FM_RE.match(text)
    fm = m.group(1)
    if not pat.search(fm):
        fm += f'\n{field} = "{value}"'
    else:
        fm = pat.sub(lambda mm: mm.group(1) + json.dumps(value, ensure_ascii=False), fm, count=1)
    return '+++\n' + fm + '\n+++\n' + m.group(2)


def append_change_log(text, line):
    if '\n## Change log' not in text:
        text = text.rstrip('\n') + '\n\n## Change log\n'
    return text.rstrip('\n') + '\n' + line + '\n'


def cmd_done(plan, args):
    e = plan.steps.get(args.step)
    if not e:
        print(f'no step file for {args.step}', file=sys.stderr)
        return 1
    if not re.match(r'^[0-9a-f]{7,40}$|^none$', args.sha):
        print('sha must be a commit sha or "none"', file=sys.stderr)
        return 1
    p = plan.path('steps', e['_file'])
    text = read_text(p)
    text = set_front_field(text, 'status', 'done')
    text = set_front_field(text, 'commit', args.sha)
    today = datetime.date.today().isoformat()
    text = append_change_log(text, f'- {today}: done at {args.sha}' + (f' ({args.note})' if args.note else ''))
    with open(p, 'w', encoding='utf-8') as f:
        f.write(text)
    print(f'{args.step}: done at {args.sha}')
    return 0


def glob_rx(g):
    out, i = '', 0
    while i < len(g):
        if g.startswith('**', i):
            out += '.*'
            i += 2
            if g.startswith('/', i):
                i += 1
                out += '(?:/)?'
        elif g[i] == '*':
            out += '[^/]*'
            i += 1
        elif g[i] == '?':
            out += '[^/]'
            i += 1
        else:
            out += re.escape(g[i])
            i += 1
    return re.compile('^' + out + '$')


def repo_root(plan):
    """The project repository's folder from [project] repo (relative to the plan folder), or '' when not set."""
    repo = plan.cfg.project['repo']
    return os.path.normpath(os.path.join(os.path.abspath(plan.root), repo)) if repo else ''


def cmd_who(plan, args):
    p = args.path
    root = repo_root(plan)
    if root and p.startswith(root + '/'):
        p = p[len(root) + 1:]
    hits = []
    for sid in plan.ordered_step_ids():
        e = plan.steps.get(sid)
        if not e:
            continue
        for g in e.get('may_change', []):
            if glob_rx(g).match(p) or p in g:
                hits.append((sid, g))
                break
    for sid, g in hits:
        print(f'{sid:12} {plan.status(sid):8} run {plan.steps[sid].get("run")}  via {g}')
    if not hits:
        print('no step lists it')
    return 0


def cmd_affects(plan, args):
    x = args.id
    sec, n = plan.section_of(x)
    if x in plan.decisions or x in plan.aliases:
        did = plan.aliases.get(x, x)
        d = plan.decisions[did]
        print(f'{did} = {d.get("value")} ({d.get("status")}): {d.get("meaning")}')
        rx = plan.mention_regex()
        for sid in plan.ordered_step_ids():
            e = plan.steps.get(sid)
            if not e:
                continue
            named = did in [plan.aliases.get(i, i) for i in e.get('decisions', [])]
            mentioned = any(plan.aliases.get(mm.group(1), mm.group(1)) == did for mm in rx.finditer(e.get('_body', '')))
            if named or mentioned:
                print(f'  {sid:12} {e.get("status"):6} run {e.get("run")}  {e.get("title")}')
    elif sec is not None:
        print(plan.sections.get(sec['id'], {}).get(n, f'{x} missing').split('\n')[0])
        fields = plan.section_fields(sec['id'])
        for sid in plan.ordered_step_ids():
            e = plan.steps.get(sid)
            if e and any(n in (e.get(f) if isinstance(e.get(f), list) else [e.get(f)]) for f in fields):
                print(f'  {sid:12} {e.get("status"):6} run {e.get("run")}  {e.get("title")}')
    elif x in plan.all_ids():
        for s in plan.downstream(x):
            print(f'  {s:12} {plan.status(s):6} {plan.title(s)}')
    else:
        names = ''.join(f', {s["name"]} ({s["prefix"]}<n>)' for s in plan.cfg.sections if s['prefix'])
        print(f'{x}: not a decision{names} or step')
        return 1
    return 0


def cmd_deps(plan, args):
    print('upstream (must be done first):')
    for s in plan.upstream(args.step):
        print(f'  {s:12} {plan.status(s):11} {plan.title(s)}')
    print('downstream (depend on it):')
    for s in plan.downstream(args.step):
        print(f'  {s:12} {plan.status(s):11} {plan.title(s)}')
    return 0


def cmd_run(plan, args):
    r = plan.runs.get(args.n)
    if not r:
        print(f'no run {args.n}')
        return 1
    shown = [f for f, spec in plan.cfg.fields.items() if spec['run']]
    print(f'Run {args.n} ({r.get("stage")}): {r.get("title")}')
    lo = hi = 0.0
    for s in r.get('steps', []):
        e = plan.steps.get(s) or plan.done.get(s) or {}
        h = e.get('hours') or [0, 0]
        lo, hi = lo + h[0], hi + h[1]
        extra = ''.join(f'  {f}: {e[f]}' for f in shown if e.get(f) and e.get(f) != 'none')
        print(f'  {s:12} {plan.status(s):11} {e.get("kind", ""):9} {h[0]}-{h[1]} h  {e.get("title", "")}{extra}')
    print(f'  hours {lo:g}-{hi:g}')
    for i, lens in enumerate(r.get('review', []), 1):
        print(f'  review lens {i}: {lens}')
    if r.get('look'):
        print(f'  look checkpoint: {r["look"]}')
    return 0


def node(s):
    return re.sub(r'[^A-Za-z0-9]', '_', s)


def cmd_graph(plan, args):
    cfg = plan.cfg
    out = args.out or plan.path('graph')
    os.makedirs(out, exist_ok=True)
    nodes, edges = [], []
    for sid in plan.ordered_step_ids():
        e = plan.steps.get(sid) or plan.done.get(sid) or {}
        nodes.append({'id': sid, 'type': 'step', 'title': e.get('title', ''), 'stage': e.get('stage', ''),
                      'run': e.get('run'), 'status': plan.status(sid), 'hours': e.get('hours')})
        for d in e.get('depends_on', []) or []:
            edges.append({'from': d, 'to': sid, 'type': 'depends_on'})
        for n in e.get('needs', []) or []:
            edges.append({'from': 'ext:' + n, 'to': sid, 'type': 'needs'})
        for d in e.get('decisions', []) or []:
            edges.append({'from': plan.aliases.get(d, d), 'to': sid, 'type': 'decides'})
        for f, spec in cfg.fields.items():
            sec = cfg.section(spec['ref'])
            if sec is not None:
                for n in (e.get(f) if isinstance(e.get(f), list) else [e[f]] if e.get(f) else []):
                    edges.append({'from': f'{sec["prefix"]}{n}', 'to': sid, 'type': sec['id']})
        for g in e.get('may_change', []) or []:
            edges.append({'from': sid, 'to': 'file:' + g, 'type': 'changes'})
        for t in e.get('tests', []) or []:
            edges.append({'from': 'test:' + t, 'to': sid, 'type': 'tests'})
    for did, d in plan.decisions.items():
        nodes.append({'id': did, 'type': 'decision', 'value': d.get('value'), 'status': d.get('status'),
                      'meaning': d.get('meaning')})
    for sec in cfg.sections:
        for n, text in plan.sections[sec['id']].items():
            nodes.append({'id': f'{sec["prefix"]}{n}', 'type': sec['id'],
                          'title': text.split('\n')[0].lstrip('#').strip()})
    with open(os.path.join(out, 'graph.json'), 'w', encoding='utf-8') as f:
        json.dump({'nodes': nodes, 'edges': edges}, f, ensure_ascii=False, indent=1)
    name = cfg.project['name']
    md = [f'# Plan graph{": " + name if name else ""} (generated by plan.py graph; do not edit)', '']
    md.append('Order: ' + ' → '.join(plan.order))
    md.append('')
    for st in sorted(plan.stages, key=plan.stage_rank):
        ids = [s for s in plan.ordered_step_ids()
               if ((plan.steps.get(s) or plan.done.get(s) or {}).get('stage') == st)]
        open_ids = [s for s in ids if plan.status(s) != 'done']
        if not open_ids:
            continue
        md.append(f'## {st}: {plan.stages[st].get("title", "")}')
        md.append('')
        md.append('```mermaid')
        md.append('flowchart LR')
        shown = set(open_ids)
        for s in open_ids:
            for d in (plan.steps.get(s) or {}).get('depends_on', []):
                shown.add(d)
        for s in [x for x in plan.ordered_step_ids() if x in shown]:
            cls = {'done': 'done', 'in_progress': 'prog'}.get(plan.status(s), 'open')
            label = (s + ' ' + plan.title(s))[:48].replace('"', "'")
            md.append(f'  {node(s)}["{label}"]:::{cls}')
        ext = {}
        for s in open_ids:
            e = plan.steps.get(s) or {}
            for d in e.get('depends_on', []):
                md.append(f'  {node(d)} --> {node(s)}')
            for n in e.get('needs', []):
                k = ext.setdefault(n, f'ext{len(ext) + 1}')
                md.append(f'  {k}{{{{"{n[:40]}"}}}}:::ext -.-> {node(s)}')
        md.append('  classDef done fill:#e6e6e6,stroke:#999,color:#555;')
        md.append('  classDef prog fill:#dbeafe,stroke:#1d4ed8;')
        md.append('  classDef open fill:#fff,stroke:#333;')
        md.append('  classDef ext fill:#fff3cd,stroke:#b58900;')
        md.append('```')
        md.append('')
    md.append('## Decisions → steps')
    rx = plan.mention_regex()
    for did, d in plan.decisions.items():
        users = [s for s, e in plan.steps.items() if did in [plan.aliases.get(i, i) for i in e.get('decisions', [])]
                 or (rx and any(plan.aliases.get(m.group(1), m.group(1)) == did for m in rx.finditer(e.get('_body', ''))))]
        if users:
            md.append(f'- **{did} = {d.get("value")}** ({d.get("status")}): {", ".join(sorted(users))}')
    md.append('')
    for sec in cfg.sections:
        md.append(f'## {sec["title"]} → steps')
        fields = plan.section_fields(sec['id'])
        for n in sorted(plan.sections[sec['id']], key=lambda k: (isinstance(k, str), str(k).zfill(12))):
            users = [s for s, e in plan.steps.items()
                     if any(n in (e.get(f) if isinstance(e.get(f), list) else [e.get(f)]) for f in fields)]
            if users:
                md.append(f'- {sec["prefix"]}{n}: {", ".join(sorted(users))}')
        md.append('')
    md.append('## Files → steps (may_change)')
    files = {}
    for s, e in plan.steps.items():
        for g in e.get('may_change', []):
            files.setdefault(g, []).append(s)
    for g in sorted(files):
        md.append(f'- `{g}`: {", ".join(sorted(files[g]))}')
    md.append('')
    md.append('## Hours (open steps)')
    tot_lo = tot_hi = 0.0
    for r in plan.runs_in_order():
        lo = hi = 0.0
        for s in r.get('steps', []):
            e = plan.steps.get(s)
            if e and e.get('status') == 'open':
                lo, hi = lo + e['hours'][0], hi + e['hours'][1]
        if hi:
            md.append(f'- run {r["id"]} ({r.get("stage")}): {lo:g}-{hi:g} h')
            tot_lo, tot_hi = tot_lo + lo, tot_hi + hi
    md.append(f'- total: {tot_lo:g}-{tot_hi:g} h')
    with open(os.path.join(out, 'graph.md'), 'w', encoding='utf-8') as f:
        f.write('\n'.join(md) + '\n')
    print(f'wrote {out}/graph.json ({len(nodes)} nodes, {len(edges)} edges) and graph.md')
    return 0


def cmd_snapshot(plan, args):
    stamp = datetime.datetime.now().strftime('%Y%m%d-%H%M%S')
    dst = plan.path('.history', f'{stamp}-{re.sub(r"[^A-Za-z0-9_.-]", "_", args.label)}')
    shutil.copytree(plan.root, dst, ignore=shutil.ignore_patterns('.history', 'graph', 'archive'))
    print(dst)
    return 0


# ---------------------------------------------------------------- command line

COMMANDS = {'check': cmd_check, 'ready': cmd_ready, 'brief': cmd_brief, 'done': cmd_done, 'who': cmd_who,
            'affects': cmd_affects, 'deps': cmd_deps, 'run': cmd_run, 'graph': cmd_graph, 'snapshot': cmd_snapshot}


def parser():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--plan', help='the plan folder (else $PLAN_DIR, else the nearest folder upwards with a plan.toml, '
                                   'else ../plan next to plan.py)')
    ap.add_argument('--config', help='the configuration file (else $PLAN_CONFIG, else <plan folder>/plan.toml)')
    sub = ap.add_subparsers(dest='cmd', required=True)
    p = sub.add_parser('check')
    p.add_argument('--stage', action='append', help='only check the steps of this stage; repeatable')
    p.add_argument('--scan', nargs='*', help='more files to scan for decision mentions (e.g. a run script)')
    p = sub.add_parser('ready')
    p.add_argument('--all', action='store_true', help='also list blocked open steps')
    p = sub.add_parser('brief')
    p.add_argument('step')
    p = sub.add_parser('done')
    p.add_argument('step')
    p.add_argument('sha')
    p.add_argument('--note', default='')
    p = sub.add_parser('who')
    p.add_argument('path')
    p = sub.add_parser('affects')
    p.add_argument('id')
    p = sub.add_parser('deps')
    p.add_argument('step')
    p = sub.add_parser('run')
    p.add_argument('n', type=int)
    p = sub.add_parser('graph')
    p.add_argument('--out')
    p = sub.add_parser('snapshot')
    p.add_argument('label')
    return ap


def main(argv=None):
    """Run one command; returns its exit code (argparse exits with 2 on a usage error)."""
    args = parser().parse_args(argv)
    try:
        root = find_plan_dir(args.plan)
        cfg = load_config(args.config, root)
        if args.cmd != 'check':
            for f in cfg.findings:
                print(f.line(), file=sys.stderr)
        return COMMANDS[args.cmd](Plan(root, cfg), args)
    except Fatal as e:
        print(f'plan.py: {e.msg}', file=sys.stderr)
        return e.code


if __name__ == '__main__':
    sys.exit(main())
