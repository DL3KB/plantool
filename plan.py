#!/usr/bin/env python3
"""plan.py: check a plan of small step files, ask it what is ready, brief a step; one file, standard library only.

A plan folder holds plan.toml (the project's configuration), decisions.toml, externals.toml (optional),
stages/*.toml, steps/<id>.md and the files its plan.toml names. README.md describes the format, every plan.toml key,
the commands and the exit codes.

Commands (python3 -I plan.py <command> -h for details):
  check [--stage S] [--scan FILE ...] [--strict] [--git]   validate everything (--git: statuses against git); exit 1
                                        on errors (--strict: on any finding)
  ready [--all] [--run N]               open steps without a blocker, in run order; --all adds the blocked ones
  brief <step> [--raw]                  what a build agent reads: the step, its decisions' binding values, its sections;
                                        last its size and that of the files every agent also reads ([brief])
  start <step> [--force REASON]         set an open step without blockers in progress (events.jsonl); refused when
                                        it is blocked, done, dropped or waits; in progress already: no-op
  done <step> <sha|none> [--force REASON]   verify the commit, then mark the step done (front matter, change log,
                                        events.jsonl); refused on V-SHA, V-ANCESTOR, V-DEPS; the same sha again: no-op
  verify <step> [--sha S] | --run N | --range A..B [--record]   the git checks; read only unless --record
  wait <step> --on ID [--note TEXT]     set an open step or one in progress to wait on a decision or external,
                                        with a resume note that brief prints first (events.jsonl)
  resume <step>                         set a waiting step back to the status it had (events.jsonl)
  who <path>                            steps whose may_change matches a repository path (git's glob rules)
  tests-for <path> ... [--all]          the tests of the steps done, in progress or waiting (--all: every step)
                                        whose may_change covers one of the paths
  affects <id>                          steps that use a decision, an external or a numbered section, or depend on
                                        a step
  deps <step>                           upstream and downstream steps
  run <n>                               the steps of a run in order
  graph [--mermaid] [--out DIR]         the typed graph on stdout (--mermaid: one flowchart per stage); files only
                                        with --out (graph.json and graph.md)
  log [--run N | --range A..B]          commits with the steps they name (trailer) or that record them; read only
  times [--run N] [--by-kind] [--remaining] [--source events|git]   actual minutes against the estimates, per step,
                                        kind and run; the remaining time from the kinds' median ratios
  status [--run N] [--source events|git]   per run its steps by status, actual time and remaining time; the next run
                                        (or run N), what holds it back and its gates; the open decisions with their
                                        age; the last recorded verify; the remaining time
  decisions [--open]                    the decision register and the question queue (open decisions, oldest first,
                                        with their age and the steps they block)
  snapshot <label> [--init-repo]        the plan history: a commit of the plan's files in the plan's own git
                                        repository (vcs nested-git), or a copy in .history/ (vcs none)
  diff [A] [B] | --run N [--stat|--full]   what changed between snapshots, since one, or during run N
  init [DIR]                            a new plan folder (default ./plan; refused unless new or empty) that pins this
                                        plan.py's version and sha256
  doctor                                Python, git, the plan folder and plan.toml, this plan.py against the pinned
                                        version and sha256, the project repository and the plan history; exit 1 on a
                                        problem
  agents-md                             the block for a project's AGENTS.md or CLAUDE.md (at most 10 lines of
                                        Markdown: how agents run this tool); prints it, writes nothing
  --version                             this plan.py's version
Output: results on stdout, diagnostics on stderr. --json (before or after the command) gives the read commands' result
as one JSON document, {"schema": "plan/1", "command", "ok", "errors", "warnings", "data"}; --quiet leaves out
summary and confirmation lines. The plan folder: --plan DIR, else $PLAN_DIR, else the nearest folder upwards from the
working directory that holds a plan.toml, else ../plan next to this file. The configuration: --config FILE, else
$PLAN_CONFIG, else <plan folder>/plan.toml.
Exit codes: 0 ok; 1 findings; 2 usage or configuration error, or a malformed file ('<file>:<line>:<col>: <message>'
on stderr); 3 refused state change; 4 environment (git or the repository missing, a shallow clone, a git call
failing), or a defect of plan.py ('plan.py: internal error: ...'). Every write is atomic; read commands write
nothing; git runs read only on a project repository. Output is UTF-8.
"""
import sys

# ---------------------------------------------------------------- version gate
# The first code that runs. This file must compile under Python 3.9 (no match statement, no except*, no f-string
# that reuses its quotes or holds a backslash inside braces), so that an old Python reaches this line.
if sys.version_info < (3, 11):
    sys.stderr.write('plan.py needs Python 3.11+, found %d.%d.%d\n' % tuple(sys.version_info[:3]))
    sys.exit(4)

import argparse  # noqa: E402  (after the version gate on purpose)
import bisect  # noqa: E402
import contextlib  # noqa: E402
import copy  # noqa: E402
import datetime  # noqa: E402
import errno  # noqa: E402
import fnmatch  # noqa: E402
import glob  # noqa: E402
import hashlib  # noqa: E402
import json  # noqa: E402
import math  # noqa: E402
import os  # noqa: E402
import re  # noqa: E402
import shlex  # noqa: E402
import shutil  # noqa: E402
import stat  # noqa: E402
import statistics  # noqa: E402
import subprocess  # noqa: E402
import tempfile  # noqa: E402
import tomllib  # noqa: E402
import traceback  # noqa: E402
from concurrent.futures import ThreadPoolExecutor  # noqa: E402
from typing import NamedTuple  # noqa: E402

VERSION = '1.0.1'                  # this plan.py's version: --version, init's [tool] pin, doctor; CHANGELOG.md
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
        """The text-output line: 'ERROR: <where>: <msg>' or 'warning: <where>: <msg>'; a git check names its code
        before the message, since the command sets its severity ('ERROR: commit abc1234: V-SCOPE <msg>')."""
        text = self.text() if not self.code.startswith('V-') else \
            (f'{self.where}: ' if self.where else '') + f'{self.code} {self.msg}'
        return ('ERROR: ' if self.severity == 'error' else 'warning: ') + text

    def as_dict(self):
        """The JSON form (README: output, the JSON envelope): the severity is the list the finding is in."""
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
    """Stops a command: main() prints 'plan.py: <msg>' (with plain: msg as it is) on stderr and exits with code
    (EXIT_USAGE, EXIT_REFUSED or EXIT_ENV)."""

    def __init__(self, code, msg, plain=False):
        super().__init__(msg)
        self.code, self.msg, self.plain = code, msg, plain


# ---------------------------------------------------------------- output: the JSON envelope and the order rule
#
# Results go to stdout, diagnostics to stderr. With --json a read command prints one JSON document whenever it exits
# 0 or 1: {"schema": "plan/1", "command", "ok", "errors", "warnings", "data"}, keys in that order, ok true exactly
# when the exit code is 0, findings as {"code", "where", "step", "msg"}. On exit 2, 3 or 4 stdout stays empty and
# stderr says why. The order rule: lists of steps keep plan order (the runs in order, each run's steps as listed) and a
# field's list keeps the field's order; every other collection is sorted in natural id order (T-9 before T-10). So
# identical input gives identical bytes, whatever the order of the files and of the entries in them.

JSON_SCHEMA = 'plan/1'
DIGITS = re.compile(r'([0-9]+)')


def natural_key(s):
    """The sort key of natural id order: digit runs compare as numbers (T-9 before T-10, steps/T-9.md:12 before
    steps/T-10.md:3); the text itself breaks ties."""
    s = str(s)
    return tuple(int(p) if i % 2 else p for i, p in enumerate(DIGITS.split(s))), s


def finding_key(f):
    return natural_key(f.where), f.code, natural_key(f.step), f.msg


def json_plain(v):
    """A value that is no table or list as JSON can hold it: dates and times in ISO form, nan and inf as text (json_dump
    takes tuples as lists and table keys as text)."""
    if isinstance(v, float) and not math.isfinite(v):
        return str(v)
    if isinstance(v, (datetime.date, datetime.time)):
        return v.isoformat()
    return v


JSON_VALUE = json.JSONEncoder(ensure_ascii=False, allow_nan=False).encode    # built once: json_dump calls it a lot
JSON_STR = json.encoder.encode_basestring          # what JSON_VALUE gives for a str (UTF-8 kept), without the call
NESTED = (dict, list, tuple)


def json_scalar(v):
    """A value that is no table or list as JSON text: exactly what JSON_VALUE(json_plain(v)) gives, the common types
    without its overhead."""
    t = type(v)
    if t is str:
        return JSON_STR(v)
    if v is None:
        return 'null'
    if t is bool:
        return 'true' if v else 'false'
    if t is int:
        return int.__repr__(v)
    if t is float and math.isfinite(v):
        return float.__repr__(v)
    return JSON_VALUE(json_plain(v))


def json_dump(v, depth=0):
    """v as JSON text (its values made jsonable on the way), indented by two spaces per level, with a list that holds
    no table or list on one line ("hours": [1.0, 2.0]); keys in their order; UTF-8 text as it is."""
    if isinstance(v, dict):
        if not v:
            return '{}'
        inner = '  ' * (depth + 1)
        return '{\n' + ',\n'.join(f'{inner}{JSON_STR(k if type(k) is str else str(k))}: ' +
                                  (json_dump(x, depth + 1) if isinstance(x, NESTED) else json_scalar(x))
                                  for k, x in v.items()) + '\n' + '  ' * depth + '}'
    if isinstance(v, (list, tuple)):
        if any(isinstance(x, NESTED) for x in v):
            inner = '  ' * (depth + 1)
            return '[\n' + ',\n'.join(inner + json_dump(x, depth + 1) for x in v) + '\n' + '  ' * depth + ']'
        return '[' + ', '.join(json_scalar(x) for x in v) + ']'
    return json_scalar(v)


def json_text(command, findings, data, code):
    """The JSON envelope of a command's result as text (findings: its errors and warnings, data: its result or None);
    ok is true exactly when code is 0."""
    doc = {'schema': JSON_SCHEMA, 'command': command, 'ok': code == EXIT_OK,
           'errors': [f.as_dict() for f in sorted((f for f in findings if f.severity == 'error'), key=finding_key)],
           'warnings': [f.as_dict() for f in sorted((f for f in findings if f.severity != 'error'),
                                                    key=finding_key)],
           'data': data}
    return json_dump(doc) + '\n'


def json_out(command, findings, data, code):
    """Print the JSON envelope (json_text) on stdout and return code."""
    sys.stdout.write(json_text(command, findings, data, code))
    return code


# ---------------------------------------------------------------- files: reading, malformed files, safe writes
#
# Every file the tool reads is decoded and parsed here. A file that is not valid UTF-8, TOML (a TOML file or a step's
# front matter) or JSON stops the command with one line per such file on stderr, '<file>:<line>:<col>: <message>',
# and exit 2 (Malformed). Every file the tool writes goes through write_text_atomic: a temporary file in the same
# folder, flushed and fsynced, then os.replace, so a reader, or a crash, sees the old file or the new one and never a
# part. There is no plan-wide lock: one writer at a time. Read commands write nothing.


class Malformed(Fatal):
    """A file that is not valid UTF-8, TOML or JSON: '<file>:<line>:<col>: <message>' (line and column from 1; the
    file plan-relative, or as the command line named it), exit 2."""

    def __init__(self, rel, line, col, msg):
        super().__init__(EXIT_USAGE, f'{rel}:{line}:{col}: {msg}', plain=True)


TOML_PLACE = re.compile(r'(.*) \(at (?:line (\d+), column (\d+)|end of document)\)', re.S)


def decode_text(data, rel):
    """The text of a file's bytes; Malformed at the first byte that is not UTF-8."""
    try:
        return data.decode('utf-8')
    except UnicodeDecodeError as e:
        start = data.rfind(b'\n', 0, e.start) + 1
        col = len(data[start:e.start].decode('utf-8')) + 1
        raise Malformed(rel, data.count(b'\n', 0, e.start) + 1, col,
                        f'not valid UTF-8 (byte 0x{data[e.start]:02x})') from None


def read_text(path, rel=None, raw=False):
    """A file's text: Malformed when it is not UTF-8, Fatal (exit 2) when it cannot be read; rel names it in messages
    (default: path). Line ends are read as Python's text files read them ('\\r\\n' and '\\r' become '\\n'), unless raw:
    then the text keeps every character, for an edit that writes the file back."""
    try:
        with open(path, 'rb') as f:
            data = f.read()
    except OSError as e:
        raise Fatal(EXIT_USAGE, f'{rel or path}: cannot read it ({e.strerror})') from None
    text = decode_text(data, rel or path)
    return text if raw or '\r' not in text else text.replace('\r\n', '\n').replace('\r', '\n')


def parse_toml(text, rel, first_line=1):
    """tomllib.loads(text), or Malformed with the line and column of the error. first_line: the file's line on which
    text starts (a step's front matter starts on line 2). A byte order mark at the start (U+FEFF, which some editors
    write) is no part of the text."""
    if text.startswith('\ufeff'):
        text = text[1:]
    try:
        return tomllib.loads(text)
    except tomllib.TOMLDecodeError as e:
        msg, line, col = getattr(e, 'msg', None), getattr(e, 'lineno', None), getattr(e, 'colno', None)   # 3.14+
        m = TOML_PLACE.fullmatch(str(e))
        if m and line is None:
            if m.group(2):
                line, col = int(m.group(2)), int(m.group(3))
            else:                      # at the end of the document
                src = text.replace('\r\n', '\n')
                line, col = src.count('\n') + 1, len(src) - src.rfind('\n')
        if not isinstance(msg, str):
            msg = m.group(1) if m else str(e)
        raise Malformed(rel, (line or 1) + first_line - 1, col or 1, f'not valid TOML: {msg}') from None


def parse_json(text, rel, lines=False):
    """json.loads(text); with lines, the values of a JSON Lines text (one per line; blank lines are skipped). Malformed
    with the line and column of the error."""
    if not lines:
        try:
            return json.loads(text)
        except json.JSONDecodeError as e:
            raise Malformed(rel, e.lineno, e.colno, f'not valid JSON: {e.msg}') from None
    out = []
    for n, line in enumerate(text.split('\n'), 1):
        if line.strip():
            try:
                out.append(json.loads(line))
            except json.JSONDecodeError as e:
                raise Malformed(rel, n, e.colno, f'not valid JSON: {e.msg}') from None
    return out


def write_text_atomic(path, text):
    """Write text (UTF-8) to path through a temporary file in the same folder ('.<name>.<random>.tmp', which no
    plan file pattern matches): written, flushed and fsynced, then os.replace over path, and the folder fsynced where
    the system allows it. A reader, or a crash, sees the old file or the new one, never a part. The new file keeps the
    old one's permissions (a new file gets the usual ones). On an error the temporary file goes and the old file
    stays."""
    data = text.encode('utf-8')
    folder, name = os.path.split(os.path.abspath(path))
    while True:
        tmp = os.path.join(folder, f'.{name}.{os.urandom(6).hex()}.tmp')
        try:
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o666)
            break
        except FileExistsError:
            continue
    try:
        with os.fdopen(fd, 'wb') as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        try:
            os.chmod(tmp, stat.S_IMODE(os.stat(path).st_mode))
        except FileNotFoundError:
            pass
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    try:
        dfd = os.open(folder, os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(dfd)
    except OSError:
        pass
    finally:
        os.close(dfd)


# ---------------------------------------------------------------- configuration: plan.toml

REQUIRED = None                    # a key without a default
RULES_FILE = 'rules.md'            # the plan's standing rules: init writes a stub, brief counts it (the one place
                                   # that names it)
STEP_STATUS = ('open', 'in_progress', 'waits', 'done', 'dropped')     # fixed
CLOSED = ('done', 'dropped')                                          # step statuses that need no more work
DONE_STATUS = ('done', 'in_progress', 'dropped')                      # entries of the done file
DECISION_MEANINGS = ('in_force', 'open', 'replaced', 'not_ours')      # what a decision status means to the tool
HISTORY_VCS = ('nested-git', 'none')      # PF3 picked nested-git; project-git is not built
TRAILER_KEY = re.compile(r'[A-Za-z0-9][A-Za-z0-9-]*')                  # [git] trailer: a git trailer key
RUN_COMMITS = ('branch', 'steps')  # [git] run_commits: the commits of a run (README; run_commits below)
CHOICE_KEYS = {'[git] run_commits'}  # Config._derive's one line names the allowed values for any other value, of any
                                     # type too (instead of _fill's "must be a string")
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
                                            'info': 'not_ours'}),
                  'deciders': ('list[str]', ['developer', 'orchestrator']), 'decided_by': ('table[str]', {})},
    'files': {'scan': ('list[str]', []), 'done': ('str', 'done.toml')},
    'git': {'trailer': ('str', 'Plan-Step'), 'companions': ('list[str]', []), 'protected': ('list[str]', []),
            'run_commits': ('str', 'branch')},
    'history': {'vcs': ('str', 'none'), 'track': ('list[str]', [])},
    'brief': {'preamble': ('str', ''), 'empty': ('table[str]', {}), 'also_read': ('list[str]', [RULES_FILE]),
              'max_tokens': ('int', 0)},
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
    if kind == 'list[str]':            # the most frequent question: a fast path
        return isinstance(v, list) and all(isinstance(x, str) for x in v)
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
        self.also_read_given = 'also_read' in self._table(data, 'brief')   # else the default, when the file exists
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
                if not is_type(kind, raw[k]) and f'{where} {k}' not in CHOICE_KEYS:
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
        if not all(d['separators']):
            self._fail('[decisions] separators must be non-empty strings')
        if d['sub_answers']:
            rx = compile_rx(d['sub_answers'], f'{self.name}: [decisions] sub_answers')
            if rx.match(''):
                self._fail('[decisions] sub_answers must not match an empty text')
        if not d['deciders'] or not all(d['deciders']):
            self._fail('[decisions] deciders must be non-empty strings, such as ["developer", "orchestrator"]')
        for st, who in d['decided_by'].items():
            if st not in d['status']:
                self._fail(f'[decisions] decided_by names the status {st!r}, which is not in [decisions] status')
            if who not in d['deciders']:
                self._fail(f'[decisions] decided_by {st} = {who!r}: not one of [decisions] deciders')
        try:
            self.grammar = Grammar(d)
        except re.error as e:
            self._fail(f'[decisions] gives no valid mention pattern ({e})')
        self.companions = []
        for t in self.git['companions']:
            m = re.fullmatch(r'([^{}]*)\{(path|dir)\}([^{}]*)', t)
            if not m or not (m.group(1) or m.group(3)) or any(c in m.group(1) + m.group(3) for c in '*?[\\'):
                self._fail(f'[git] companions: {t!r} must hold {{path}} or {{dir}} once, with plain text before or '
                           f'after it, such as "{{path}}.sidecar"')
            self.companions.append(Companion(t, m.group(2), m.group(1), m.group(3)))
        if self.history['vcs'] not in HISTORY_VCS:
            self._fail(f'[history] vcs must be one of {", ".join(HISTORY_VCS)} (the plan history as a git repository '
                       f'of its own in the plan folder, or folder copies in .history/; project-git is not built)')
        if not TRAILER_KEY.fullmatch(self.git['trailer']):
            self._fail(f'[git] trailer {self.git["trailer"]!r} must be a trailer key: letters, digits and -, such as '
                       f'"Plan-Step"')
        if self.git['run_commits'] not in RUN_COMMITS:
            self._fail(f'[git] run_commits = {self.git["run_commits"]!r} must be "branch" (a run\'s commits reach back '
                       f'to the run before it, the newest run\'s up to the branch\'s tip) or "steps" (from a run\'s '
                       f'first step commit to its last)')
        branch = self.project['branch']
        if branch and (branch.startswith('-') or re.search(r'[\s\x00-\x1f\x7f]', branch)):
            self._fail(f'[project] branch {branch!r} is no branch name (no spaces, no leading -)')
        for k in self.brief['empty']:
            if k not in BRIEF_EMPTY:
                self._unknown(f'[brief] empty {k}')
        self.brief_empty = dict(BRIEF_EMPTY, **{k: v for k, v in self.brief['empty'].items() if k in BRIEF_EMPTY})
        if not all(self.brief['also_read']):
            self._fail(f'[brief] also_read must name files relative to the plan folder, such as "{RULES_FILE}"')
        if self.brief['max_tokens'] < 0:
            self._fail('[brief] max_tokens must be 0 (no limit) or a number of tokens, such as 16000')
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
        return self.decisions['status'].get(status) if isinstance(status, str) else None


def find_plan_dir(flag):
    """--plan DIR, else $PLAN_DIR, else the nearest folder upwards from the working directory with a plan.toml, else
    ../plan next to plan.py when that holds one."""
    return locate_plan_dir(flag)[0]


def locate_plan_dir(flag):
    """(the plan folder, how it was found) by find_plan_dir's rules; Fatal (exit 2) when there is none."""
    for given, what in ((flag, '--plan'), (os.environ.get('PLAN_DIR'), 'PLAN_DIR')):
        if given:
            if not os.path.isdir(given):
                raise Fatal(EXIT_USAGE, f'{what} {given}: no such folder')
            return given, what
    found = lookup_plan_dir()
    if found:
        return found
    hint = f' (./{INIT_DIR} holds a plan.toml: pass --plan {INIT_DIR})' if os.path.isfile(
        os.path.join(INIT_DIR, 'plan.toml')) else f', or make a plan folder with init (python3 -I plan.py init)'
    raise Fatal(EXIT_USAGE, 'no plan folder found: pass --plan DIR, set PLAN_DIR, or work inside a folder that holds '
                            'a plan.toml' + hint)


def lookup_plan_dir():
    """(the plan folder, how it was found) without --plan and PLAN_DIR: the nearest folder upwards from the working
    directory with a plan.toml, else ../plan next to plan.py when that holds one; None when neither has one."""
    d = os.getcwd()
    while True:
        if os.path.isfile(os.path.join(d, 'plan.toml')):
            return d, 'the nearest folder upwards from the working folder that holds a plan.toml'
        parent = os.path.dirname(d)
        if parent == d:
            break
        d = parent
    if os.path.isfile(os.path.join(DEFAULT_PLAN, 'plan.toml')):
        return DEFAULT_PLAN, '../plan next to the folder that holds plan.py'
    return None


def config_path(flag, plan_dir):
    """(the configuration's path, its name in messages): --config FILE, else $PLAN_CONFIG (both named as given), else
    <plan folder>/plan.toml (named plan.toml)."""
    path = flag or os.environ.get('PLAN_CONFIG') or ''
    return (path, path) if path else (os.path.join(plan_dir, 'plan.toml'), 'plan.toml')


def load_config(flag, plan_dir):
    """--config FILE, else $PLAN_CONFIG, else <plan folder>/plan.toml."""
    path, name = config_path(flag, plan_dir)
    if not (flag or os.environ.get('PLAN_CONFIG')) and not os.path.isfile(path):
        raise Fatal(EXIT_USAGE, f'{plan_dir}: no plan.toml (the minimal one is two lines: [ids] and '
                                f"step = ['<id pattern>']; see README.md)")
    return Config(parse_toml(read_text(path, name), name), name)


# ---------------------------------------------------------------- decisions: values and the mention grammar

CLOSERS = {'(': ')', '[': ']', '„': '“', '“': '”', '‚': '‘', '«': '»', '»': '«', '"': '"', "'": "'"}


def alternation(words):
    """A regex alternation of literal words, the longest first (so that '->' is tried before '-')."""
    return '|'.join(re.escape(w) for w in sorted(set(words), key=lambda w: (-len(w), w)))


def word_trie(words):
    """A regex that matches what alternation(words) matches, the longest word first, written as a tree of the
    words' characters: at each place in a text it follows one path instead of trying every word, so thousands of
    decision names cost little more than a few."""
    root = {}
    for w in set(words):
        node = root
        for c in w:
            node = node.setdefault(c, {})
        node[''] = {}

    def build(node):
        alts = [re.escape(c) + build(child) for c, child in sorted(node.items()) if c]
        if not alts:
            return ''
        body = alts[0] if len(alts) == 1 else '(?:' + '|'.join(alts) + ')'
        return '(?:' + body + ')?' if '' in node else body    # a longer word first, then the word that ends here
    return build(root)


def and_list(items):
    items = list(items)
    return ', '.join(items[:-1]) + ' and ' + items[-1] if len(items) > 1 else ''.join(items)


class Mention(NamedTuple):
    """A decision named with an answer in a line of text.

    kind: 'choice' (the value is answer letters: compared), 'labels' (the value is labelled sub-answers such as
    "Q1 a, Q2 b": compared per label), 'text' (a text value: not compared), 'replaced' (the decision is superseded:
    an error) or 'unread' (a value-like token the grammar cannot read: problem says why). answer: the letters
    (a frozenset), or for 'labels' a tuple of (label, letters)."""
    col: int
    name: str
    did: str
    kind: str
    text: str
    answer: object
    problem: str


class Grammar:
    """How a text names a decision's answer ([decisions] in plan.toml). A known decision id or alias as a whole word,
    then a separator ('=', ':', '(', quotes, arrows: [decisions] separators) or a space, then the answer: answer
    letters joined by connectors for a choice value ("D2 b and c"), or labelled sub-answers for a value such as
    "Q1 a, Q2 b" ("L1 Q1 a"); then a boundary (no letter, digit, '_' or '-' follows). A letter followed by a word is
    still read as an answer ("D2 a short clip"): a true article needs an ignore directive."""

    def __init__(self, d):
        lc = '[' + ''.join(re.escape(c) for c in d['letters']) + ']'
        conn = alternation(d['connectors'])
        seps = alternation(d['separators'])
        glued = [x for x in d['separators'] if re.match(r'[\w-]', x)]     # such as '->': 'D2->b' names D2 too
        self.boundary = r'(?![\w-])' if not glued else r'(?:(?![\w-])|(?=' + alternation(glued) + r'))'
        letters = lc + r'(?:\s*(?:' + conn + r')\s*' + lc + r')*(?![\w-])'
        self.letters = re.compile(letters)
        self.single = re.compile(r'(?<![^\W\d_])' + lc + r'(?![^\W\d_])')   # not the letters inside "and"
        self.choice_value = re.compile(lc + r'(?:\+' + lc + r')*')          # a value, spaces removed: "b+c"
        self.explicit = re.compile(r'(?:\s*(?:' + seps + r'))+\s*') if seps else None
        self.space = re.compile(r'\s+')
        self.label = self.label_value = None
        if d['sub_answers']:
            self.label = re.compile(r'(?:' + d['sub_answers'] + r')(?![\w-])')
            self.label_value = re.compile(r'\s*(?P<label>(?:' + d['sub_answers'] + r'))\s*(?:[:=]\s*)?(?P<letters>' +
                                          lc + r'(?:\s*\+\s*' + lc + r')*)\s*')
        self.label_gap = re.compile(r'(?:\s*(?:' + seps + r'))*\s*' if seps else r'\s*')
        self.group_gap = re.compile(r'\s*(?:;|' + conn + r')\s*')
        letter_case = '[a-z]' if d['letters'].islower() else '[A-Z]' if d['letters'].isupper() else '[A-Za-z]'
        self.odd = re.compile(r'(?!' + lc + r')' + letter_case + r'(?![\w-])')    # a letter that is no answer
        self.letters_shown = d['letters']
        self.marker = d['ignore']
        self.ignore_ids = re.compile(r'\s+([^\s:,]+(?:\s*,\s*[^\s:,]+)*)\s*:')

    def names(self, names):
        """The regex that finds these ids and aliases as whole words (a separator that starts with a word sign or
        '-', such as '->', may follow without a space), or None."""
        if not names:
            return None
        return re.compile(r'(?<![\w/.-])(' + word_trie(names) + r')' + self.boundary)

    def read_value(self, value):
        """A decision value as the grammar reads it: ('choice', letters), ('labels', {label: letters}) or
        ('text', None)."""
        v = str(value).strip()
        if self.choice_value.fullmatch(v.replace(' ', '')):
            return 'choice', frozenset(v.replace(' ', '').split('+'))
        if self.label_value is not None:
            labels = {}
            for part in re.split(r'[,;]', v):
                m = self.label_value.fullmatch(part)
                if not m or m.group('label') in labels:
                    return 'text', None
                labels[m.group('label')] = frozenset(self.single.findall(m.group('letters')))
            return 'labels', labels
        return 'text', None

    def read_labels(self, line, pos):
        """Labelled sub-answers from pos ("Q1 a, Q2 b+c"): ([(label, letters), ...], end), or ([], pos)."""
        groups, end = [], pos
        while self.label is not None:
            lm = self.label.match(line, pos)
            if not lm:
                break
            am = self.letters.match(line, self.label_gap.match(line, lm.end()).end())
            if not am:
                break
            groups.append((lm.group(0), frozenset(self.single.findall(am.group(0)))))
            end = am.end()
            gap = self.group_gap.match(line, end)
            if not gap:
                break
            pos = gap.end()
        return groups, end

    def odd_letter(self, line, pos):
        """A single letter at pos that is no answer letter (after a separator: a value-like token), or None."""
        m = self.odd.match(line, pos)
        return m.group(0) if m else None

    def read(self, line, m, did, kind, replaced):
        """The Mention that starts with the id or alias match m in line, or None when no answer follows."""
        pos = m.end()
        sep = self.explicit.match(line, pos) if self.explicit else None
        explicit = sep is not None
        if sep is None:
            sep = self.space.match(line, pos)
            if sep is None:
                return None
        r = sep.end()
        closers = [CLOSERS[c] for c in sep.group(0) if c in CLOSERS]

        def mention(k, end, answer=None, problem=''):
            if closers and line.startswith(closers[-1], end):
                end += len(closers[-1])        # show "D2 (a)", not "D2 (a"
            return Mention(m.start(1), m.group(1), did, k, line[m.start(1):end].rstrip(), answer, problem)

        lm = self.letters.match(line, r)
        if replaced:
            groups, end = self.read_labels(line, r)
            if lm or groups:
                return mention('replaced', lm.end() if lm else end)
            return None
        if kind == 'choice':
            if lm:
                return mention('choice', lm.end(), frozenset(self.single.findall(lm.group(0))))
            groups, end = self.read_labels(line, r)
            if groups:
                return mention('unread', end, problem=f'{did} has no labelled sub-answers')
        elif kind == 'labels':
            groups, end = self.read_labels(line, r)
            if groups:
                return mention('labels', end, tuple(groups))
            if lm:
                return mention('unread', lm.end(), problem=f'{did} is answered per label: name the label, such as '
                                                           f'{did} <label> <letter>')
            label = self.label.match(line, r)
            if label:
                p = self.label_gap.match(line, label.end()).end()
                odd = self.odd_letter(line, p)
                if odd:
                    return mention('unread', p + 1, problem=f'{odd} is no answer letter ({self.letters_shown})')
        elif lm:
            return mention('text', lm.end())       # a text value: named, not compared
        if explicit and kind in ('choice', 'labels'):
            odd = self.odd_letter(line, r)
            if odd:
                return mention('unread', r + 1, problem=f'{odd} is no answer letter ({self.letters_shown})')
        return None

    def directive(self, line, known):
        """A line's ignore directive ([decisions] ignore, such as "plan-check: ignore"): (the text to check, the ids
        it names, whether the line holds one, the names in the id list that are not known). "<marker> <id>[, <id>...]:
        <reason>", where every id is known, skips only those ids' mentions and checks the text before the marker; any
        other form (v0's "<marker>" or "<marker>: <reason>") skips the whole line: the text to check is None. When the
        id list names something that is not known (a typo, a removed id), the whole line is skipped too, and the
        unknown names are returned so that check can warn (W-MENTION-IGNORE)."""
        i = line.find(self.marker) if self.marker else -1
        if i < 0:
            return line, frozenset(), False, ()
        m = self.ignore_ids.match(line, i + len(self.marker))
        if m:
            ids = [x.strip() for x in m.group(1).split(',')]
            unknown = tuple(x for x in ids if not known(x))
            if not unknown:
                return line[:i], frozenset(ids), True, ()
            return None, frozenset(), True, unknown
        return None, frozenset(), True, ()


# A decision reference, "{D2}" in a text: check validates it, brief shows the decision's value in its place. The
# braces hold one name without spaces, and it is a reference only when that name is a decision id or alias, or has
# the shape of the register's names (Plan.ref_shape: the same letters with other digits, such as D9 next to D2: an
# unknown decision). So "{path}", "{ a = 1 }" and JSON are no references. Neither are braces after "$" or "\" (a
# template literal such as "${D2}", and "\{D2}", the escape for a literal "{D2}") or doubled braces ("{{D2}}", as
# templates write them).
REF_RX = re.compile(r'(?<![$\\{])\{([^\s{}]+)\}(?!\})')


class Ref(NamedTuple):
    """A decision reference in a text: where it starts and ends (the braces included), the name between the braces,
    and the decision id it stands for (an alias leads to its decision; None for an ambiguous alias, bad_names, and for
    a name of the register's shape that names no decision)."""
    start: int
    end: int
    name: str
    did: object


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


def entry_text(e):
    """A TOML table as a message names it: its keys and values as TOML-like text (id = "two words", title = "x"), the
    first four keys, not Python's dict form."""
    if not isinstance(e, dict):
        return json.dumps(e, ensure_ascii=False, default=str)
    keys = [k for k in e if not str(k).startswith('_')]
    parts = [f'{k} = {json.dumps(e[k], ensure_ascii=False, default=str)}' for k in keys[:4]]
    return ', '.join(parts) + (', ...' if len(keys) > 4 else '') if parts else 'an empty table'


def decision_tag(x):
    """A decision's status and date as brief shows them, "binding, 2026-01-05"; the status alone when it has no date
    (check: missing date)."""
    date = x.get('date')
    return f'{x.get("status")}, {date}' if date not in (None, '') else f'{x.get("status")}'


def section_text(texts, n):
    """The text of number n of a numbered-sections file (texts: {number: text}), or None (also for a value that is
    no number or text)."""
    return texts.get(n) if isinstance(n, (int, str)) and not isinstance(n, bool) else None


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
                if x in plan.bad_names:
                    plan.err('E-DECISION-ALIAS', where, f'{f}: {x} is ambiguous ({plan.bad_names[x]})', sid)
                elif did not in plan.decisions:
                    plan.err('E-DECISION-UNKNOWN', where, f'decision {x} is not in decisions.toml', sid)
                elif plan.is_replaced(did):
                    plan.err('E-DECISION-REPLACED', where, f'uses superseded decision {x} '
                                                           f'(by {plan.replaced_by_text(did)})', sid)
        elif ref:
            sec, known = cfg.section(ref), plan.sections.get(ref)
            for x in values:
                if known and x not in known:
                    plan.err('E-FIELD-REF', where, f'{sec["name"]} {x} is not in {sec["file"]}', sid)
    kind, status = e.get('kind'), e.get('status')
    if status == 'done' and not e.get('commit'):
        plan.err('E-DONE-NO-COMMIT', where, 'done without a commit', sid)
    check_hours(plan, e.get('hours'), where, sid)
    if kind in cfg.steps['need_may_change'] and status == 'open' and not e.get('may_change'):
        plan.warn('W-SCOPE-MISSING', where, f'an open {kind} step without may_change', sid)


def check_hours(plan, h, where, sid, label=''):
    """E-HOURS for hours that are a list of numbers but not [low, high] with 0 <= low <= high and high > 0 (another
    type is E-FIELD-TYPE); label: the start of the message (a done-file entry's id)."""
    if not is_type('list[float]', h):
        return
    shown = f'{label}hours = [{", ".join(num(x) for x in h)}]'
    if len(h) != 2:
        plan.err('E-HOURS', where, f'{shown}: hours must be [low, high], two numbers', sid)
    elif h[0] > h[1]:
        plan.err('E-HOURS', where, f'{shown}: hours must be [low, high]; low is above high', sid)
    elif not (all(math.isfinite(x) for x in h) and h[0] >= 0 and h[1] > 0):
        plan.err('E-HOURS', where, f'{shown}: hours must be two finite numbers with 0 <= low <= high and high > 0 '
                                   f'(times and status take these as no estimate)', sid)


DONE_KEYS = ('id', 'title', 'stage', 'run', 'status', 'commit', 'summary', 'kind', 'hours')   # README: done.toml


def check_done_entry(plan, sid, e, where):
    """A done-file entry's keys (README: done.toml): kind (one of [steps] kinds) and hours ([low, high], as in a step
    file) count for times; commit is a string; any key that is neither one of DONE_KEYS nor a step field warns."""
    cfg = plan.cfg
    for k in e:
        if not k.startswith('_') and k not in DONE_KEYS and k not in CORE_FIELDS and k not in cfg.fields:
            plan.warn('W-FIELD-UNKNOWN', where, f'{sid}: unknown key {k}', sid)
    for k in ('kind', 'hours', 'commit'):
        if k in e and not is_type(CORE_FIELDS[k]['type'], e[k]):
            plan.err('E-FIELD-TYPE', where, f'{sid}: {k} = {json.dumps(e[k], default=str)} should be '
                                            f'{CORE_FIELDS[k]["type"]}', sid)
    kind = e.get('kind')
    if isinstance(kind, str) and cfg.steps['kinds'] and kind not in cfg.steps['kinds']:
        plan.err('E-KIND', where, f'{sid}: kind {kind!r} not in {cfg.steps["kinds"]}', sid)
    check_hours(plan, e.get('hours'), where, sid, f'{sid}: ')


def in_stages(e, stages):
    """True when a step's stage is one of stages (a set of stage ids)."""
    st = e.get('stage')
    return isinstance(st, str) and st in stages


def as_list(v):
    """A field's value as a list for display: a list as it is, nothing (None, '' or []) as [], anything else as
    [v]."""
    if isinstance(v, list):
        return v
    return [] if v is None or v == '' else [v]


def hours_pair(e):
    """A step's hours as (low, high) numbers, or None when the field is not two numbers (check: E-FIELD-TYPE or
    E-HOURS)."""
    h = e.get('hours')
    return (h[0], h[1]) if is_type('list[float]', h) and len(h) == 2 else None


def str_list(e, field):
    """e[field] when it is a list of strings, else [] (a wrong type is check's E-FIELD-TYPE)."""
    v = e.get(field)
    return v if is_type('list[str]', v) else []


# ---------------------------------------------------------------- file scope: may_change globs and companions
#
# A may_change entry is a git ":(glob)" pathspec, anchored at the repository root, and it matches what git matches
# (wildmatch with WM_PATHNAME, on the path's UTF-8 bytes): '*' and '?' never match '/', and '?' matches one byte; '**'
# as a whole path segment matches across folders ('**/x', 'a/**/x', 'a/**', '**'); an entry without a wildcard also
# covers everything below it (git reads it as a folder too). Like git, the matcher splits an entry at its first
# wildcard, compares the text before it as it stands, and lets a star run at the start of the rest begin a segment:
# so '**' glued to the name before it reads as '**' when it is the entry's first wildcard, and as '*' anywhere else.
# One deliberate difference: a trailing '/' means '/**' (for a wildcard entry that ends in '/', git matches nothing).
# '[', '\', a leading '/' or '!', and empty, '.' or '..' segments are not read as git reads them (E-GLOB-SYNTAX);
# an empty entry matches nothing.

GLOB_WILD = '*?'


class GlobRx(NamedTuple):
    """The compiled reading of a may_change entry (glob_rx). path.fullmatch(<path bytes>): the entry matches the
    path. folder.match(<folder bytes> + b'/'): the entry matches everything in the folder, sub-folders included."""
    path: object
    folder: object


class Companion(NamedTuple):
    """A [git] companions template: '{path}' and text around it (such as '{path}.sidecar': a file that goes with a
    file an entry matches), or '{dir}' and text around it (a file that goes with a folder an entry covers as a whole,
    such as the folder a for 'a/**')."""
    text: str
    kind: str                          # 'path' or 'dir'
    before: str
    after: str

    def base(self, path):
        """The file or folder that path goes with, or None when path does not fit the template."""
        if len(path) > len(self.before) + len(self.after) and path.startswith(self.before) \
                and path.endswith(self.after):
            return path[len(self.before):len(path) - len(self.after)]
        return None


_GLOB_RX = {}


def to_bytes(s):
    return s.encode('utf-8', 'surrogateescape')


def glob_normal(g):
    """A trailing '/' means '/**'."""
    return g + '**' if g.endswith('/') else g


def glob_tokens(rest):
    """The regex pieces (bytes) of an entry from its first wildcard on, read as git's wildmatch reads them."""
    out, i, n = [], 0, len(rest)
    while i < n:
        c = rest[i]
        if c == '*':
            j = i
            while j < n and rest[j] == '*':
                j += 1
            whole = j - i > 1 and (i == 0 or rest[i - 1] == '/')
            if whole and j == n:
                out.append(rb'.*')                 # 'a/**': everything below
            elif whole and rest[j] == '/':
                out.append(rb'(?:.*/)?')           # '**/x', 'a/**/x': no folder or any number of them
                j += 1
            else:
                out.append(rb'[^/]*')
            i = j
        elif c == '?':
            out.append(rb'[^/]')
            i += 1
        else:
            out.append(re.escape(to_bytes(c)))
            i += 1
    return out


def glob_rx(g):
    """The compiled reading of the may_change entry g (GlobRx; cached)."""
    rx = _GLOB_RX.get(g)
    if rx is None:
        n = glob_normal(g)
        text = re.escape(to_bytes(n))
        paths, folders = [text + rb'(?:/.*)?'], [text + rb'/']     # git compares the entry as text first
        k = next((i for i, c in enumerate(n) if c in GLOB_WILD), -1)
        if not n:
            paths = folders = [rb'(?!)']           # an empty entry matches nothing (E-GLOB-SYNTAX)
        elif k >= 0:
            head, tokens = re.escape(to_bytes(n[:k])), glob_tokens(n[k:])
            paths.append(head + b''.join(tokens))
            if tokens[-1] == rb'.*':
                folders.append(head + b''.join(tokens[:-1]))
        rx = _GLOB_RX[g] = GlobRx(*(re.compile(b'|'.join(b'(?:' + p + b')' for p in alts), re.S)
                                    for alts in (paths, folders)))
    return rx


def glob_match(g, path):
    """True when the may_change entry g matches the repository path."""
    return glob_rx(g).path.fullmatch(to_bytes(path)) is not None


def scope_glob(globs, path, companions=()):
    """The one matcher of may_change, for every command that asks which entries cover a path: the first entry of globs
    that matches path, as (entry, ''); else, with companions (Companion), the first entry that matches the file path
    goes with, or covers the folder it goes with as a whole, as (entry, the template); else None."""
    b = to_bytes(path)
    for g in globs:
        if glob_rx(g).path.fullmatch(b):
            return g, ''
    for c in companions:
        base = c.base(path)
        if base is None:
            continue
        b = to_bytes(base)
        for g in globs:
            rx = glob_rx(g)
            if rx.path.fullmatch(b) if c.kind == 'path' else rx.folder.match(b + b'/'):
                return g, c.text
    return None


def glob_problems(g):
    """What check reports about one may_change entry, as (code, message) pairs: E-GLOB-SYNTAX for a form git reads
    otherwise or refuses, E-GLOB-SEGMENT for a run of stars that is not a path segment ('Name**', '**Name', '***')."""
    out = []
    segments = (g[:-1] if g.endswith('/') else g).split('/')
    if not g:
        return [('E-GLOB-SYNTAX', 'is empty')]
    if '[' in g or '\\' in g:
        out.append(('E-GLOB-SYNTAX', 'holds „[“ or „\\“, which git reads as a character class or an escape: write „?“ '
                                     'for such a character'))
    elif g.startswith('/'):
        out.append(('E-GLOB-SYNTAX', 'starts with „/“: write the path relative to the repository root'))
    elif g.startswith('!'):
        out.append(('E-GLOB-SYNTAX', 'starts with „!“, which excludes nothing: may_change lists what a step may '
                                     'change'))
    elif any(s in ('', '.', '..') for s in segments):
        out.append(('E-GLOB-SYNTAX', 'has an empty, „.“ or „..“ path segment: write the path as git lists it'))
    n = glob_normal(g)
    first = next((i for i, c in enumerate(n) if c in GLOB_WILD), -1)
    for m in re.finditer(r'\*{2,}', n):
        start, end = m.span()
        before = start == 0 or n[start - 1] == '/'
        after = end == len(n) or n[end] == '/'
        if before and after and end - start == 2:
            continue
        head, tail = n[:start], n[end:]
        if before and after:
            msg = f'„{m.group()}“ is not a path segment (git reads it as „**“): write „**“'
        else:
            if after:
                fix = f'„{head}/**{tail}“ for the folder or „{head}*{tail}“ for the names that start with it'
            elif before:
                fix = f'„{head}**/{tail}“ for the name at any depth or „{head}*{tail}“'
            else:
                fix = f'„{head}*{tail}“'
            deep = after and start == first             # how git reads it: see glob_tokens
            msg = (f'„{m.group()}“ is glued to a name, not a whole path segment (git reads it here as '
                   f'„{"**" if deep else "*"}“, {"across folders" if deep else "within one name"}): write {fix}')
        out.append(('E-GLOB-SEGMENT', msg))
        break
    return out


def plan_folders(plan):
    """The folders the plan's own may_change entries show: each folder above an entry's first wildcard ('a/b/c.cs'
    and 'a/b/**' show a and a/b)."""
    out = set()
    for e in list(plan.steps.values()) + list(plan.done.values()):
        for g in str_list(e, 'may_change'):
            k = next((i for i, c in enumerate(g) if c in GLOB_WILD), len(g))
            parts = g[:k].split('/')[:-1]
            out.update('/'.join(parts[:i]) for i in range(1, len(parts) + 1))
    return out


# ---------------------------------------------------------------- externals and readiness

EXTERNALS_FILE = 'externals.toml'
EXTERNAL_KINDS = ('plan', 'approval', 'resource', 'other')
EXTERNAL_STATUS = ('open', 'met', 'dropped')                          # fixed
EXTERNAL_MODES = ('start', 'gate')                                    # fixed; start is the default
EXTERNAL_KEYS = ('id', 'title', 'kind', 'status', 'mode', 'since', 'met_on', 'note')


class Blocker(NamedTuple):
    """One entry of a step's readiness (Plan.readiness).

    kind: 'dep' (a dependency that is not done), 'decision' (a decision the step relies on is open, or a decision name
    it uses is ambiguous), 'external' (a start external that is not met, or a need without status: no external),
    'waits' (a dependency waits); the entries that never block use 'waits' (a note: the step's kind proceeds past
    waits) and 'gate' (a gate that is not met). id: the step, decision or external id, or the text of a need or gate
    without status. reason: the text the commands print."""
    kind: str
    id: str
    reason: str

    def as_dict(self):
        return {'kind': self.kind, 'id': self.id, 'reason': self.reason}


class Readiness(NamedTuple):
    """A step is READY when it has no blocker; notes and gates are listed and never block."""
    blockers: tuple
    notes: tuple
    gates: tuple


# ---------------------------------------------------------------- loading

# The types of the fields of [[stage]] and [[run]] tables that the tool reads (Plan._shaped); a stage's needs and gates
# are check_needs' (E-STAGE-FIELD).
STAGE_FIELDS = {'id': 'str', 'title': 'str'}
RUN_FIELDS = {'id': 'int', 'stage': 'str', 'title': 'str', 'steps': 'list[str]', 'review': 'list[str]', 'look': 'str'}
# A step file: '+++' lines around its TOML front matter, then the text. Any line end ('\n' or '\r\n'; the loaders read
# text with '\n' only, done keeps the file's own) and a byte order mark at the start (U+FEFF) are fine.
FM_RE = re.compile(r'\A\ufeff?\+\+\+[ \t]*\r?\n(.*?)\r?\n\+\+\+[ \t]*(?:\r?\n)?(.*)\Z', re.S)


class Plan:
    def __init__(self, root, cfg):
        self.root, self.cfg = root, cfg
        self.findings = []
        self.decisions, self.aliases = {}, {}
        self.bad_names = {}            # an alias that is also a decision id, or that two decisions claim -> message
        self.externals = {}            # externals.toml: id -> [[external]] entry
        self.steps, self.done = {}, {}
        self.stages, self.runs, self.order = {}, {}, []
        self.sections = {}             # [[sections]] id -> {number: text}
        self.mentions = []             # what check read: (where, Mention) of every decision mention it compared
        self.suppressions = 0          # ignore directives in the texts check read
        self._values, self._names_rx, self._ref_shape = {}, None, None
        self._ids, self._readiness, self._order, self._ranks = None, {}, None, None
        self._git = None               # the project repository (Plan.repo), opened on first use
        self._events = None            # events.jsonl (Plan.events), read on first use
        self._malformed = []           # the Malformed lines of the files that do not parse
        self._load()
        if self._malformed:
            raise Fatal(EXIT_USAGE, '\n'.join(self._malformed), plain=True)

    def err(self, code, where, msg, step=''):
        self.findings.append(error(code, where, msg, step))

    def warn(self, code, where, msg, step=''):
        self.findings.append(warning(code, where, msg, step))

    def path(self, *p):
        return os.path.join(self.root, *p)

    def _text(self, rel):
        """A plan file's text, or None when it is missing or malformed (not UTF-8: kept for the end of loading, which
        stops the command with one line per malformed file)."""
        p = self.path(rel)
        if not os.path.isfile(p):
            return None
        try:
            return read_text(p, rel)
        except Malformed as e:
            self._malformed.append(e.msg)
            return None

    def _toml(self, rel):
        """A plan file's TOML as a dict, or None when it is missing or malformed (see _text)."""
        text = self._text(rel)
        if text is None:
            return None
        try:
            return parse_toml(text, rel)
        except Malformed as e:
            self._malformed.append(e.msg)
            return None

    def _tables(self, data, key, rel, code):
        """data[key] when it is an array of tables ([[key]] entries), else [] and an error with code."""
        entries = data.get(key, [])
        if isinstance(entries, list) and all(isinstance(e, dict) for e in entries):
            return entries
        self.err(code, rel, f'{key} must be an array of tables: [[{key}]]')
        return []

    def _shaped(self, table, kind, fields, rel):
        """A [[stage]] or [[run]] table whose fields have their types (fields: {key: type}, the id first): a field of
        another type is an error (E-STAGE-FIELD) and is left out ('_bad' names it), and of a list of strings only
        the strings stay; None, after the error, for a table without such an id."""
        kind_id = fields['id']
        if not is_type(kind_id, table.get('id')) or table.get('id') == '':
            self.err('E-STAGE-FIELD', rel, f'a [[{kind}]] without an id ({TYPE_WORDS[kind_id]}): '
                                           f'{entry_text(table)}')
            return None
        out, bad = dict(table), []
        for key, kind_v in fields.items():
            if key not in table or is_type(kind_v, table[key]):
                continue
            self.err('E-STAGE-FIELD', rel, f'{kind} {table["id"]}: {key} must be {TYPE_WORDS[kind_v]}')
            bad.append(key)
            if kind_v == 'list[str]' and isinstance(table[key], list):
                out[key] = [x for x in table[key] if isinstance(x, str)]
            else:
                del out[key]
        if bad:
            out['_bad'] = tuple(bad)
        return out

    def _load_decisions(self):
        """decisions.toml. An alias that equals a decision id, or that two decisions claim, is an error here and
        resolves to nothing (bad_names): check reports it, and brief stops for a step that names it."""
        d = self._toml('decisions.toml') or {}
        owners = {}                    # alias -> the decisions that list it, in file order
        for e in self._tables(d, 'decision', 'decisions.toml', 'E-DECISION-FIELD'):
            i = e.get('id')
            if not isinstance(i, str) or not i:
                self.err('E-DECISION-ID', 'decisions.toml', f'an entry without id: {entry_text(e)}')
                continue
            if i in self.decisions:
                self.err('E-DECISION-DUP', 'decisions.toml', f'duplicate id {i}')
            self.decisions[i] = e
            aliases = e.get('aliases', [])
            if not is_type('list[str]', aliases):
                self.err('E-DECISION-FIELD', 'decisions.toml', f'{i}: aliases must be a list of strings')
                continue
            for a in aliases:
                if a != i and i not in owners.setdefault(a, []):
                    owners[a].append(i)
        for a, ids in owners.items():
            if a in self.decisions:
                self.bad_names[a] = f'alias {a} of {and_list(sorted(ids, key=natural_key))} is also a decision id'
            elif len(ids) > 1:
                self.bad_names[a] = f'alias {a} is used by {and_list(sorted(ids, key=natural_key))}'
            else:
                self.aliases[a] = ids[0]
        for msg in self.bad_names.values():
            self.err('E-DECISION-ALIAS', 'decisions.toml', msg)

    def _load_externals(self):
        """externals.toml (optional): [[external]] entries, each with an id of one word (no spaces). check_externals
        checks their other fields."""
        x = self._toml(EXTERNALS_FILE) or {}
        entries = x.get('external', [])
        if not isinstance(entries, list) or not all(isinstance(e, dict) for e in entries):
            self.err('E-EXTERNAL-FIELD', EXTERNALS_FILE, 'external must be an array of tables: [[external]]')
            return
        for k in x:
            if k != 'external':
                self.warn('W-EXTERNAL-KEY', EXTERNALS_FILE, f'unknown key {k}')
        for e in entries:
            i = e.get('id')
            if not isinstance(i, str) or not i or re.search(r'\s', i):
                self.err('E-EXTERNAL-ID', EXTERNALS_FILE, f'an entry without an id of one word (no spaces): '
                                                          f'{entry_text(e)}')
                continue
            if i in self.externals:
                self.err('E-EXTERNAL-DUP', EXTERNALS_FILE, f'duplicate id {i}')
            self.externals[i] = e

    def _load(self):
        self._load_decisions()
        self._load_externals()
        done_file = self.cfg.files['done']
        dn = self._toml(done_file) or {}
        for e in self._tables(dn, 'step', done_file, 'E-DONE-FIELD'):
            if isinstance(e.get('id'), str) and e['id']:
                if e['id'] in self.done:
                    self.err('E-DONE-DUP', done_file, f'duplicate id {e["id"]}', e['id'])
                self.done[e['id']] = e
            elif 'id' in e:
                self.err('E-DONE-FIELD', done_file, f'an entry whose id is no step id (a string): '
                                                    f'{entry_text(e)}')
        sd = self.path('stages')
        if os.path.isdir(sd):
            for fn in sorted(os.listdir(sd)):
                if not fn.endswith('.toml'):
                    continue
                rel = f'stages/{fn}'
                t = self._toml(rel) or {}
                if 'order' in t:
                    if is_type('list[str]', t['order']):
                        self.order = t['order']
                    else:
                        self.err('E-STAGE-FIELD', rel, 'order must be a list of stage ids')
                for s in self._tables(t, 'stage', rel, 'E-STAGE-FIELD'):
                    s = self._shaped(s, 'stage', STAGE_FIELDS, rel)
                    if s is None:
                        continue
                    if s['id'] in self.stages:
                        self.err('E-STAGE-DUP', rel, f'duplicate stage {s["id"]}')
                    self.stages[s['id']] = dict(s, _file=fn)
                for r in self._tables(t, 'run', rel, 'E-STAGE-FIELD'):
                    r = self._shaped(r, 'run', RUN_FIELDS, rel)
                    if r is None:
                        continue
                    if r['id'] in self.runs:
                        self.err('E-RUN-DUP', rel, f'duplicate run {r["id"]}')
                    self.runs[r['id']] = dict(r, _file=fn)
        st = self.path('steps')
        if os.path.isdir(st):
            for fn in sorted(os.listdir(st)):
                if not fn.endswith('.md'):
                    continue
                rel = f'steps/{fn}'
                text = self._text(rel)
                if text is None:
                    continue
                m = FM_RE.match(text)
                if not m:
                    self.err('E-FRONT-MATTER', rel, 'no +++ front matter at the top')
                    continue
                try:
                    fm = parse_toml(m.group(1), rel, 2)
                except Malformed as e:
                    self._malformed.append(e.msg)
                    continue
                fm['_file'] = fn
                fm['_body'] = m.group(2)
                sid = fm.get('id')
                if sid != fn[:-3]:
                    self.err('E-STEP-ID', rel, f'id {sid!r} does not match the file name')
                    if not isinstance(sid, str) or not sid:
                        sid = fn[:-3]          # no usable id: the step goes by its file name
                if sid in self.steps:
                    self.err('E-STEP-DUP', rel, f'duplicate id {sid}')
                self.steps[sid] = fm
        for sec in self.cfg.sections:
            texts = self.sections[sec['id']] = {}
            text = self._text(sec['file'])
            if text is None:
                continue
            heads = list(sec['heading_rx'].finditer(text))
            for i, h in enumerate(heads):
                end = heads[i + 1].start() if i + 1 < len(heads) else len(text)
                n = section_key(h.group(1))
                if n in texts:
                    self.err('E-SECTION-DUP', sec['file'], f'{sec["prefix"]}{n} twice')
                texts[n] = text[h.start():end].strip()

    # ------------------------------------------------------------ helpers

    def repo(self):
        """The project repository as a Git (open_repo), opened once per loaded plan."""
        if self._git is None:
            self._git = open_repo(self)
        return self._git

    def events(self):
        """The entries of events.jsonl (dicts; none when the file is missing), read once. A line that is not JSON
        stops the command (Malformed, exit 2)."""
        if self._events is None:
            text = self._text(EVENTS_FILE)
            if self._malformed:
                raise Fatal(EXIT_USAGE, '\n'.join(self._malformed), plain=True)
            self._events = [x for x in parse_json(text or '', EVENTS_FILE, lines=True) if isinstance(x, dict)]
        return self._events

    def all_ids(self):
        """Every step id: the step files and the done file's entries (the plan does not change once loaded)."""
        if self._ids is None:
            self._ids = frozenset(self.steps) | frozenset(self.done)
        return self._ids

    def entry(self, sid):
        """A step's front matter, else its done-file entry, else {} (also for an id that is no string)."""
        if not isinstance(sid, str):
            return {}
        return self.steps.get(sid) or self.done.get(sid) or {}

    def is_done(self, sid):
        return self.status(sid) == 'done'

    def status(self, sid):
        """A step's status as text: its front matter's (a value of another type as its text, which check reports),
        a done-file entry's (default done), or 'unknown'."""
        if not isinstance(sid, str):
            return 'unknown'
        if sid in self.steps:
            v = self.steps[sid].get('status', '?')
        elif sid in self.done:
            v = self.done[sid].get('status', 'done')
        else:
            return 'unknown'
        return v if isinstance(v, str) else str(v)

    def title(self, sid):
        return self.entry(sid).get('title', '')

    def stage_rank(self, stage):
        return self.order.index(stage) if stage in self.order else len(self.order)

    def runs_in_order(self):
        return sorted(self.runs.values(), key=lambda r: (self.stage_rank(r.get('stage')), r.get('id', 0)))

    def ordered_step_ids(self):
        """Plan order: the runs in order (runs_in_order), each run's steps as it lists them, then the steps in no run
        in natural id order. Kept: the plan does not change once loaded."""
        if self._order is None:
            out, seen = [], set()
            for r in self.runs_in_order():
                for s in r.get('steps', []):
                    if s not in seen:
                        out.append(s)
                        seen.add(s)
            out += sorted((s for s in self.all_ids() if s not in seen), key=natural_key)
            self._order = out
        return list(self._order)

    def plan_order(self, ids):
        """ids (step ids, without repeats) in plan order; ids that are no step come last, in natural id order."""
        rank = self._rank()
        return sorted(set(ids), key=lambda s: (rank.get(s, len(rank)), natural_key(s)))

    def _rank(self):
        if self._ranks is None:
            self._ranks = {s: i for i, s in enumerate(self.ordered_step_ids())}
        return self._ranks

    # ------------------------------------------------------------ decisions

    def value_of(self, did):
        """('choice', letters), ('labels', {label: letters}) or ('text', None): see Grammar.read_value."""
        if did not in self._values:
            self._values[did] = self.cfg.grammar.read_value(self.decisions[did].get('value', ''))
        return self._values[did]

    def is_replaced(self, did):
        return self.cfg.meaning(self.decisions[did].get('status')) == 'replaced'

    def decided_by(self, did):
        """Who decided: the decision's own decided_by, else the one its status names ([decisions] decided_by), else
        the first of [decisions] deciders (a value that is no string counts as none: check reports it)."""
        d, e = self.cfg.decisions, self.decisions[did]
        who, st = e.get('decided_by'), e.get('status')
        return (who if isinstance(who, str) else '') or (d['decided_by'].get(st) if isinstance(st, str) else '') or \
            d['deciders'][0]

    def chain(self, did):
        """The supersession chain from did: [did, its superseded_by, ...] until a decision that is not replaced, a
        missing id, or a repeat (a loop: the repeated id ends the list)."""
        out = [did]
        while self.is_replaced(out[-1]):
            nxt = self.decisions[out[-1]].get('superseded_by')
            if not isinstance(nxt, str) or nxt not in self.decisions:
                break
            out.append(nxt)
            if nxt in out[:-1]:
                break
        return out

    def replaced_by_text(self, did):
        """'D4' for a replaced decision, or 'D4, now D5' when its chain goes on to D5 in force; '?: superseded_by is
        missing' when it names none."""
        nxt = self.decisions[did].get('superseded_by')
        nxt = nxt if isinstance(nxt, str) and nxt else '?: superseded_by is missing'
        chain = self.chain(did)
        end = chain[-1]
        if len(chain) > 2 and end not in chain[:-1] and self.cfg.meaning(self.decisions[end].get('status')) == \
                'in_force':
            return f'{nxt}, now {end}'
        return nxt

    def decision_named(self, name):
        """(the decision id, its [[decision]] entry) that a name in a step's decisions stands for (an alias leads
        to its decision); the entry is None for a name that is no decision (also for a value that is no string)."""
        if not isinstance(name, str):
            return name, None
        did = self.aliases.get(name, name)
        return did, self.decisions.get(did)

    def known_name(self, x):
        """A decision id or alias, or a step id by the configured patterns: what an ignore directive may name."""
        return x in self.decisions or x in self.aliases or x in self.bad_names or bool(self.cfg.step_id_rx.fullmatch(x))

    def directive(self, line):
        """Grammar.directive with aliases resolved: (the text to check, or None for a line-wide ignore; the names and
        decision ids to skip; whether the line holds a directive; the unknown names its id list holds)."""
        body, skip, found, unknown = self.cfg.grammar.directive(line, self.known_name)
        return body, skip | {self.aliases.get(x, x) for x in skip}, found, unknown

    def mentions_in(self, line):
        """The decision mentions in a line (the part an ignore directive leaves to check), as Mention records."""
        if self._names_rx is None:
            self._names_rx = self.cfg.grammar.names(list(self.decisions) + list(self.aliases)) or False
        if not self._names_rx:
            return []
        g, out, covered = self.cfg.grammar, [], 0
        for m in self._names_rx.finditer(line):
            if m.start(1) < covered:
                continue               # inside the answer of the mention before ("L1 Q1 a" when Q1 is an id too)
            did = self.aliases.get(m.group(1), m.group(1))
            mn = g.read(line, m, did, self.value_of(did)[0], self.is_replaced(did))
            if mn is not None:
                out.append(mn)
                covered = mn.col + len(mn.text)
        return out

    def ref_shape(self):
        """The regex of the register's name shapes (REF_RX): each decision id and alias with its runs of digits read
        as any digits (D2 and LC1 give D\\d+ and LC\\d+), or None for an empty register."""
        if self._ref_shape is None:
            shapes = set()
            for name in list(self.decisions) + list(self.aliases) + list(self.bad_names):
                parts = re.split(r'(\d+)', name)
                shapes.add(''.join(r'\d+' if i % 2 else re.escape(p) for i, p in enumerate(parts)))
            self._ref_shape = re.compile('|'.join(sorted(shapes))) if shapes else False
        return self._ref_shape or None

    def references_in(self, text):
        """The decision references in a text ("{D2}": REF_RX) as Ref records, in text order: a decision id or alias,
        an ambiguous alias, or a name of the register's shape that names no decision. Other braces are left out."""
        if '{' not in text:
            return []
        out, shape = [], self.ref_shape()
        for m in REF_RX.finditer(text):
            name = m.group(1)
            if name in self.decisions or name in self.aliases:
                out.append(Ref(m.start(), m.end(), name, self.aliases.get(name, name)))
            elif name in self.bad_names or (shape is not None and shape.fullmatch(name)):
                out.append(Ref(m.start(), m.end(), name, None))
        return out

    def shown(self, text):
        """A text as brief shows it: each reference to a decision replaced by "D2 = b+c (binding, 2026-01-05)", the
        id, the value, the status and the date as decisions.toml holds them (whatever the status: check reports a
        replaced or open one); a reference to no decision stays as written."""
        out, at = [], 0
        for r in self.references_in(text):
            if r.did is not None:
                x = self.decisions[r.did]
                out += [text[at:r.start], f'{r.did} = {x.get("value")} ({decision_tag(x)})']
                at = r.end
        return ''.join(out) + text[at:] if out else text

    def agrees(self, mn):
        """True when a compared mention's answer fits the decision's value."""
        kind, value = self.value_of(mn.did)
        if mn.kind == 'choice':
            return mn.answer <= value
        return all(label in value and letters <= value[label] for label, letters in mn.answer)

    def step_texts(self, e):
        """(field, text) of every text of a step: its body (field ''), then each field the schema marks text = true
        (core and project fields, in schema order; a list gives one text per item)."""
        out = [('', e.get('_body', ''))]
        for f, spec in self.cfg.all_fields().items():
            if spec['text'] and f in e:
                for x in (e[f] if isinstance(e[f], list) else [e[f]]):
                    if isinstance(x, str):
                        out.append((f, x))
        return out

    def mentioned(self, e):
        """The decisions a step's texts mention or refer to ("{D2}"), ignore directives respected."""
        out = set()
        for _, text in self.step_texts(e):
            for line in text.splitlines():
                body, skip, _, _ = self.directive(line)
                if body is not None:
                    out.update(mn.did for mn in self.mentions_in(body) if mn.name not in skip and mn.did not in skip)
                    out.update(r.did for r in self.references_in(body)
                               if r.did is not None and r.name not in skip and r.did not in skip)
        return out

    def bad_names_in(self, sid):
        """The ambiguous decision names (bad_names) a step names in its front matter or its texts."""
        if not self.bad_names:
            return []
        e = self.steps[sid]
        named = [d for d in (e.get('decisions') if is_type('list[str]', e.get('decisions')) else [])
                 if d in self.bad_names]
        rx = self.cfg.grammar.names(self.bad_names)
        for _, text in self.step_texts(e):
            named += rx.findall(text)
        return [n for n in self.bad_names if n in named]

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
        out, todo = [], list(str_list(self.steps.get(sid) or {}, 'depends_on'))
        while todo:
            x = todo.pop()
            if x in out:
                continue
            out.append(x)
            todo.extend(str_list(self.steps.get(x) or {}, 'depends_on'))
        return out

    def downstream(self, sid):
        rev = {}
        for s, e in self.steps.items():
            for d in str_list(e, 'depends_on'):
                rev.setdefault(d, []).append(s)
        out, todo = [], list(rev.get(sid, []))
        while todo:
            x = todo.pop()
            if x in out:
                continue
            out.append(x)
            todo.extend(rev.get(x, []))
        return out

    # ------------------------------------------------------------ readiness

    def stage_of(self, sid):
        """The [[stage]] table of a step's stage, or {}."""
        st = self.entry(sid).get('stage')
        return self.stages.get(st, {}) if isinstance(st, str) else {}

    def resolve_dep(self, d):
        """Where a dependency leads: a dropped step stands for its replaced_by, that one for its own, and so on.
        Returns (the step reached, the ids passed on the way); the step is None when a dropped step names no
        replaced_by, or the chain loops or reaches an unknown id."""
        path = [d]
        while self.status(path[-1]) == 'dropped':
            nxt = self.entry(path[-1]).get('replaced_by')
            if not isinstance(nxt, str) or nxt in path or nxt not in self.all_ids():
                return None, path
            path.append(nxt)
        return path[-1], path

    def readiness(self, sid):
        """What stands between a step and its start, as Blocker entries in the order of the fields they come from:
        - depends_on: a dependency that is not done ('dep'; a dropped one stands for its replaced_by), or that waits
          ('waits'; a note instead when the step's kind is in [steps] proceed_past_waits);
        - decisions: a decision whose status means open, and an ambiguous decision name the step uses ('decision');
        - the needs of the step and of its stage, then their gates ('external'): an external in mode start that is
          not met, and a need that names no external (a prerequisite without status). An external in mode gate is
          listed among the gates until it is met or dropped, and so is a gate that names no external; gates never
          block. A name counts once, where it first blocks or is first listed.
        READY means no blocker. The plan does not change once loaded, so the answer is kept."""
        if sid in self._readiness:
            return self._readiness[sid]
        e = self.entry(sid)
        kind = e.get('kind')
        blockers, notes, gates = [], [], []
        for d in str_list(e, 'depends_on'):
            end, path = self.resolve_dep(d)
            if end is None:
                why = 'names no replaced_by' if len(path) == 1 else \
                    f'its replacements lead nowhere ({" → ".join(path)})'
                blockers.append(Blocker('dep', d, f'dependency {d} is dropped and {why}'))
                continue
            st = self.status(end)
            if st == 'done':
                continue
            dep = d if end == d else f'{d} is dropped; its replacement {end}'
            if st == 'waits':
                w = self.entry(end).get('wait')
                on = f' (on {w["on"]})' if isinstance(w, dict) and w.get('on') else ''
                if kind in self.cfg.steps['proceed_past_waits']:
                    notes.append(Blocker('waits', end, f'dependency {dep} waits{on}; {kind} steps proceed past waits'))
                else:
                    blockers.append(Blocker('waits', end, f'dependency {dep} waits{on}'))
                continue
            state = {'open': 'is open', 'in_progress': 'is in progress', 'unknown': 'is unknown'}.get(st, f'is {st}')
            blockers.append(Blocker('dep', end, f'dependency {dep} {state}'))
        named = set()
        for x in str_list(e, 'decisions'):
            did = self.aliases.get(x, x)
            d = self.decisions.get(did)
            if x in self.bad_names or d is None or did in named or self.cfg.meaning(d.get('status')) != 'open':
                continue
            named.add(did)
            since = f' (since {d["date"]})' if d.get('date') else ''
            blockers.append(Blocker('decision', did, f'decision {did} is open{since}'))
        if sid in self.steps:
            for name in self.bad_names_in(sid):
                blockers.append(Blocker('decision', name, f'decision name {name} is ambiguous '
                                                          f'({self.bad_names[name]})'))
        stage, blocking, listed = self.stage_of(sid), set(), set()
        for src, field in ((e, 'needs'), (stage, 'needs'), (e, 'gates'), (stage, 'gates')):
            of = '' if src is e else f' of stage {stage.get("id")}'
            for name in str_list(src, field):
                x = self.externals.get(name)
                if x is None:
                    blocks, text = field == 'needs', f'„{name}“{of} has no status'
                elif x.get('mode', 'start') == 'gate':
                    if x.get('status') in ('met', 'dropped'):
                        continue
                    blocks, text = False, f'{name}{of} is {x.get("status")}'
                elif x.get('status') == 'met':
                    continue
                else:                  # mode start (also a wrong mode: check reports it)
                    blocks, text = True, f'external {name}{of} is {x.get("status")}'
                if blocks and name not in blocking:
                    blocking.add(name)
                    blockers.append(Blocker('external', name, text if x is not None else 'prerequisite ' + text))
                elif not blocks and name not in blocking and name not in listed:
                    listed.add(name)
                    gates.append(Blocker('gate', name, text))
        r = self._readiness[sid] = Readiness(tuple(blockers), tuple(notes), tuple(gates))
        return r

    def blockers(self, sid):
        """The Blocker entries of a step: READY means none (see readiness)."""
        return self.readiness(sid).blockers

    def external_title(self, b):
        """': <title>' of the external a blocker or gate names, else ''."""
        x = self.externals.get(b.id) if b.kind in ('external', 'gate') else None
        title = x.get('title') if x else None
        return f': {title}' if isinstance(title, str) and title else ''


# ---------------------------------------------------------------- check

def scan_text(plan, where, text, used=None, step=''):
    """Forbidden lines, decision mentions against their binding values, decision references ("{D2}":
    check_reference), section numbers and step ids in a text.

    A line's ignore directive comes first (Grammar.directive): v0's form skips the line; "<marker> <id>: <reason>"
    skips that id's mentions and references and leaves the text before the marker to the other checks (forbidden
    lines see the whole line). Every directive counts in plan.suppressions; every compared mention goes to
    plan.mentions."""
    cfg = plan.cfg
    for ln, line in enumerate(text.splitlines(), 1):
        body, skip, directive, unknown = plan.directive(line)
        plan.suppressions += directive
        at = f'{where}:{ln}'
        if unknown:
            plan.warn('W-MENTION-IGNORE', at, f'the ignore directive names {and_list(unknown)}, which is no decision, '
                                              f'alias or step id, so it skips the whole line: fix the id, or write '
                                              f'„{cfg.grammar.marker}: <reason>“ to skip the line', step)
        if body is None:
            continue
        for rule in cfg.forbid:
            if rule['rx'].search(line):
                plan.err('E-FORBID', at, rule['message'], step)
        for mn in plan.mentions_in(body):
            if mn.name in skip or mn.did in skip:
                continue
            e = plan.decisions[mn.did]
            st = e.get('status')
            if mn.kind == 'replaced':
                plan.mentions.append((at, mn))
                plan.err('E-MENTION-REPLACED', at, f'mentions „{mn.text}“ but {mn.did} is {st}'
                                                   f' (by {plan.replaced_by_text(mn.did)})', step)
                continue
            if mn.kind == 'unread':
                plan.warn('W-MENTION-PARSE', at, f'mentions „{mn.text}“, which does not read as an answer: '
                                                 f'{mn.problem}', step)
            elif mn.kind in ('choice', 'labels'):
                plan.mentions.append((at, mn))
                if not plan.agrees(mn):
                    plan.err('E-MENTION-VALUE', at, f'mentions „{mn.text}“ but {mn.did} = {e.get("value")} ({st})',
                             step)
            if used is not None:
                used.add(mn.did)
        for ref in plan.references_in(body):
            if ref.name in skip or ref.did in skip:
                continue
            if check_reference(plan, at, ref, step) and used is not None:
                used.add(ref.did)
        for sec in cfg.sections:
            known = plan.sections.get(sec['id'])
            if sec['mention_rx'] is None or not known:
                continue
            for m in sec['mention_rx'].finditer(body):
                for g in m.groups():
                    if g and section_key(g) not in known:
                        plan.err('E-SECTION-MENTION', at, f'{sec["name"]} {g} does not exist in {sec["file"]}', step)
        if plan.steps or plan.done:
            for m in cfg.step_mention_rx.finditer(body):
                if m.group(1) not in plan.all_ids() and m.group(1) not in skip:
                    plan.warn('W-STEP-MENTION', at, f'mentions {m.group(1)}, which is neither a step file nor in '
                                                    f'{cfg.files["done"]}', step)


def check_reference(plan, at, ref, step=''):
    """A decision reference ("{D2}") in a text: a name that is no decision, or an ambiguous alias, is an error, and so
    is a replaced decision (naming the one in force); an open decision is a warning (brief shows the value it holds
    now); a decision in force, or one that is not ours to decide, is fine. True when the reference names a decision
    that the step's front matter should list (W-DECISION-UNNAMED): any but an unknown, ambiguous or replaced one."""
    shown = '{' + ref.name + '}'
    if ref.name in plan.bad_names:
        plan.err('E-DECISION-ALIAS', at, f'refers to {shown}, which is ambiguous ({plan.bad_names[ref.name]})', step)
        return False
    if ref.did is None:
        plan.err('E-REF-UNKNOWN', at, f'refers to {shown}, but {ref.name} is no decision id or alias in '
                                      f'decisions.toml (write \\{shown} for a literal {shown})', step)
        return False
    st = plan.decisions[ref.did].get('status')
    meaning = plan.cfg.meaning(st)
    if meaning == 'replaced':
        end = plan.chain(ref.did)[-1]
        now = f': refer to {{{end}}} instead' if plan.cfg.meaning(plan.decisions[end].get('status')) == 'in_force' \
            else ''
        plan.err('E-REF-REPLACED', at, f'refers to {shown} but {ref.did} is {st} (by '
                                       f'{plan.replaced_by_text(ref.did)}){now}', step)
        return False
    if meaning == 'open':
        plan.warn('W-REF-OPEN', at, f'refers to {shown} but {ref.did} is {st}, not decided yet: brief shows the value '
                                    f'it holds now ({plan.decisions[ref.did].get("value")})', step)
    return True


def check_decisions(plan):
    """decisions.toml: the fields, the status names ([decisions] status), who decided, and the supersession chains:
    each ends in a decision in force, without a loop."""
    cfg = plan.cfg
    deciders = cfg.decisions['deciders']
    loops = set()
    for did in sorted(plan.decisions, key=natural_key):     # natural order: a loop is named from its first id
        e = plan.decisions[did]
        for f in ('value', 'status', 'meaning', 'date'):
            if not str(e.get(f, '')).strip():
                plan.err('E-DECISION-FIELD', 'decisions.toml', f'{did}: missing {f}' + (
                    ': write the answer, or for an open decision (status "open") its options, such as "a, b or c"'
                    if f == 'value' else ''))
        st = e.get('status')
        meaning = cfg.meaning(st)
        if meaning is None:
            plan.err('E-DECISION-STATUS', 'decisions.toml',
                     f'{did}: status {st!r} not in {sorted(cfg.decisions["status"])}')
        who, implied = e.get('decided_by'), cfg.decisions['decided_by'].get(st) if isinstance(st, str) else None
        if who is not None and who not in deciders:
            plan.err('E-DECISION-FIELD', 'decisions.toml', f'{did}: decided_by {who!r} not in {deciders}')
        elif who is not None and implied and who != implied:
            plan.err('E-DECISION-FIELD', 'decisions.toml',
                     f'{did}: decided_by {who!r}, but the status {st!r} says {implied!r}')
        if meaning != 'replaced':
            continue
        nxt = e.get('superseded_by')
        if not isinstance(nxt, str) or nxt not in plan.decisions:
            plan.err('E-DECISION-SUPERSEDED-BY', 'decisions.toml', f'{did}: superseded_by is missing' if nxt is None
                     else f'{did}: superseded_by {nxt!r} is not a decision')
            continue
        chain = plan.chain(did)
        end = chain[-1]
        if end in chain[:-1]:
            loop = frozenset(chain[chain.index(end):])
            if loop not in loops:
                loops.add(loop)
                plan.err('E-DECISION-CHAIN', 'decisions.toml', f'{did}: the supersession chain loops: '
                                                               f'{" → ".join(chain)}')
        elif plan.is_replaced(end):
            continue                   # its own superseded_by is missing: reported for it
        elif cfg.meaning(plan.decisions[end].get('status')) not in ('in_force', None):
            plan.err('E-DECISION-CHAIN', 'decisions.toml', f'{did}: the supersession chain {" → ".join(chain)} ends '
                                                           f'in {end}, which is {plan.decisions[end].get("status")}, '
                                                           f'not in force')


def check_externals(plan):
    """externals.toml: every [[external]] has a title, a kind (plan, approval, resource, other), a status (open, met,
    dropped) and a mode (start, the default, or gate); since, met_on and note are optional; unknown keys warn."""
    for xid, x in plan.externals.items():
        for k in x:
            if k not in EXTERNAL_KEYS:
                plan.warn('W-EXTERNAL-KEY', EXTERNALS_FILE, f'{xid}: unknown key {k}')
        if not isinstance(x.get('title'), str) or not x['title'].strip():
            plan.err('E-EXTERNAL-FIELD', EXTERNALS_FILE, f'{xid}: missing title')
        if x.get('kind') not in EXTERNAL_KINDS:
            plan.err('E-EXTERNAL-FIELD', EXTERNALS_FILE, f'{xid}: kind {x.get("kind")!r} not in '
                                                         f'{list(EXTERNAL_KINDS)}')
        if x.get('status') not in EXTERNAL_STATUS:
            plan.err('E-EXTERNAL-STATUS', EXTERNALS_FILE, f'{xid}: status {x.get("status")!r} not in '
                                                          f'{list(EXTERNAL_STATUS)}')
        if x.get('mode', 'start') not in EXTERNAL_MODES:
            plan.err('E-EXTERNAL-FIELD', EXTERNALS_FILE, f'{xid}: mode {x.get("mode")!r} not in '
                                                         f'{list(EXTERNAL_MODES)}')
        for k in ('since', 'met_on', 'note'):
            if k in x and not isinstance(x[k], (str, datetime.date)):
                plan.err('E-EXTERNAL-FIELD', EXTERNALS_FILE, f'{xid}: {k} must be a string or a date')


def check_needs(plan, src, where, sid, active):
    """The needs and gates of a step or a stage must name externals: a need without status blocks (a warning says how
    to convert it), a gate without status is only listed; a gate external belongs in gates and a start external in
    needs. active (a step that is not closed, or a stage): a need on a dropped external is an error, because it
    blocks for good."""
    for field in ('needs', 'gates'):
        if field in src and not is_type('list[str]', src[field]):
            if not sid:                # a step's field types are the schema's (E-FIELD-TYPE)
                plan.err('E-STAGE-FIELD', where, f'stage {src.get("id")}: {field} must be a list of strings')
            continue
        for name in str_list(src, field):
            x = plan.externals.get(name)
            if x is None:
                if field == 'needs':
                    plan.warn('W-NEED-TEXT', where, f'needs „{name}“, a prerequisite without status (a blocker): '
                                                    f'add it to {EXTERNALS_FILE} as an [[external]] (id, title, kind, '
                                                    f'status, mode) and name its id here', sid)
                else:
                    plan.warn('W-GATE-TEXT', where, f'gates „{name}“, a gate without status: add it to '
                                                    f'{EXTERNALS_FILE} as an [[external]] with mode = "gate" and name '
                                                    f'its id here', sid)
                continue
            mode = x.get('mode', 'start')
            if field == 'needs' and mode == 'gate':
                plan.err('E-EXTERNAL-MODE', where, f'needs {name}, a gate (mode gate never blocks): list it in gates',
                         sid)
            elif field == 'gates' and mode == 'start':
                plan.err('E-EXTERNAL-MODE', where, f'gates {name}, a prerequisite (mode start blocks until met): '
                                                   f'list it in needs', sid)
            elif field == 'needs' and active and x.get('status') == 'dropped' and mode == 'start':
                plan.err('E-NEED-DROPPED', where, f'needs {name}, which is dropped and so blocks for good: remove '
                                                  f'the need, or drop the step', sid)


def check_globs(plan, sid, e, where, folders, tree):
    """may_change: each entry's form (glob_problems), and an entry without a wildcard that names a folder
    (E-GLOB-BAREDIR), because another entry shows a path below it (folders: plan_folders) or the repository's work
    tree holds that folder (tree: work_tree, '' when there is none)."""
    for g in str_list(e, 'may_change'):
        problems = glob_problems(g)
        for code, msg in problems:
            plan.err(code, where, f'may_change „{g}“ {msg}' if code == 'E-GLOB-SYNTAX' else
                     f'may_change „{g}“: {msg}', sid)
        if problems or g.endswith('/') or any(c in g for c in GLOB_WILD):
            continue
        p = os.path.join(tree, g) if tree else ''
        if g in folders or (p and os.path.isdir(p) and not os.path.islink(p)):
            plan.err('E-GLOB-BAREDIR', where, f'may_change „{g}“ names a folder, which git reads as the folder and '
                                              f'everything in it: write „{g}/**“', sid)


def dependency_cycles(plan):
    """The cycles of depends_on: one per group of steps that depend on each other in a circle (a strongly connected
    group, found in one pass, Tarjan's algorithm), as a closed path that reads 'depends on' (T-1 → T-2 → T-1), starts
    at the group's step that comes first in the plan and passes every step of the group (two cycles that share a
    step are one group, T-1 → T-2 → T-3 → T-2 → T-1); a step that depends on itself is a group of one. In plan
    order."""
    order = plan.ordered_step_ids()
    pos = {s: i for i, s in enumerate(order)}
    graph = {s: [d for d in str_list(plan.entry(s), 'depends_on') if d in pos] for s in order}
    index, low, on, stack, work, groups = {}, {}, set(), [], [], []

    def visit(v):
        index[v] = low[v] = len(index)
        stack.append(v)
        on.add(v)
        work.append([v, 0])

    for root in order:
        if root in index:
            continue
        visit(root)
        while work:
            item = work[-1]
            v, deps = item[0], graph[item[0]]
            if item[1] < len(deps):
                w = deps[item[1]]
                item[1] += 1
                if w not in index:
                    visit(w)
                elif w in on:
                    low[v] = min(low[v], index[w])
                continue
            work.pop()
            if work:
                low[work[-1][0]] = min(low[work[-1][0]], low[v])
            if low[v] == index[v]:
                group = []
                while not group or group[-1] != v:
                    group.append(stack.pop())
                    on.discard(group[-1])
                if len(group) > 1 or v in graph[v]:
                    groups.append(set(group))

    def shortest(src, group, target):
        """The shortest path src → ... → a step of group for which target(step) holds (at least one step on)."""
        came, todo = {}, [src]
        for x in todo:
            for d in graph[x]:
                if d in group and d not in came:
                    came[d] = x
                    if target(d):
                        path = [d]
                        while path[-1] != src or len(path) == 1:
                            path.append(came[path[-1]])
                        return path[::-1]
                    todo.append(d)
        raise AssertionError('a strongly connected group without a path')       # never: the group is connected

    cycles = []
    for group in sorted(groups, key=lambda g: min(pos[s] for s in g)):
        first = min(group, key=pos.get)
        path, seen = [first], {first}
        while len(seen) < len(group):
            step = shortest(path[-1], group, lambda d: d not in seen)
            path += step[1:]
            seen.update(step)
        path += shortest(path[-1], group, lambda d: d == first)[1:]
        cycles.append(path)
    return cycles


def check_schedule(plan, only, run_of):
    """Dependencies, needs and gates (the readiness rules). For a step that is not closed (done or dropped): a
    dependency on a dropped step that names no replaced_by is an error, and so is a dependency that is not done and
    comes later in the plan (a later run, or later in the same run; a dropped dependency counts by its replacement).
    The needs and gates of every step and stage (check_needs); the cycles of depends_on."""
    pos = {}                           # step -> (its run's place in the plan, its place in the run)
    for i, r in enumerate(plan.runs_in_order()):
        for j, s in enumerate(r.get('steps', [])):
            if isinstance(s, str):
                pos.setdefault(s, (i, j))
    for sid, e in plan.steps.items():
        if only and not in_stages(e, only):
            continue
        where = f'steps/{e["_file"]}'
        active = e.get('status') not in CLOSED
        check_needs(plan, e, where, sid, active)
        if not active:
            continue
        for d in str_list(e, 'depends_on'):
            end, path = plan.resolve_dep(d)
            if end is None:
                why = 'names no replaced_by' if len(path) == 1 else \
                    f'whose replacements lead nowhere ({" → ".join(path)})'
                plan.err('E-DEP-DROPPED', where, f'depends on {d}, which is dropped and {why}', sid)
            elif not plan.is_done(end) and sid in pos and end in pos and pos[end] > pos[sid]:
                dep = d if end == d else f'{d} (dropped; its replacement {end})'
                if pos[end][0] == pos[sid][0]:
                    plan.err('E-DEP-ORDER', where, f'depends on {dep}, which comes later in run {run_of.get(end)}',
                             sid)
                else:
                    plan.err('E-DEP-ORDER', where, f'depends on {dep}, which comes later: run {run_of.get(end)}, '
                                                   f'after this step\'s run {run_of.get(sid)}', sid)
    for st in plan.stages.values():
        if not only or st.get('id') in only:
            check_needs(plan, st, f'stages/{st["_file"]}', '', True)
    for path in dependency_cycles(plan):
        steps = [s for s in path[:-1] if s in plan.steps]
        if steps and (not only or any(in_stages(plan.steps[s], only) for s in steps)):
            plan.err('E-DEP-CYCLE', f'steps/{plan.steps[steps[0]]["_file"]}', f'depends on itself through a cycle: '
                                                                              f'{" → ".join(path)}', steps[0])


def cmd_check(plan, args):
    cfg = plan.cfg
    done_file = cfg.files['done']
    check_decisions(plan)
    check_externals(plan)
    # the done file
    for sid, e in plan.done.items():
        if e.get('status', 'done') not in DONE_STATUS:
            plan.err('E-DONE-STATUS', done_file, f'{sid}: status {e.get("status")!r} not in {list(DONE_STATUS)}', sid)
        if sid in plan.steps:
            plan.err('E-DONE-TWICE', done_file, f'{sid}: both in {done_file} and steps/', sid)
        if not cfg.step_id_rx.fullmatch(str(sid)):
            plan.err('E-STEP-ID-PATTERN', done_file, f'{sid}: the id matches no [ids] step pattern', sid)
        check_done_entry(plan, sid, e, done_file)
    # stages and runs
    if not plan.order:
        plan.warn('W-ORDER-MISSING', 'stages/order.toml', 'no order = [...] list: list the stage ids in their '
                                                          'order')
    run_of = {}
    for r in plan.runs_in_order():     # plan order, whatever the order of the [[run]] tables
        rid, where = r.get('id'), f'stages/{r["_file"]}'
        if r.get('stage') not in plan.stages and 'stage' not in r.get('_bad', ()):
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
    known = set(plan.stages) | {e.get('stage') for e in plan.steps.values() if isinstance(e.get('stage'), str)}
    unknown = sorted(only - known, key=natural_key)
    if unknown:
        raise Fatal(EXIT_USAGE, f'check --stage {" ".join(unknown)}: no such stage (the stages: '
                                f'{", ".join(sorted(known, key=natural_key)) or "none"})')
    folders, tree = plan_folders(plan), work_tree(plan)
    for sid, e in plan.steps.items():
        if only and not in_stages(e, only):
            continue
        where = f'steps/{e["_file"]}'
        if not cfg.step_id_rx.fullmatch(str(sid)):
            plan.err('E-STEP-ID-PATTERN', where, f'the id {sid!r} matches no [ids] step pattern', sid)
        check_step_fields(plan, sid, e, where)
        check_globs(plan, sid, e, where, folders, tree)
        if run_of.get(sid) != e.get('run'):
            n = e.get('run')
            own = plan.runs.get(n) if is_type('int', n) else None
            plan.err('E-RUN-MISMATCH', where, f'run = {n} but the stages list it in run {run_of[sid]}' if sid in run_of
                     else f'run = {n} but run {n} does not list it: add "{sid}" to its steps in stages/{own["_file"]}'
                     if own else f'run = {n} but the stages have no run {n}, and no run lists it', sid)
        r = plan.runs.get(e.get('run')) if is_type('int', e.get('run')) else None
        if r and r.get('stage') != e.get('stage'):
            plan.err('E-STAGE-MISMATCH', where, f'stage {e.get("stage")} but run {e.get("run")} belongs to '
                                                f'{r.get("stage")}', sid)
        used = set()
        for field, text in plan.step_texts(e):
            scan_text(plan, f'{where} ({field})' if field else where, text, used, sid)
        named = e.get('decisions') if is_type('list[str]', e.get('decisions')) else []
        missing = sorted(used - {plan.aliases.get(d, d) for d in named}, key=natural_key)
        if missing:
            plan.warn('W-DECISION-UNNAMED', where, f'the text names {", ".join(missing)}; add to front matter '
                                                   f'decisions', sid)
    # dependencies, needs and gates: the readiness rules
    check_schedule(plan, only, run_of)
    # the scanned files ([files] scan) and the section files
    reported = set()
    for pat in cfg.files['scan']:
        if any(c in pat for c in '*?['):
            for rel in sorted(glob.glob(pat, root_dir=plan.root)):
                if os.path.isfile(plan.path(rel)):
                    scan_text(plan, rel, read_text(plan.path(rel), rel))
        elif os.path.isfile(plan.path(pat)):
            scan_text(plan, pat, read_text(plan.path(pat), pat))
        elif not only:
            plan.warn('W-FILE-MISSING', pat, 'missing (named in [files] scan)')
            reported.add(pat)
    for sec in cfg.sections:
        if not only and sec['file'] not in reported and not os.path.isfile(plan.path(sec['file'])):
            plan.warn('W-FILE-MISSING', sec['file'], f'missing (named in [[sections]] {sec["id"]})')
            reported.add(sec['file'])
    for f in args.scan or []:
        scan_text(plan, f, read_text(f))
    if args.git:
        check_git(plan, only)
    findings = cfg.findings + plan.findings
    code = exit_code(findings, args.strict)
    if args.json:
        return json_out('check', findings, {
            'counts': {'step_files': len(plan.steps), 'done_entries': len(plan.done),
                       'decisions': len(plan.decisions), 'externals': len(plan.externals), 'runs': len(plan.runs),
                       'sections': {s['id']: len(plan.sections[s['id']]) for s in cfg.sections}},
            'mentions': len(plan.mentions), 'suppressions': plan.suppressions}, code)
    warnings = [f for f in findings if f.severity == 'warning']
    errors = [f for f in findings if f.severity == 'error']
    for f in warnings + errors:
        print(f.line())
    counts = [f'{len(plan.steps)} step files', f'{len(plan.done)} done entries', f'{len(plan.decisions)} decisions',
              f'{len(plan.runs)} runs'] + [f'{len(plan.sections[s["id"]])} {s["name"]}s' for s in cfg.sections]
    if not args.quiet:
        print(f'{", ".join(counts)}; {len(errors)} errors, {len(warnings)} warnings; '
              f'{len(plan.mentions)} mentions checked, {plan.suppressions} suppressions')
    return code


# ---------------------------------------------------------------- git: the project repository, read only
#
# Git.run is the only place that runs git. It calls the git that PATH finds (none: exit 4) with an argument list,
# never a shell, in an environment without the variables that would send git to another repository (GIT_REDIRECTS)
# and with GIT_OPTIONAL_LOCKS=0 (plus --no-optional-locks), so that no call rewrites the project's index (a plain
# `git status` refreshes it), GIT_TERMINAL_PROMPT=0 and GIT_NO_LAZY_FETCH=1 (a partial clone never fetches a missing
# object: no network); no call runs the repository's fsmonitor (-c core.fsmonitor=false); paths come raw (-c
# core.quotepath=false, and -z where git prints paths), dates as strict ISO 8601 (%aI, %cI). A call that runs longer
# than GIT_TIMEOUT seconds, or that fails, stops the command with one line and exit 4. Calls are batched: one `log`
# for all commits of a range with their trailers, one `diff-tree --stdin` for the changes of many commits, one
# `cat-file --batch-check` for many revisions. The tool never writes into a project repository; only the plan's own
# history repository (nested-git) gets commits. A path from git goes into a message as path_text shows it (C-quoted when
# it holds a control character or bytes that are not UTF-8), so every message stays on one line.

GIT_TIMEOUT = 30.0                 # seconds for one git call
GIT_REDIRECTS = ('GIT_DIR', 'GIT_WORK_TREE', 'GIT_INDEX_FILE', 'GIT_OBJECT_DIRECTORY',
                 'GIT_ALTERNATE_OBJECT_DIRECTORIES', 'GIT_COMMON_DIR', 'GIT_NAMESPACE')
SHA_FULL = re.compile(r'[0-9a-f]{40}(?:[0-9a-f]{24})?')
DIFF_STATUS = re.compile(r'[A-Z][0-9]*')
COMBINED_STATUS = re.compile(r'[A-Z]{2,}')        # diff-tree --cc: one letter per parent of a merge
REVISION = re.compile(r'[^\s\x00-\x1f\x7f-][^\s\x00-\x1f\x7f]*')       # a revision as a command line may name it
PATH_QUOTE = re.compile('[\x00-\x1f\x7f-\x9f"\\\\\u2028\u2029\ud800-\udfff]')
PATH_ESCAPES = {'\a': '\\a', '\b': '\\b', '\t': '\\t', '\n': '\\n', '\v': '\\v', '\f': '\\f', '\r': '\\r',
                '"': '\\"', '\\': '\\\\'}


def path_text(p):
    """A path from git as a message shows it: as it is, or, when it holds a control character, a quote, a backslash,
    a line separator or bytes that are not UTF-8 (surrogateescape), in double quotes with C escapes as git quotes it
    ("docs/a\\nb.md", "x\\377.md"), so a path is one token on one line in text, the change log and JSON."""
    if not PATH_QUOTE.search(p):
        return p
    out = []
    for ch in p:
        if ch in PATH_ESCAPES:
            out.append(PATH_ESCAPES[ch])
        elif '\udc80' <= ch <= '\udcff':                   # a byte that is not UTF-8
            out.append(f'\\{ord(ch) - 0xdc00:03o}')
        elif '\ud800' <= ch <= '\udfff' or PATH_QUOTE.fullmatch(ch):
            out.append(''.join(f'\\{b:03o}' for b in ch.encode('utf-8', 'surrogatepass')))
        else:
            out.append(ch)
    return '"' + ''.join(out) + '"'


class Commit(NamedTuple):
    """A commit as Git.log reads it: full sha, parents (full shas), author and committer dates (strict ISO 8601),
    subject, and the step ids its trailers name ([git] trailer; in their order, each once)."""
    sha: str
    parents: tuple
    author_date: str
    commit_date: str
    subject: str
    trailers: tuple


class Change(NamedTuple):
    """A changed path of a commit (git diff-tree --name-status): kind A, M, D, R, C, T, U or X (the score of a rename
    or copy left out), the path (the new one of a rename), old (a rename's or copy's source, else ''). Paths are
    decoded from UTF-8 with surrogateescape, so the bytes git printed are kept."""
    kind: str
    path: str
    old: str


def git_text(b):
    return b.decode('utf-8', 'replace')


class Git:
    """One project repository (top: its work tree's top folder), and the git that runs on it. environ: the
    environment to start from (default os.environ); GIT_REDIRECTS are left out of it, GIT_OPTIONAL_LOCKS=0,
    GIT_TERMINAL_PROMPT=0, GIT_NO_REPLACE_OBJECTS=1 (the history as committed, without `git replace`) and
    GIT_NO_LAZY_FETCH=1 (a partial clone does not fetch what it lacks: the call fails instead) added. git_dir: the
    repository's git folder when open_repo found it (for HEAD's file), else None."""

    def __init__(self, top, trailer='Plan-Step', environ=None):
        self.exe = shutil.which('git', path=(os.environ if environ is None else environ).get('PATH'))
        if not self.exe:
            raise Fatal(EXIT_ENV, 'git not found on PATH (the git link needs git 2.22 or newer)')
        self.top, self.trailer, self.git_dir = top, trailer, None
        self.env = {k: v for k, v in (os.environ if environ is None else environ).items() if k not in GIT_REDIRECTS}
        self.env.update(GIT_OPTIONAL_LOCKS='0', GIT_TERMINAL_PROMPT='0', GIT_NO_REPLACE_OBJECTS='1',
                        GIT_NO_LAZY_FETCH='1')
        self.ambiguous = set()         # abbreviations resolve() found to start more than one commit
        self.leftover_problem = ''     # why the last leftovers() could not tell (git status failed)
        self.plan_rel = None           # the plan folder relative to top, when it lies inside the work tree (open_repo)

    def is_plan_path(self, p):
        """True when the repository path p is the plan folder (a gitlink) or lies inside it, when the plan folder lies
        inside this work tree below its top (plan_rel): the plan's own files, never the product's (README: the plan
        folder in the project repository)."""
        r = self.plan_rel
        return bool(r) and (p == r or p.startswith(r + '/'))

    def plan_only(self, changes):
        """True when a commit changes something and every path it changes (Change records, both sides of a rename)
        lies inside the plan folder (is_plan_path)."""
        return bool(self.plan_rel) and bool(changes) and all(
            self.is_plan_path(p) for ch in changes for p in (ch.path, ch.old) if p)

    def run(self, args, stdin=None, cwd=None, ok=(0,), env=None):
        """git <args> in cwd (default: top) as a CompletedProcess with bytes (env: more variables for this call).
        Fatal (exit 4, one line) when git cannot start, runs longer than GIT_TIMEOUT seconds, or exits with a code
        not in ok."""
        where, name = cwd or self.top, next((a for a in args if not a.startswith('-') and '=' not in a), '')
        try:
            p = subprocess.run([self.exe, '--no-optional-locks', '-c', 'core.quotepath=false', '-c',
                                'core.fsmonitor=false', *args],
                               input=b'' if stdin is None else stdin, cwd=where,
                               env=dict(self.env, **env) if env else self.env, capture_output=True,
                               timeout=GIT_TIMEOUT)
        except subprocess.TimeoutExpired:
            raise Fatal(EXIT_ENV, f'git {name} took longer than {GIT_TIMEOUT:g} s in {where}; stopped') from None
        except OSError as e:
            raise Fatal(EXIT_ENV, f'git {name} cannot run in {where} ({e.strerror})') from None
        if p.returncode not in ok:
            msg = ' '.join(git_text(p.stderr).split()) or f'exit code {p.returncode}'
            raise Fatal(EXIT_ENV, f'git {name} failed in {where}: {msg}')
        return p

    def resolve(self, revs):
        """{rev: the full sha of the commit it names, or None} for each revision (a sha, an abbreviation, a branch,
        HEAD~2, ...), in one `git cat-file --batch-check` (the revisions go in on stdin, never as arguments). An
        abbreviation that names none is asked once more, plainly: one that starts more than one commit goes into
        ambiguous (a call only when one fails)."""
        out = dict.fromkeys(revs)
        asked = [r for r in out if isinstance(r, str) and REVISION.fullmatch(r)]
        if asked:
            text = git_text(self.run(['cat-file', '--batch-check'],
                                     ''.join(f'{r}^{{commit}}\n' for r in asked).encode('utf-8')).stdout)
            for r, line in zip(asked, text.split('\n')):
                parts = line.split()
                if len(parts) == 3 and parts[1] == 'commit' and SHA_FULL.fullmatch(parts[0]):
                    out[r] = parts[0]
        short = [r for r in asked if out[r] is None and SHA_ARG.fullmatch(r) and not SHA_FULL.fullmatch(r)]
        if short:
            text = git_text(self.run(['cat-file', '--batch-check'], ''.join(f'{r}\n' for r in short).encode()).stdout)
            self.ambiguous.update(r for r, line in zip(short, text.split('\n')) if line == f'{r} ambiguous')
        return out

    def no_commit(self, rev):
        """Why a revision names no commit, for a message: it is an ambiguous abbreviation, or it names none."""
        if rev in self.ambiguous:
            return f'is ambiguous in {self.top}: it starts more than one commit (give more of its digits)'
        return f'names no commit in {self.top}'

    def head_ref(self):
        """What HEAD's file in the git folder holds: ('ref', 'refs/heads/main') for a branch (also one without a
        commit yet), ('sha', <sha>) for a detached HEAD, or None when it cannot be read (no git_dir; a ref format
        that keeps HEAD elsewhere reads as a branch)."""
        try:
            with open(os.path.join(self.git_dir or '', 'HEAD'), encoding='utf-8', errors='replace') as f:
                head = f.read().strip()
        except OSError:
            return None
        if head.startswith('ref:'):
            return 'ref', head[4:].strip()
        return ('sha', head) if SHA_FULL.fullmatch(head) else None

    def tip(self, branch, also=None):
        """The full sha of the integration branch's tip: [project] branch (a branch name, refs/heads/<branch> first,
        or any revision), or HEAD when it is empty. Fatal: exit 2 for a branch the repository does not have, exit 4
        when HEAD, or the branch HEAD is on, has no commit yet. also: a dict whose keys, more revisions, get their
        shas (or None) from the same call."""
        revs = ([branch] if branch.startswith('refs/') else [f'refs/heads/{branch}', branch]) if branch else ['HEAD']
        got = self.resolve(revs + [r for r in (also or {}) if r not in revs])
        if also is not None:
            also.update((r, got.get(r)) for r in also)
        sha = next((got[r] for r in revs if got[r]), None)
        if sha:
            return sha
        head = self.head_ref()
        if head and head[0] == 'ref' and (not branch or head[1] == revs[0]):      # unborn: no commit yet
            raise Fatal(EXIT_ENV, f'no commit yet on {head[1].removeprefix("refs/heads/")} in {self.top}')
        if branch:
            raise Fatal(EXIT_USAGE, f'[project] branch = {branch!r}: no such branch or commit in {self.top}')
        raise Fatal(EXIT_ENV, f'HEAD has no commit in {self.top}')

    def log(self, include, exclude=(), walk=True):
        """The commits that the include shas reach (themselves included) and the exclude shas do not (git log's
        range), parents before children (--topo-order --reverse), as Commit records, in one `git log`; with walk
        False only the include commits themselves, in their order. Shas only: what a command line names goes through
        resolve first."""
        if not all(SHA_ARG.fullmatch(x) for x in (*include, *exclude)):
            raise ValueError(f'Git.log takes shas: {include!r}, {exclude!r}')
        if not include:
            return []
        fmt = f'%H%x00%P%x00%aI%x00%cI%x00%s%x00%(trailers:key={self.trailer},valueonly,separator=%x2C,unfold)'
        order = ['--topo-order', '--reverse'] if walk else ['--no-walk=unsorted']
        return [Commit(f[0], tuple(f[1].split()), f[2], f[3], f[4], trailer_values(f[5]))
                for f in self._records(['log', '-z', *order, '--no-show-signature', '--encoding=UTF-8',
                                        f'--format={fmt}', *include, *(f'^{x}' for x in exclude), '--'], 6)]

    def scan(self, tip):
        """(sha, parents, step ids of its trailers) of every commit the tip reaches, parents before children: the
        one walk over the branch that finds commits by trailer."""
        fmt = f'%H%x00%P%x00%(trailers:key={self.trailer},valueonly,separator=%x2C,unfold)'
        return [(f[0], tuple(f[1].split()), trailer_values(f[2]))
                for f in self._records(['log', '-z', '--topo-order', '--reverse', '--no-show-signature',
                                        f'--format={fmt}', tip, '--'], 3)]

    def _records(self, args, n):
        fields = git_text(self.run(args).stdout).split('\0')
        return [fields[i:i + n] for i in range(0, len(fields) - n + 1, n)]

    def changes(self, shas, firsts=None):
        """{sha: [Change, ...]} of each commit against its parent (a root commit: every path added), in one `git
        diff-tree --stdin -r -M --name-status -z`. A merge commit has no changes here, as in git log, unless firsts
        ({merge sha: its first parent}) names it: then it is compared with its first parent, which gives what the
        merge brings to the branch (the side line and any change of its own)."""
        out = {s: [] for s in shas}
        if not out:
            return out
        firsts = firsts or {}
        raw = self.run(['diff-tree', '--stdin', '--root', '-r', '-M', '--name-status', '-z'],
                       ''.join(f'{s} {firsts[s]}\n' if s in firsts else f'{s}\n' for s in out).encode('ascii')).stdout
        toks, cur, i = raw.split(b'\0'), None, 0
        while i < len(toks):
            t = toks[i].decode('ascii', 'replace')
            if not t:
                i += 1
            elif SHA_FULL.fullmatch(t):
                cur, i = t, i + 1
            elif DIFF_STATUS.fullmatch(t) and cur is not None and i + (3 if t[0] in 'RC' else 2) <= len(toks):
                paths = [x.decode('utf-8', 'surrogateescape') for x in toks[i + 1:i + (3 if t[0] in 'RC' else 2)]]
                out.setdefault(cur, []).append(Change(t[0], paths[-1], paths[0] if len(paths) == 2 else ''))
                i += 1 + len(paths)
            else:
                raise Fatal(EXIT_ENV, f'git diff-tree printed {t[:40]!r}, which plan.py does not read')
        return out

    def own_changes(self, merges):
        """{merge sha: [paths]}: the paths each merge changes against every one of its parents, the change of its
        own that no parent brings (an "evil" merge, a conflict resolved with new text), in one `git diff-tree --cc
        --name-status -z`; a clean merge has none."""
        out = {s: [] for s in merges}
        if not out:
            return out
        toks, cur, i = self.run(['diff-tree', '--stdin', '-r', '--cc', '--name-status', '-z'],
                                ''.join(f'{s}\n' for s in out).encode('ascii')).stdout.split(b'\0'), None, 0
        while i < len(toks):
            t = toks[i].decode('ascii', 'replace')
            if SHA_FULL.fullmatch(t):
                cur = t
            elif (COMBINED_STATUS.fullmatch(t) or DIFF_STATUS.fullmatch(t)) and cur is not None and i + 1 < len(toks):
                out.setdefault(cur, []).append(toks[i + 1].decode('utf-8', 'surrogateescape'))
                i += 1
            elif t:
                raise Fatal(EXIT_ENV, f'git diff-tree --cc printed {t[:40]!r}, which plan.py does not read')
            i += 1
        return out

    def is_ancestor(self, a, b):
        """True when commit a is b or an ancestor of b (git merge-base --is-ancestor)."""
        if not (SHA_ARG.fullmatch(a) and SHA_ARG.fullmatch(b)):
            raise ValueError(f'is_ancestor takes shas: {a!r}, {b!r}')
        return self.run(['merge-base', '--is-ancestor', a, b], ok=(0, 1)).returncode == 0

    def leftovers(self):
        """The work tree's uncommitted changes, untracked files included, as (XY, path, old) from `git status
        --porcelain -z --untracked-files=all` (old: a rename's source, else ''). With GIT_OPTIONAL_LOCKS=0 and
        --no-optional-locks: the index stays untouched, even when its stat data is stale. git status runs the
        repository's clean and process filters as any git status does; when it fails or runs too long (a filter
        program that is missing), the answer is None and leftover_problem says why: the leftover check is a warning,
        so it never stops a command."""
        self.leftover_problem = ''
        try:
            p = self.run(['status', '--porcelain', '-z', '--untracked-files=all'], ok=tuple(range(256)))
        except Fatal as e:
            self.leftover_problem = e.msg
            return None
        if p.returncode:
            msg = ' '.join(git_text(p.stderr).split()) or f'exit code {p.returncode}'
            self.leftover_problem = f'git status failed in {self.top}: {msg}'
            return None
        toks = p.stdout.split(b'\0')
        out, i = [], 0
        while i < len(toks):
            t = toks[i].decode('utf-8', 'surrogateescape')
            if len(t) < 4:
                i += 1
                continue
            xy, path = t[:2], t[3:]
            old = toks[i + 1].decode('utf-8', 'surrogateescape') if 'R' in xy or 'C' in xy else ''
            out.append((xy, path, old))
            i += 2 if old or 'R' in xy or 'C' in xy else 1
        return out


def trailer_values(text):
    """The step ids of a commit's trailers as git prints them with separator=%x2C (one trailer may list several,
    separated by commas): stripped, in their order, each once."""
    return tuple(dict.fromkeys(v.strip() for v in text.split(',') if v.strip()))


def same_folder(a, b):
    """True when two existing paths name the same folder (same device and inode: a name in another letter case on a
    file system that ignores case, a link); False when either cannot be read."""
    try:
        return os.path.samefile(a, b)
    except OSError:
        return False


def repo_is_plan_folder(plan):
    """Fatal (exit 2) when [project] repo names the plan folder itself under [history] vcs = "nested-git": the plan
    history is a repository of the plan's own there, so it cannot also be the project's repository."""
    repo = plan.cfg.project['repo']
    if repo and plan.cfg.history['vcs'] == 'nested-git' and \
            same_folder(os.path.join(os.path.abspath(plan.root), repo), plan.root):
        raise Fatal(EXIT_USAGE, f'{plan.cfg.name}: [project] repo = {repo!r} names the plan folder itself, but '
                                f'[history] vcs = "nested-git" keeps the plan history in a git repository of the '
                                f'plan\'s own there; the project repository must be another one (its top folder, '
                                f'relative to the plan folder), or set vcs = "none"')


def open_repo(plan, notes=None):
    """The project repository of a plan as a Git: [project] repo (relative to the plan folder), which must be a
    repository's top folder (else exit 2), else the repository that holds the plan folder (git rev-parse
    --show-toplevel). A plan folder with a .git of its own (the plan history, PF3) needs [project] repo, since
    git would find the plan's own repository (exit 2, naming the key); under nested-git repo may not name the plan
    folder itself (exit 2). Exit 4 when git or the repository is missing, or when it is a shallow clone: commits
    beyond its boundary would look missing and the boundary commit would look as if it added every file. With
    [project] branch empty and HEAD detached, one warning on stderr says that the integration branch is that
    commit (notes: a list that takes the warning instead, for doctor). plan: a Plan, or anything with its root and
    cfg."""
    cfg, root = plan.cfg, os.path.abspath(plan.root)
    repo = cfg.project['repo']
    nested = cfg.history['vcs'] == 'nested-git'
    if repo:
        start = os.path.normpath(os.path.join(root, repo))
        what = f'[project] repo = {repo!r} ({start})'
        if not os.path.isdir(start):
            raise Fatal(EXIT_ENV, f'{what}: no such folder')
        repo_is_plan_folder(plan)
    elif os.path.lexists(os.path.join(root, '.git')):
        hint = (' (the plan history, vcs = "nested-git"), so git would find that repository instead of the '
                'project\'s; set repo to the project repository\'s top folder, relative to the plan folder') if nested \
            else (', so git would find that repository; set repo to the project repository\'s top folder, relative to '
                  'the plan folder ("." when it is the plan folder itself)')
        raise Fatal(EXIT_USAGE, f'{cfg.name}: [project] repo is required: the plan folder {plan.root} has a .git of '
                                f'its own{hint}')
    else:
        start, what = root, f'the plan folder {plan.root}'
    g = Git(start, cfg.git['trailer'])
    p = g.run(['rev-parse', '--show-toplevel', '--is-shallow-repository', '--absolute-git-dir'], ok=(0, 128))
    lines = git_text(p.stdout).split('\n')
    top = lines[0]
    if p.returncode or not top or len(lines) < 3:
        msg = ' '.join(git_text(p.stderr).split())
        raise Fatal(EXIT_ENV, f'no git work tree at {what}' + (f': {msg}' if msg else ''))
    if repo and not same_folder(top, start):
        raise Fatal(EXIT_USAGE, f'{cfg.name}: [project] repo = {repo!r} is a folder inside the repository {top}, '
                                f'not its top folder; name the top folder (may_change paths are relative to it)')
    if lines[1] == 'true':
        raise Fatal(EXIT_ENV, f'the repository {top} is a shallow clone: the git checks need its whole history '
                              f'(commits beyond the clone\'s boundary would look missing); run git fetch --unshallow '
                              f'there')
    g.top, g.git_dir = top, lines[2]
    rel = os.path.relpath(os.path.realpath(root), os.path.realpath(top)).replace(os.sep, '/')
    g.plan_rel = None if rel == '.' or rel == '..' or rel.startswith('../') else rel
    head = g.head_ref() if not cfg.project['branch'] else None
    if head and head[0] == 'sha':
        msg = (f'HEAD is detached at {head[1][:7]} in {top}: the integration branch is that commit; set [project] '
               f'branch to check against a branch')
        if notes is None:
            print(f'plan.py: {msg}', file=sys.stderr)
        else:
            notes.append(msg)
    return g


def recorded_commit(plan, sid):
    """The commit a step records: its step file's commit, else its done-file entry's, when that is a sha (7 to 64
    hex digits; 'none' and '' are no commit); else ''."""
    for e in (plan.steps.get(sid), plan.done.get(sid)):
        c = e.get('commit') if e else None
        if isinstance(c, str) and SHA_ARG.fullmatch(c):
            return c
    return ''


def recorded_steps(plan, shas):
    """{sha: [step ids in plan order]} for the commits among shas (full shas) that a step records; an abbreviation
    names the one commit among shas that it starts (none when it starts several)."""
    ordered, out = sorted(set(shas)), {}
    for sid in plan.ordered_step_ids():
        c = recorded_commit(plan, sid)
        if not c:
            continue
        i = bisect.bisect_left(ordered, c)
        hits = [s for s in ordered[i:i + 2] if s.startswith(c)]      # sorted: a third one changes nothing
        if len(hits) == 1:
            out.setdefault(hits[0], []).append(sid)
    return out


def commit_steps(plan, commits):
    """[(Commit, [(step id, via), ...])]: each commit's steps are its trailer's values (via 'trailer'), else the
    steps that record it (via 'recorded', plan order), else none."""
    rec = recorded_steps(plan, [c.sha for c in commits])
    return [(c, [(s, 'trailer') for s in c.trailers] or [(s, 'recorded') for s in rec.get(c.sha, [])])
            for c in commits]


def step_commit_range(plan, git, ids=None, to_tip=False, walk=None):
    """The commits of the steps ids (None: every step of the plan) on the integration branch, and every commit between
    them: (commits, found) with commits as git.log gives them, parents before children, and found the step commits
    (full shas, by trailer and by recorded commit, in the branch's topological order). The range is every commit
    that one of the step commits (with to_tip: or the branch's tip) reaches, itself included, and the parents of the
    earliest step commit do not: in a linear history <first>^..<last> (<first>^..<tip>). No step commit on the
    branch: ([], []). walk: (tip, scan) when the caller has walked the branch already."""
    tip, scan = walk or (None, None)
    if walk is None:
        tip = git.tip(plan.cfg.project['branch'])
        scan = git.scan(tip)
    known = plan.all_ids() if ids is None else set(ids)
    rank = {sha: i for i, (sha, _, _) in enumerate(scan)}
    found = {sha for sha, _, trailers in scan if known.intersection(trailers)}
    found |= {sha for sha, sids in recorded_steps(plan, list(rank)).items() if known.intersection(sids)}
    if not found:
        return [], []
    found = sorted(found, key=rank.get)
    return git.log(found + [tip] if to_tip else found, scan[rank[found[0]]][1]), found


def commit_runs(plan, scan):
    """{sha: run id} for the commits of the walk (scan) that name a step of a [[run]] table, by trailer or by
    recorded commit: the latest of the runs (in plan order) whose steps it names, so a review's fix commit that also
    names a step of an earlier run belongs to the later run."""
    order, run_of = {r['id']: i for i, r in enumerate(plan.runs_in_order())}, step_runs(plan)
    rec = recorded_steps(plan, [sha for sha, _, _ in scan])
    out = {}
    for sha, _, trailers in scan:
        runs = [run_of[s] for s in (*trailers, *rec.get(sha, ())) if s in run_of]
        if runs:
            out[sha] = max(runs, key=order.get)
    return out


def run_commits(plan, git, n, walk=None):
    """The commits of run n (README: the commits of a run), parents before children, and its step commits: each
    commit on the integration branch that names steps of runs is a step commit of the latest of those runs
    (commit_runs). [git] run_commits = "branch" (the default): run n's commits are the ones its step commits reach
    and neither the step commits of the runs before it (plan order) nor the parents of the plan's earliest step
    commit reach; the newest run with step commits also takes every commit up to the branch's tip. So every commit
    after the plan's first one belongs to exactly one run, and in a linear history run n is <the last step commit of
    the run before>..<its last step commit> (the newest: ..<tip>). "steps" (a branch that several plans share):
    instead of the plan's, the parents of each first step commit of run n (one that reaches no other step commit of
    run n: one in a linear history, one per line when a merge joins lines that hold them, whichever parent the merge
    names first), and no run reaches past its last step commits, so in a linear history run n is <its first step
    commit>^..<its last step commit>, and a commit outside every run's span belongs to no run. Fatal (exit 2) for a
    run the plan does not have. walk: (tip, scan) when the caller has walked the branch already."""
    run_or_fail(plan, n, f'run {n}')
    tip, scan = walk or (None, None)
    if walk is None:
        tip = git.tip(plan.cfg.project['branch'])
        scan = git.scan(tip)
    runs = commit_runs(plan, scan)
    mine = [sha for sha, _, _ in scan if runs.get(sha) == n]
    if not mine:
        return [], []
    order = [r['id'] for r in plan.runs_in_order()]
    before = set(order[:order.index(n)])
    if plan.cfg.git['run_commits'] == 'steps':      # the run's own span: the parents of each first step commit
        own, reach, bounds = set(mine), {}, []
        for sha, parents, _ in scan:                # parents before children: does sha reach a step commit of run n?
            below = any(reach.get(p, False) for p in parents)
            reach[sha] = below or sha in own
            if sha in own and not below:            # a first step commit: it reaches no other step commit of run n
                bounds += parents
        to_tip = False
    else:                                           # the parents of the plan's first step commit; the newest run: tip
        first = next(sha for sha, _, _ in scan if sha in runs)
        bounds = list(next(parents for sha, parents, _ in scan if sha == first))
        to_tip = n == max(set(runs.values()), key=order.index)
    exclude = [sha for sha, _, _ in scan if runs.get(sha) in before] + bounds
    return git.log(mine + ([tip] if to_tip else []), exclude), mine


# ---------------------------------------------------------------- verify: the git checks, events and the clock
#
# The checks of a commit against the plan (README: verify), each a Finding with a V- code whose severity the command
# sets: V-SHA (the commit exists), V-ANCESTOR (the integration branch reaches it), V-TRAILER (it names its step in a
# [git] trailer; a step closed before this tool, that is without a done event in events.jsonl, is linked by its
# recorded commit instead), V-DEPS (every dependency is done and its commit is an ancestor of this one; a waiting
# dependency of a step whose kind is in [steps] proceed_past_waits is a warning), V-SCOPE (every path the commit
# changes, both sides of a rename, is covered by the may_change of its steps or goes with a covered path as a
# companion; a path under [git] protected is always reported, also for a commit that names no step; a step without
# may_change has its scope not recorded: counted, never a flag; a merge that names a step is compared with its first
# parent, one that names none reports its own changes), V-ORPHAN (run and range: a commit that names no step; a step
# that is not done while commits carry its trailer; with --run, a step done in the plan that no commit names) and
# V-LEFTOVER (uncommitted changes under the may_change of the steps checked: a warning everywhere). done refuses only
# on V-SHA, V-ANCESTOR and V-DEPS and records the others; verify reports them as errors.
# One walk over the integration branch (Git.scan) answers "on the branch" and the ancestry questions; the other calls
# are batched (cat-file, diff-tree, log).
#
# events.jsonl is the tool's own log in the plan folder, one JSON object per line with the keys of EVENT_KEYS. It is
# append-only in content: a new line is added by writing the old bytes and the new line through write_text_atomic.
# The clock (now) is the local time with its offset, to the second; for tests only, PLAN_TEST_NOW (an ISO 8601 time
# with an offset) replaces it.

EVENTS_FILE = 'events.jsonl'
EVENT_KEYS = ('ts', 'event', 'step', 'sha', 'by', 'note')
EVENT_TYPES = ('start', 'done', 'wait', 'resume', 'force', 'verify')
TEST_NOW = 'PLAN_TEST_NOW'
WORK_STATUS = ('open', 'in_progress', 'waits')     # a step that is not closed


def now():
    """The tool's clock: the local time with its offset, to the second. For tests only, the environment variable
    PLAN_TEST_NOW (an ISO 8601 time with an offset, such as 2026-01-02T10:00:00+01:00) replaces it (else exit 2)."""
    fixed = os.environ.get(TEST_NOW)
    if fixed is None:
        return datetime.datetime.now().astimezone().replace(microsecond=0)
    try:
        t = datetime.datetime.fromisoformat(fixed)
    except ValueError:
        t = None
    if t is None or t.tzinfo is None:
        raise Fatal(EXIT_USAGE, f'{TEST_NOW}={fixed!r} is no ISO 8601 time with an offset (a hook for tests; unset it '
                                f'in normal use)')
    return t


def event(kind, step='', sha='', by='', note='', when=None):
    """One events.jsonl entry, stamped with when (default: now()); kind is one of EVENT_TYPES."""
    if kind not in EVENT_TYPES:
        raise ValueError(f'event type {kind!r} is not one of {EVENT_TYPES}')
    return {'ts': (when or now()).isoformat(), 'event': kind, 'step': step, 'sha': sha, 'by': by, 'note': note}


def events_text(plan):
    """events.jsonl's text as it is ('' when it is missing), ending in a line end; Malformed (exit 2) when it is not
    UTF-8. A command that writes other files too reads it first, so such a file stops it before any write."""
    path = plan.path(EVENTS_FILE)
    old = read_text(path, EVENTS_FILE, raw=True) if os.path.isfile(path) else ''
    return old + '\n' if old and not old.endswith('\n') else old


def append_events(plan, events, old=None):
    """Add events (event()) as lines at the end of events.jsonl (old: its text from events_text, else read now): the
    old text and the new lines go through write_text_atomic, so the file only grows and a crash leaves the old file
    or the new one."""
    old = events_text(plan) if old is None else old
    write_text_atomic(plan.path(EVENTS_FILE), old + ''.join(
        json.dumps({k: e.get(k, '') for k in EVENT_KEYS}, ensure_ascii=False) + '\n' for e in events))


def scope_of(plan, sid):
    """A step's may_change, or None when the step records none (a done-file entry: its scope is not recorded)."""
    v = plan.entry(sid).get('may_change')
    return v if is_type('list[str]', v) else None


def background(call):
    """A future for call() (a function without arguments) run in a thread of its own while the caller goes on: for a
    git call whose answer is needed later. result() gives its value or raises its exception."""
    pool = ThreadPoolExecutor(1)
    try:
        return pool.submit(call)
    finally:
        pool.shutdown(wait=False)


def parallel(*calls):
    """The results of calls (functions without arguments) run at the same time in threads: for git calls that do not
    depend on each other (each starts a process and waits). The first exception, in the calls' order, is raised."""
    with ThreadPoolExecutor(len(calls)) as pool:
        futures = [pool.submit(c) for c in calls]
    return [f.result() for f in futures]


def plan_revs(plan, sids):
    """The commits that the steps sids and their dependencies record: what the checks of those steps resolve."""
    out = []
    for sid in sids:
        out.append(recorded_commit(plan, sid))
        for d in str_list(plan.entry(sid), 'depends_on'):
            end = plan.resolve_dep(d)[0]
            out.append(recorded_commit(plan, end) if end else '')
    return [r for r in dict.fromkeys(out) if r]


def commit_where(sha):
    return f'commit {sha[:7]}'


def step_where(plan, sid):
    """The file that holds a step: its step file, else the done file."""
    return f'steps/{plan.steps[sid]["_file"]}' if sid in plan.steps else plan.cfg.files['done']


class Checks:
    """The git checks of one plan on its repository (the section's comment). One walk over the integration branch
    (Git.scan) gives the commits it reaches, their parents and trailers; revisions are resolved in batches and
    remembered."""

    def __init__(self, plan, git, revs=(), tip=None, scan=None, resolved=None):
        """revs: revisions to resolve together with the tip (one call); or tip, scan and resolved ({rev: sha}) as a
        caller found them already."""
        self.plan, self.git, self.cfg = plan, git, plan.cfg
        self._resolved = dict(resolved or {}) if tip else dict.fromkeys(r for r in revs if r)
        self.tip = tip or git.tip(plan.cfg.project['branch'], self._resolved)
        self.scan = git.scan(self.tip) if scan is None else scan
        self.rank = {sha: i for i, (sha, _, _) in enumerate(self.scan)}
        self.parents = {sha: ps for sha, ps, _ in self.scan}
        self.trailers = {sha: tr for sha, _, tr in self.scan}
        self.by_tool = {e.get('step') for e in plan.events() if e.get('event') == 'done'}

    def walk(self):
        return self.tip, self.scan

    def resolve(self, revs):
        """{rev: full sha or None} (Git.resolve, each revision asked once)."""
        need = [r for r in dict.fromkeys(revs) if r not in self._resolved]
        if need:
            self._resolved.update(self.git.resolve(need))
        return {r: self._resolved.get(r) for r in revs}

    def on_branch(self, sha):
        return sha in self.rank

    def ancestor(self, a, b):
        """True when commit a is b or an ancestor of b (full shas): from the walk when the branch reaches b, else
        git merge-base --is-ancestor."""
        if a == b:
            return True
        if b not in self.rank:
            return self.git.is_ancestor(a, b)
        if a not in self.rank or self.rank[a] > self.rank[b]:
            return False                   # everything b reaches is on the branch, and parents come first
        floor, seen, todo = self.rank[a], {b}, [b]
        while todo:
            for p in self.parents.get(todo.pop(), ()):
                if p == a:
                    return True
                if p not in seen and self.rank.get(p, -1) > floor:
                    seen.add(p)
                    todo.append(p)
        return False

    def trailers_of(self, sha):
        """The step ids of a commit's trailers (the walk's, else one git log, which also gives its parents)."""
        if sha not in self.trailers:
            got = self.git.log([sha], walk=False)
            self.trailers[sha] = got[0].trailers if got else ()
            self.parents.setdefault(sha, got[0].parents if got else ())
        return self.trailers[sha]

    def parents_of(self, sha):
        """A commit's parents (the walk's, else one git log)."""
        if sha not in self.parents:
            self.trailers_of(sha)
        return self.parents.get(sha, ())

    def scope(self, sha, sids, changes):
        """V-SCOPE of one commit whose steps are sids (known ids; none: a commit that names no step, whose scope is
        not recorded): (recorded, findings). recorded is False when a step records no may_change (the scope is not
        recorded: no path is flagged then, but protected paths are)."""
        cfg, globs, recorded = self.cfg, [], bool(sids)
        for s in sids:
            sc = scope_of(self.plan, s)
            if sc is None:
                recorded = False
            else:
                globs += sc
        names, out, seen = and_list(sids), [], set()
        for ch in changes:
            for p in ([ch.old] if ch.kind == 'R' and ch.old else []) + [ch.path]:
                if p in seen or self.git.is_plan_path(p):          # the plan's own files: never flagged
                    continue
                seen.add(p)
                covered = scope_glob(globs, p, cfg.companions) is not None
                if any(glob_match(g, p) for g in cfg.git['protected']):
                    out.append(error('V-SCOPE', commit_where(sha), f'{path_text(p)}: a protected path ([git] '
                                                                   f'protected)' +
                                     ('' if covered or not recorded else f'; outside the may_change of {names}'),
                                     sids[0] if len(sids) == 1 else ''))
                elif recorded and not covered:
                    out.append(error('V-SCOPE', commit_where(sha), f'{path_text(p)}: outside the may_change of '
                                                                   f'{names}', sids[0] if len(sids) == 1 else ''))
        return recorded, out

    def merge_scope(self, sha, paths):
        """V-SCOPE of a merge that names no step: each path it changes against every parent (Git.own_changes), a
        change no step accounts for; a protected path says so."""
        cfg = self.cfg
        return [error('V-SCOPE', commit_where(sha), f'{path_text(p)}: ' + (
            'a protected path ([git] protected), changed by a merge that names no step' if any(
                glob_match(g, p) for g in cfg.git['protected']) else
            'changed by a merge that names no step (a change of its own, against every parent)'))
            for p in dict.fromkeys(paths) if not self.git.is_plan_path(p)]

    def leftovers(self, sids, found=False):
        """V-LEFTOVER (warnings): the work tree's uncommitted changes (found: Git.leftovers' result, else it runs
        now) under the may_change of the steps sids (companions count), each once, with the first step that covers
        it; when git status failed (None), one warning that says so."""
        out = []
        globs = [(s, scope_of(self.plan, s) or []) for s in sids]
        found = self.git.leftovers() if found is False else found
        if found is None:
            return [warning('V-LEFTOVER', '', f'not checked: {self.git.leftover_problem}')] if sids else []
        for xy, path, old in found:
            for p in [path] + ([old] if old else []):
                if self.git.is_plan_path(p):
                    continue
                hit = next((s for s, gs in globs if scope_glob(gs, p, self.cfg.companions)), None)
                if hit:
                    state = xy.strip() or xy
                    out.append(warning('V-LEFTOVER', '', f'{LEFTOVER_WORDS.get(state[:1], state)} {path_text(p)}: '
                                                         f'uncommitted, under the may_change of {hit}', hit))
                    break
        return out


LEFTOVER_WORDS = {'?': 'untracked', 'M': 'modified', 'A': 'added', 'D': 'deleted', 'R': 'renamed', 'C': 'copied',
                  'T': 'type changed', 'U': 'unmerged'}       # git status --porcelain's first letter, in V-LEFTOVER


def dep_findings(plan, sid, sha='', where='', checks=None):
    """V-DEPS of step sid closed at sha (a full sha; '' for none, then without ancestry and without git): every
    dependency is done (a dropped one counts by its replacement; a waiting one is a warning when the step's kind is in
    [steps] proceed_past_waits), and its recorded commit is in the repository and an ancestor of sha (checks:
    Checks)."""
    out, e = [], plan.entry(sid)
    kind = e.get('kind')
    for d in str_list(e, 'depends_on'):
        end, path = plan.resolve_dep(d)
        if end is None:
            why = 'names no replaced_by' if len(path) == 1 else f'its replacements lead nowhere ({" → ".join(path)})'
            out.append(error('V-DEPS', where, f'{sid} depends on {d}, which is dropped and {why}', sid))
            continue
        dep = d if end == d else f'{d} (dropped; its replacement {end})'
        st = plan.status(end)
        if st == 'waits' and kind in plan.cfg.steps['proceed_past_waits']:
            out.append(warning('V-DEPS', where, f'{sid} depends on {dep}, which waits; {kind} steps proceed past '
                                                f'waits', sid))
        elif st != 'done':
            out.append(error('V-DEPS', where, f'{sid} depends on {dep}, which is {st}', sid))
        elif sha and checks is not None:
            dc = recorded_commit(plan, end)
            full = checks.resolve([dc])[dc] if dc else None
            if dc and not full:
                why = 'is ambiguous (it starts more than one commit)' if dc in checks.git.ambiguous else \
                    'is not in the repository'
                out.append(error('V-DEPS', where, f'{sid} depends on {dep}, whose commit {dc} {why}', sid))
            elif full and not checks.ancestor(full, sha):
                out.append(error('V-DEPS', where, f'{sid} depends on {dep}, whose commit {dc[:7]} is no ancestor of '
                                                  f'{sha[:7]}', sid))
    return out


def done_checks(plan, sid, fm, sha):
    """Every finding of done for step sid at sha ('none' or a sha), as Finding records: the errors refuse (exit 3
    unless --force), the warnings are recorded. Plan rules: the step is done at another commit (E-DONE-CONFLICT), it
    is dropped (E-DONE-DROPPED), 'none' for a kind that [steps] close_without_commit does not list (E-DONE-NONE).
    The git checks (with a sha; 'none' needs no repository): V-SHA, V-ANCESTOR and V-DEPS refuse; V-SCOPE and
    V-TRAILER (and a waiting dependency's V-DEPS) are warnings that go into the change-log line and the event;
    V-LEFTOVER is a warning on stderr only. fm: the step's front matter as it is now."""
    rel = f'steps/{plan.steps[sid]["_file"]}'
    old, status, kind = fm.get('commit'), fm.get('status'), fm.get('kind')
    out = []
    if status == 'done' and isinstance(old, str) and old and not same_commit(old, sha):
        out.append(error('E-DONE-CONFLICT', rel, f'{sid} is done at {old} already; ' + (
            f'done {sid} none would close it without that commit' if sha == 'none' else f'{sha} is another commit'),
            sid))
    elif status == 'dropped':
        out.append(error('E-DONE-DROPPED', rel, f'{sid} is dropped', sid))
    if sha == 'none':
        if kind not in plan.cfg.steps['close_without_commit']:
            kinds = ', '.join(plan.cfg.steps['close_without_commit'])
            what = f'a {kind} step' if isinstance(kind, str) and kind else 'a step without a kind'
            out.append(error('E-DONE-NONE', rel, f'{sid} is {what}; ' + (
                f'only these kinds close without a commit ([steps] close_without_commit): {kinds}' if kinds else
                '[steps] close_without_commit lists no kind, so every step closes with a commit: give its sha'),
                sid))
        return out + dep_findings(plan, sid, '', rel)
    git = plan.repo()
    resolved = dict.fromkeys([sha] + plan_revs(plan, [sid]))
    tip = git.tip(plan.cfg.project['branch'], resolved)
    full = resolved[sha]
    if not full:
        out.append(error('V-SHA', rel, f'{sha} {git.no_commit(sha)}', sid))
        return out + dep_findings(plan, sid, '', rel)
    scan, changes, left = parallel(lambda: git.scan(tip), lambda: git.changes([full]), git.leftovers)
    ck = Checks(plan, git, tip=tip, scan=scan, resolved=resolved)
    parents = ck.parents_of(full)
    if len(parents) > 1:               # a merge: what it brings to the branch, against its first parent
        changes = git.changes([full], {full: parents[0]})
    where = commit_where(full)
    if not ck.on_branch(full):
        out.append(error('V-ANCESTOR', where, f'the integration branch ({plan.cfg.project["branch"] or "HEAD"}) does '
                                              f'not reach {sha}', sid))
    out += dep_findings(plan, sid, full, rel, ck)
    if sid not in ck.trailers_of(full):
        out.append(warning('V-TRAILER', where, f'carries no "{plan.cfg.git["trailer"]}: {sid}" trailer', sid))
    recorded, scope = ck.scope(full, [sid], changes[full])
    out += [f._replace(severity='warning') for f in scope]
    out += ck.leftovers([sid], left)
    return out


def check_git(plan, only):
    """check --git: the plan's statuses against the integration branch. A done step whose recorded commit names no
    commit (V-SHA) or one the branch does not reach (V-ANCESTOR): errors; a step that is not closed (open, in progress,
    waits) while commits on the branch carry its trailer (V-ORPHAN): a warning. only: the stages of --stage."""
    ids = [s for s in plan.ordered_step_ids() if s in plan.all_ids() and (not only or in_stages(plan.entry(s), only))]
    ck = Checks(plan, plan.repo(), [recorded_commit(plan, s) for s in ids])
    carried = {}
    for sha, _, trailers in ck.scan:
        for t in trailers:
            carried.setdefault(t, []).append(sha)
    rec = {s: recorded_commit(plan, s) for s in ids}
    got = ck.resolve([c for c in rec.values() if c])
    branch = plan.cfg.project['branch'] or 'HEAD'
    for sid in ids:
        st, c, where = plan.status(sid), rec[sid], step_where(plan, sid)
        if st == 'done' and c:
            if not got[c]:
                plan.err('V-SHA', where, f'{sid} is done at {c}, which {ck.git.no_commit(c)}', sid)
            elif not ck.on_branch(got[c]):
                plan.err('V-ANCESTOR', where, f'{sid} is done at {c}, which the integration branch ({branch}) does not '
                                              f'reach', sid)
        elif st in WORK_STATUS and carried.get(sid):
            n = len(carried[sid])
            plan.warn('V-ORPHAN', where, f'{sid} is {st} in the plan, but '
                                         f'{"1 commit" if n == 1 else f"{n} commits"} on the integration branch '
                                         f'{"carries" if n == 1 else "carry"} its trailer: '
                                         f'{", ".join(x[:7] for x in carried[sid])}', sid)


# ---------------------------------------------------------------- queries
#
# Each read command computes its result once and prints it as text or, with --json, as the envelope (json_out).
# brief, ready, run and who keep v0's text layout and only add lines.

def step_json(plan, sid):
    """A step as the JSON results name it: id, title, stage, run, kind, status, hours (null when the plan has no
    such value; the status of an unknown id is "unknown")."""
    e = plan.entry(sid)
    return {'id': sid, 'title': e.get('title'), 'stage': e.get('stage'), 'run': e.get('run'), 'kind': e.get('kind'),
            'status': plan.status(sid), 'hours': e.get('hours')}


def readiness_json(plan, sid, closed=False):
    """{blockers, notes, gates} of a step as lists of {kind, id, reason}; empty for a closed step."""
    r = Readiness((), (), ()) if closed else plan.readiness(sid)
    return {'blockers': [b.as_dict() for b in r.blockers], 'notes': [b.as_dict() for b in r.notes],
            'gates': [b.as_dict() for b in r.gates]}


def refuse(plan, args, errors, note=''):
    """A read command without a result (exit 1): with --json the envelope with the errors and data null; else the
    error lines on stderr, then note (a 'plan.py: ...' line) when given."""
    if args.json:
        return json_out(args.cmd, plan.cfg.findings + list(errors), None, EXIT_FINDINGS)
    for f in errors:
        print(f.line(), file=sys.stderr)
    if note:
        print(f'plan.py: {note}', file=sys.stderr)
    return EXIT_FINDINGS


def readiness_lines(plan, sid, indent, blockers=None):
    """The lines ready and run print under a step: 'blocked by', 'notes' and 'gates', each a list joined by '; '."""
    r = plan.readiness(sid)
    out = []
    for word, items in (('blocked by', r.blockers if blockers is None else blockers), ('notes', r.notes),
                        ('gates', r.gates)):
        if items:
            out.append(f'{"":{indent}}{word}: ' + '; '.join(b.reason for b in items))
    return out


def run_or_fail(plan, n, what):
    """The [[run]] table of run n; Fatal (exit 2) when there is none."""
    r = plan.runs.get(n)
    if not r:
        known = ', '.join(str(x) for x in sorted(plan.runs, key=natural_key)) or 'none'
        raise Fatal(EXIT_USAGE, f'{what}: no run {n} (the runs: {known})')
    return r


def cmd_ready(plan, args):
    """The open steps without a blocker (READY), in plan order; --all adds the blocked ones; --run N keeps the steps of
    run N. The step line keeps v0's layout ('waits for' names the dependencies that block); the lines below it name
    every other blocker, the notes and the gates."""
    ids = plan.ordered_step_ids()
    if args.run is not None:
        listed = set(run_or_fail(plan, args.run, f'ready --run {args.run}').get('steps', []))
        ids = [s for s in ids if s in listed]
    shown = []
    for sid in ids:
        e = plan.steps.get(sid)
        if not e or e.get('status') != 'open':
            continue
        if plan.blockers(sid) and not args.all:
            continue
        shown.append(sid)
    if args.json:
        return json_out('ready', plan.cfg.findings, {'steps': [
            dict(step_json(plan, sid), ready=not plan.blockers(sid), **readiness_json(plan, sid)) for sid in shown]},
            EXIT_OK)
    for sid in shown:
        e, blockers = plan.steps[sid], plan.blockers(sid)
        mark = 'READY  ' if not blockers else 'blocked'
        low, high = hours_pair(e) or ('?', '?')
        line = f'{mark} {sid:12} run {e.get("run")}  {e.get("title")}  ({low}-{high} h)'
        waits = [b.id for b in blockers if b.kind in ('dep', 'waits')]
        if waits:
            line += f'  waits for: {", ".join(waits)}'
        if e.get('needs'):
            line += f'  needs: {"; ".join(str(x) for x in as_list(e["needs"]))}'
        print(line)
        plain = {f'dependency {d} is open' for d in waits} | {f'dependency {d} is in progress' for d in waits}
        more = [b for b in blockers if b.reason not in plain]      # 'waits for' says all there is about these
        for x in readiness_lines(plan, sid, 8, more):
            print(x)
    if not shown:
        print('nothing ready')
    return EXIT_OK


def wait_json(plan, sid):
    """A step's wait while it waits (status waits): {on, kind, status, note}, kind and status those of the decision or
    external it waits on (null when on names none); else None."""
    e = plan.steps[sid]
    if e.get('status') != 'waits':
        return None
    on, note = wait_of(e)
    target = wait_target(plan, on)
    st = (plan.decisions if target[0] == 'decision' else plan.externals)[target[1]].get('status') if target else None
    return {'on': on, 'kind': target[0] if target else None, 'status': st if isinstance(st, str) else None,
            'note': note}


def resumed_json(plan, sid):
    """The resume event that ended a step's last wait, {ts, by, note} (its note keeps the wait's), while the step is
    open or in progress and, since its last done event, its last wait or resume event is that resume; else None."""
    if plan.steps[sid].get('status') not in WAIT_FROM:
        return None
    last = None
    for x in plan.events():
        if x.get('step') == sid and x.get('event') in ('done', 'wait', 'resume'):
            last = x if x.get('event') != 'done' else None
    if last is None or last.get('event') != 'resume':
        return None
    return {k: last.get(k) if isinstance(last.get(k), str) else None for k in ('ts', 'by', 'note')}


def wait_lines(w, r):
    """The lines brief prints first: a step's wait (wait_json), or the resume that ended its last wait
    (resumed_json)."""
    if w:
        what = f' ({w["kind"]}, {w["status"] or "no status"})' if w['kind'] else \
            ' (no decision or external of that name)' if w['on'] else ''
        return ['Waits' + (f' on {w["on"]}' if w['on'] else '') + what + (f': {w["note"]}' if w['note'] else '')]
    if r:
        when = clock_text(r['ts']) if parse_time(r['ts']) else r['ts'] or 'at a time not recorded'
        return [f'Resumed {when} after a wait' + (f' {r["note"]}' if r['note'] else '')]
    return []


def brief_texts(plan, e, raw=False):
    """A function that gives a step field's value as brief shows it: the texts of the fields the schema marks text
    = true (a string, or each string of a list) with their decision references shown (Plan.shown), unless raw."""
    spec = plan.cfg.all_fields()

    def show(f, v):
        if raw or not spec.get(f, {}).get('text'):
            return v
        if isinstance(v, list):
            return [plan.shown(x) if isinstance(x, str) else x for x in v]
        return plan.shown(v) if isinstance(v, str) else v
    return show


def brief_json(plan, sid, raw=False, notes=None):
    """The data of brief --json: the step, its wait or the resume that ended it, its project fields, needs, blockers,
    notes and gates, its dependencies, its decisions with their binding values, its sections, may_change, tests,
    stop rules, brief sections, its text, the later steps that depend on it (in plan order) and last the size of the
    text brief prints and of the files every agent also reads (brief_size; its warnings go into notes when given).
    The texts show their decision references as the text output does (raw: as written)."""
    cfg, e = plan.cfg, plan.steps[sid]
    show = brief_texts(plan, e, raw)
    decisions = []
    for d in as_list(e.get('decisions')):
        did, x = plan.decision_named(d)
        decisions.append({'name': d, 'id': did if x else None, 'value': x.get('value') if x else None,
                          'status': x.get('status') if x else None, 'date': x.get('date') if x else None,
                          'decided_by': plan.decided_by(did) if x else None,
                          'meaning': x.get('meaning') if x else None})
    sections = []
    for f, spec in cfg.fields.items():
        sec = cfg.section(spec['ref'])
        if sec is not None and e.get(f):
            texts = plan.sections.get(sec['id'], {})
            sections += [{'section': sec['id'], 'field': f, 'number': n, 'text': section_text(texts, n)}
                         for n in as_list(e[f])]
    return dict(
        step=dict(step_json(plan, sid), commit=e.get('commit') or None),
        wait=wait_json(plan, sid), resumed=resumed_json(plan, sid),
        preamble=cfg.brief['preamble'] or None,
        fields={f: show(f, e[f]) for f in cfg.fields if f in e},
        needs=e.get('needs', []),
        **readiness_json(plan, sid, e.get('status') in CLOSED),
        depends_on=[{'id': d, 'title': plan.entry(d).get('title'), 'status': plan.status(d),
                     'commit': plan.entry(d).get('commit') or None} for d in as_list(e.get('depends_on'))],
        decisions=decisions,
        sections=sections,
        may_change=e.get('may_change', []), tests=e.get('tests', []),
        stop_rules=show('stop_rules', e.get('stop_rules', [])),
        brief_sections=[{'field': f, 'heading': spec['brief_section'], 'value': show(f, e[f])}
                        for f, spec in cfg.fields.items() if spec['brief_section'] and e.get(f)],
        text=e.get('_body', '').strip() if raw else plan.shown(e.get('_body', '').strip()),
        dependents=plan.plan_order(plan.downstream(sid)),
        size=brief_size(plan, sid, brief_text(plan, sid, raw), notes))


def brief_text(plan, sid, raw=False):
    """The text brief prints for a step, up to its size line: v0's layout, with lines added (the wait or resume note
    first, blockers, notes and gates; decision references shown unless raw)."""
    cfg, e = plan.cfg, plan.steps[sid]
    out = []

    def say(line=''):
        out.append(f'{line}\n')
    show = brief_texts(plan, e, raw)
    first = wait_lines(wait_json(plan, sid), resumed_json(plan, sid))     # the resume note comes first
    if first:
        say('\n'.join(first) + '\n')
    say(f'# Brief for {sid}: {e.get("title")}  (stage {e.get("stage")}, run {e.get("run")}, {e.get("kind")}, '
        f'status {e.get("status")})')
    say()
    if cfg.brief['preamble']:
        say(cfg.brief['preamble'].rstrip('\n'))
    say(f'Hours: {e.get("hours")}' + ''.join(f'   {spec["brief"]}: {show(f, e.get(f))}'
                                             for f, spec in cfg.fields.items() if spec['brief']))
    if e.get('needs'):
        say('Outside prerequisites: ' + '; '.join(str(x) for x in as_list(e['needs'])))
    if e.get('status') not in CLOSED:
        r = plan.readiness(sid)
        for label, items in (('Blocked by', r.blockers), ('Note', r.notes), ('Gate', r.gates)):
            for b in items:
                say(f'{label}: {b.reason}{plan.external_title(b)}')
    empty = cfg.brief_empty
    say('\n## Depends on')
    deps = as_list(e.get('depends_on'))
    if not deps:
        say(f'- {empty["depends_on"]}')
    for d in deps:
        c = plan.entry(d).get('commit', '')
        say(f'- {d} {plan.title(d)}: {plan.status(d)}{" at " + c if c and isinstance(c, str) else ""}')
    say('\n## Decisions this step relies on (binding values)')
    ids = as_list(e.get('decisions'))
    if not ids:
        say(f'- {empty["decisions"]}')
    for d in ids:
        did, x = plan.decision_named(d)
        if not x:
            say(f'- {d}: UNKNOWN (not in decisions.toml)')
            continue
        say(f'- {did} = {x.get("value")} ({decision_tag(x)}): {x.get("meaning")}')
    for f, spec in cfg.fields.items():
        sec = cfg.section(spec['ref'])
        if sec is None or not e.get(f):
            continue
        say(f'\n## {sec["title"]}')
        texts = plan.sections.get(sec['id'], {})
        for n in as_list(e[f]):
            say(section_text(texts, n) or f'## {sec["prefix"]}{n}: MISSING in {sec["file"]}')
            say()
    say('\n## May change')
    for g in as_list(e.get('may_change')) or [empty['may_change']]:
        say(f'- {g}')
    say('\n## Tests\n' + ('\n'.join(f'- {t}' for t in as_list(e.get('tests'))) or f'- {empty["tests"]}'))
    say('\n## Stop rules\n' + ('\n'.join(f'- {s}' for s in as_list(show('stop_rules', e.get('stop_rules')))) or
                                f'- {empty["stop_rules"]}'))
    for f, spec in cfg.fields.items():
        v = show(f, e.get(f))
        if spec['brief_section'] and v:
            body = '\n'.join(f'- {x}' for x in v) if isinstance(v, list) else str(v)
            say(f'\n## {spec["brief_section"]}\n' + body)
    body = e.get('_body', '').strip()
    say('\n## The step\n' + (body if raw else plan.shown(body)))
    down = plan.downstream(sid)
    if down:
        say('\n## Later steps that depend on this one (edit their text directly if your work changes what they need)')
        say(', '.join(down))
    return ''.join(out)


def cmd_brief(plan, args):
    cfg = plan.cfg
    e = plan.steps.get(args.step)
    if not e:
        raise Fatal(EXIT_USAGE, f'brief {args.step}: no step file for {args.step}')
    bad = plan.bad_names_in(args.step)
    if bad:
        # an ambiguous decision name: no brief rather than a wrong binding value
        return refuse(plan, args, [error('E-DECISION-ALIAS', 'decisions.toml', plan.bad_names[name]) for name in bad],
                      f'brief {args.step}: the step names {and_list(bad)}; fix decisions.toml first')
    notes = []                         # the size warnings (brief_size)
    if args.json:
        data = brief_json(plan, args.step, args.raw, notes)
        return json_out('brief', cfg.findings + notes, data, EXIT_OK)
    text = brief_text(plan, args.step, args.raw)
    size = brief_size(plan, args.step, text, notes)
    sys.stdout.write(text if args.quiet else f'{text}\n{size_line(size)}\n')
    for f in notes:
        print(f.line(), file=sys.stderr)
    return EXIT_OK


# ---------------------------------------------------------------- brief size
#
# What an agent reads before it works on a step: the brief, plus the files every agent also reads ([brief] also_read,
# by default the plan's rules file when the plan folder holds one). A size is UTF-8 bytes (the brief's: the text brief
# prints, up to its size line; a file's: its text with LF line ends, as the tool reads every text); tokens are an
# estimate, bytes / 4 rounded, since the real count depends on the model's tokenizer and the text (the tool has none).
# Above [brief] max_tokens (0, the default: no limit) brief warns (W-BRIEF-SIZE); check computes no brief and reports
# neither.

TOKEN_BYTES = 4                    # bytes per token, the estimate of the brief's size


def est_tokens(n):
    """The estimated tokens of n bytes: n / TOKEN_BYTES, rounded half up."""
    return (2 * n + TOKEN_BYTES) // (2 * TOKEN_BYTES)


def text_size(path):
    """The size of a file as the tool reads a text: its bytes with LF line ends ('\\r\\n' and '\\r' count as '\\n', so a
    copy with CRLF line ends has the same size); None when it is no file or cannot be read."""
    if not os.path.isfile(path):
        return None
    try:
        with open(path, 'rb') as f:
            data = f.read()
    except OSError:
        return None
    return len(data) if b'\r' not in data else len(data.replace(b'\r\n', b'\n').replace(b'\r', b'\n'))


def brief_size(plan, sid, text, notes=None):
    """The size of a step's brief text and of the files every agent also reads: {brief: {bytes, tokens}, also_read:
    [{file, bytes, tokens}] (in [brief] also_read's order), total: {bytes, tokens}, max_tokens (null: no limit)}. A
    file that [brief] also_read names and that is not there is left out with the warning W-BRIEF-READ (the default,
    the rules file, silently); a total above max_tokens is the warning W-BRIEF-SIZE. The warnings go into notes when
    given."""
    cfg = plan.cfg
    found, files = [], []
    for rel in cfg.brief['also_read']:
        size = text_size(plan.path(rel))
        if size is not None:
            files.append({'file': rel, 'bytes': size, 'tokens': est_tokens(size)})
        elif cfg.also_read_given:
            found.append(warning('W-BRIEF-READ', cfg.name, f'[brief] also_read names {rel}, which is not a file '
                                                           f'(the paths are relative to the plan folder): its size '
                                                           f'is left out'))
    n = len(text.encode('utf-8'))
    total = n + sum(f['bytes'] for f in files)
    limit = cfg.brief['max_tokens'] or None
    if limit and est_tokens(total) > limit:
        what = f'the brief of {sid}' + (f' and {and_list([f["file"] for f in files])}' if files else '')
        found.append(warning('W-BRIEF-SIZE', step_where(plan, sid),
                             f'{what} come{"s"[:not files]} to ≈ {est_tokens(total)} tokens ({total} bytes), above '
                             f'[brief] max_tokens = {limit}: every agent on this step reads all of it', sid))
    if notes is not None:
        notes.extend(found)
    return {'brief': {'bytes': n, 'tokens': est_tokens(n)}, 'also_read': files,
            'total': {'bytes': total, 'tokens': est_tokens(total)}, 'max_tokens': limit}


def size_line(size):
    """brief's last line: 'Brief size: 3210 bytes (≈ 803 tokens); also read: <file> 20480 bytes (≈ 5120 tokens);
    total 23690 bytes (≈ 5923 tokens)'; the also-read part and the total only when there are such files, and
    '; limit 16000 tokens' when [brief] max_tokens sets one."""
    def amount(x):
        return f'{x["bytes"]} bytes (≈ {x["tokens"]} tokens)'
    line = f'Brief size: {amount(size["brief"])}'
    if size['also_read']:
        line += '; also read: ' + ', '.join(f'{f["file"]} {amount(f)}' for f in size['also_read'])
        line += f'; total {amount(size["total"])}'
    if size['max_tokens']:
        line += f'; limit {size["max_tokens"]} tokens'
    return line


def repo_root(plan):
    """The project repository's folder from [project] repo (relative to the plan folder), or '' when not set."""
    repo = plan.cfg.project['repo']
    return os.path.normpath(os.path.join(os.path.abspath(plan.root), repo)) if repo else ''


def work_tree(plan):
    """The project repository's folder when it holds a repository (a .git entry), else ''."""
    root = repo_root(plan)
    return root if root and os.path.exists(os.path.join(root, '.git')) else ''


def repo_rel(plan, p):
    """A path as who and tests-for match it: relative to the repository (an absolute path under [project] repo loses
    that folder), without leading './' (as find prints paths)."""
    root = repo_root(plan)
    if root and p.startswith(root + '/'):
        p = p[len(root) + 1:]
    while p.startswith('./'):
        p = p[2:]
    return p


def cmd_who(plan, args):
    """The steps whose may_change matches a repository path, as git reads the entries (scope_glob without
    companions), in plan order, each with the first entry that matches."""
    p = repo_rel(plan, args.path)
    hits = []
    for sid in plan.ordered_step_ids():
        e = plan.steps.get(sid)
        if not e:
            continue
        found = scope_glob(str_list(e, 'may_change'), p)
        if found:
            hits.append((sid, found[0]))
    if args.json:
        return json_out('who', plan.cfg.findings, {'path': p, 'steps': [dict(step_json(plan, sid), via=g)
                                                                        for sid, g in hits]}, EXIT_OK)
    for sid, g in hits:
        print(f'{sid:12} {plan.status(sid):8} run {plan.steps[sid].get("run")}  via {g}')
    if not hits:
        print('no step lists it')
    return EXIT_OK


BUILT = ('done', 'in_progress', 'waits')    # steps whose work exists or is under way: tests-for takes their tests


def cmd_tests_for(plan, args):
    """The tests to run after changing paths: the union of the tests of every step whose may_change covers one of
    the paths and whose work exists or is under way (done, in progress or waits; --all: any status), with those
    steps. may_change is read as who reads it (scope_glob), and a companion (a .meta file of [git] companions)
    counts for the file or folder it goes with, as in the scope check. The open and dropped steps that cover a path
    are named as left out (their tests mostly do not exist yet); a path that no step covers adds nothing (listed)."""
    paths, left = [], []
    for p in args.paths:
        p = repo_rel(plan, p)
        if p not in paths:
            paths.append(p)
    hits = {}                          # step -> [(path, entry, companion template or '')], plan order
    for sid in plan.ordered_step_ids():
        e = plan.steps.get(sid)
        if not e:
            continue
        globs = str_list(e, 'may_change')
        found = [(p,) + m for p in paths for m in [scope_glob(globs, p, plan.cfg.companions)] if m]
        if found and (args.all or plan.status(sid) in BUILT):
            hits[sid] = found
        elif found:
            left.append((sid, found))
    tests = {}                         # test -> the steps that list it, plan order
    for sid in hits:
        for t in str_list(plan.steps[sid], 'tests'):
            if sid not in tests.setdefault(t, []):
                tests[t].append(sid)
    names = sorted(tests, key=natural_key)
    covered = {p for found in list(hits.values()) + [f for _, f in left] for p, _, _ in found}
    unmatched = [p for p in paths if p not in covered]
    if args.json:
        return json_out('tests-for', plan.cfg.findings, {
            'all': args.all, 'paths': paths, 'tests': [{'name': t, 'steps': tests[t]} for t in names],
            'steps': [dict(step_json(plan, sid), tests=str_list(plan.steps[sid], 'tests'),
                           covers=[{'path': p, 'via': g, 'companion': c or None} for p, g, c in hits[sid]])
                      for sid in hits],
            'left_out': [sid for sid, _ in left], 'unmatched': unmatched}, EXIT_OK)
    w = max((len(t) for t in names), default=0)
    out = ['tests:' + ('' if names else ' none')] + [f'  {t:{w}}  {", ".join(tests[t])}' for t in names]
    out.append('steps:' + ('' if hits else ' none'))
    for sid, found in hits.items():
        out.append(f'  {sid:12} {plan.status(sid):8} run {plan.steps[sid].get("run")}  ' + '; '.join(
            f'{p} via {g}' + (f' (companion {c})' if c else '') for p, g, c in found) +
            ('' if str_list(plan.steps[sid], 'tests') else '  (no tests)'))
    if left:
        out.append(f'left out (open or dropped; --all adds them): {", ".join(sid for sid, _ in left)}')
    if unmatched:
        out.append(f'no step lists: {", ".join(unmatched)}')
    print('\n'.join(out))
    return EXIT_OK


def external_users(plan, xid):
    """The step files (plan order) whose needs or gates, or their stage's, name the external xid."""
    return [sid for sid in plan.ordered_step_ids() if sid in plan.steps and
            any(xid in str_list(src, f) for src in (plan.steps[sid], plan.stage_of(sid)) for f in ('needs', 'gates'))]


def cmd_affects(plan, args):
    """What uses an id: the steps that name or mention a decision; the steps that need or gate on an external (or
    whose stage does); the steps that refer to a numbered section; the steps that depend on a step."""
    x = args.id
    sec, n = plan.section_of(x)
    if x in plan.bad_names:
        return refuse(plan, args, [error('E-DECISION-ALIAS', 'decisions.toml', plan.bad_names[x])])
    if x in plan.decisions or x in plan.aliases:
        did = plan.aliases.get(x, x)
        d = plan.decisions[did]
        kind, head = 'decision', f'{did} = {d.get("value")} ({d.get("status")}): {d.get("meaning")}'
        target = {'id': did, 'value': d.get('value'), 'status': d.get('status'), 'meaning': d.get('meaning')}
        steps = [sid for sid in plan.ordered_step_ids() if sid in plan.steps and
                 (did in [plan.aliases.get(i, i) for i in str_list(plan.steps[sid], 'decisions')]
                  or did in plan.mentioned(plan.steps[sid]))]
    elif x in plan.externals:
        xe = plan.externals[x]
        mode = xe.get('mode', 'start')
        kind, head = 'external', f'{x} = {xe.get("status")} ({mode}): {xe.get("title")}'
        target = {'id': x, 'title': xe.get('title'), 'kind': xe.get('kind'), 'status': xe.get('status'), 'mode': mode}
        steps = external_users(plan, x)
    elif sec is not None and (n in plan.sections.get(sec['id'], {}) or x not in plan.all_ids()):
        title = plan.sections.get(sec['id'], {}).get(n)
        if title is None:
            return refuse(plan, args, [error('E-ID-UNKNOWN', '', f'{x}: {sec["name"]} {n} is not in {sec["file"]}')])
        kind, head = 'section', title.split('\n')[0]
        target = {'section': sec['id'], 'number': n, 'title': title.split('\n')[0].lstrip('#').strip()}
        fields = plan.section_fields(sec['id'])
        steps = [sid for sid in plan.ordered_step_ids() if sid in plan.steps and
                 any(n in (v if isinstance(v, list) else [v]) for v in (plan.steps[sid].get(f) for f in fields))]
    elif x in plan.all_ids():
        kind, head, target = 'step', None, step_json(plan, x)
        steps = plan.downstream(x)
    else:
        names = ''.join(f', {s["name"]} ({s["prefix"]}<n>)' for s in plan.cfg.sections if s['prefix'])
        return refuse(plan, args, [error('E-ID-UNKNOWN', '', f'{x}: not a decision, external{names} or step')])
    if args.json:
        return json_out('affects', plan.cfg.findings, {'id': x, 'type': kind, 'target': target, 'steps': [
            step_json(plan, s) for s in (plan.plan_order(steps) if kind == 'step' else steps)]}, EXIT_OK)
    if head is not None:
        print(head)
    for s in steps:
        if kind == 'step':
            print(f'  {s:12} {plan.status(s):6} {plan.title(s)}')
        else:
            print(f'  {s:12} {plan.status(s):6} run {plan.entry(s).get("run")}  {plan.title(s)}')
    return EXIT_OK


def cmd_deps(plan, args):
    """The steps a step depends on, directly or not (upstream), and the steps that depend on it (downstream)."""
    sid = args.step
    if sid not in plan.all_ids():
        return refuse(plan, args, [error('E-ID-UNKNOWN', '', f'{sid}: no step file and no '
                                                             f'{plan.cfg.files["done"]} entry')])
    up, down = plan.upstream(sid), plan.downstream(sid)
    if args.json:
        return json_out('deps', plan.cfg.findings, {
            'step': sid, 'upstream': [step_json(plan, s) for s in plan.plan_order(up)],
            'downstream': [step_json(plan, s) for s in plan.plan_order(down)]}, EXIT_OK)
    print('upstream (must be done first):')
    for s in up:
        print(f'  {s:12} {plan.status(s):11} {plan.title(s)}')
    print('downstream (depend on it):')
    for s in down:
        print(f'  {s:12} {plan.status(s):11} {plan.title(s)}')
    return EXIT_OK


def cmd_log(plan, args):
    """The commits of run N (--run N: README, the commits of a run), of a range (--range A..B: what B reaches and A
    does not, as git log A..B) or of the plan (every commit from the earliest one a step names to the integration
    branch's tip), parents before children, each with its steps: its trailer's values, else the steps that record
    it, else none."""
    if args.run is not None:
        run_or_fail(plan, args.run, f'log --run {args.run}')
    elif args.range is not None:
        a, b = range_or_fail('log --range', args.range)
    git = plan.repo()
    if args.run is not None:
        commits = run_commits(plan, git, args.run)[0]
    elif args.range is not None:
        got = git.resolve([a, b])
        missing = [r for r in (a, b) if not got[r]]
        if missing:
            raise Fatal(EXIT_USAGE, f'log --range {args.range}: ' + '; '.join(f'{r} {git.no_commit(r)}'
                                                                              for r in missing))
        commits = git.log([got[b]], [got[a]])
    else:
        commits = step_commit_range(plan, git, to_tip=True)[0]
    rows, known = commit_steps(plan, commits), plan.all_ids()
    if args.json:
        return json_out('log', plan.cfg.findings, {'run': args.run, 'range': args.range, 'commits': [
            commit_json(c, steps, known) for c, steps in rows]}, EXIT_OK)
    bare = [c.sha for c, steps in rows if not steps] if git.plan_rel else []
    only = {sha for sha, ch in git.changes(bare).items() if git.plan_only(ch)} if bare else set()
    vias = {'trailer': 0, 'recorded': 0, '': 0, 'plan': 0}
    for c, steps in rows:
        vias[steps[0][1] if steps else 'plan' if c.sha in only else ''] += 1
        print(commit_line(c, steps, known, c.sha in only))
    if not args.quiet:
        print(f'{len(rows)} commit{"" if len(rows) == 1 else "s"}: {vias["trailer"]} with a trailer, '
              f'{vias["recorded"]} by a recorded commit, {vias[""]} naming no step' +
              (f', {vias["plan"]} plan only' if vias['plan'] else ''))
    return EXIT_OK


def range_or_fail(what, rng):
    """(A, B) of a range A..B given on the command line; Fatal (exit 2) when it is not two revisions."""
    a, sep, b = rng.partition('..')
    if not sep or b.startswith('.') or not REVISION.fullmatch(a) or not REVISION.fullmatch(b):
        raise Fatal(EXIT_USAGE, f'{what} {rng}: give two revisions as A..B, such as main~5..main')
    return a, b


def commit_json(c, steps, known):
    """A commit in log's and verify's JSON."""
    return {'sha': c.sha, 'parents': list(c.parents), 'author_date': c.author_date, 'commit_date': c.commit_date,
            'subject': c.subject, 'steps': [{'id': s, 'via': via, 'known': s in known} for s, via in steps]}


def commit_line(c, steps, known, plan_only=False):
    """A commit in log's and verify's text: the short sha, the commit date, its steps (or 'no step'; 'plan only' for
    a commit that names no step and changes only the plan's own files), the subject."""
    names = ', '.join(s if s in known else f'{s} (not in the plan)' for s, _ in steps)
    via = steps[0][1] if steps else ''
    label = names + (' (recorded)' if via == 'recorded' else '') if steps else 'plan only' if plan_only else \
        'no step'
    return f'{c.sha[:7]}  {c.commit_date[:10]} {c.commit_date[11:16]}  {label}  {c.subject}'


def cmd_verify(plan, args):
    """The git checks (the section "verify" above; README: verify) of one step's commit (its recorded commit, or
    --sha), of the commits of run N, or of a range A..B, with every finding but V-LEFTOVER (and a waiting dependency)
    an error. A pure read; --record adds one verify event to events.jsonl with the summary."""
    named = [x for x in (args.step, args.run, args.range) if x is not None]
    if len(named) != 1:
        raise Fatal(EXIT_USAGE, 'verify: name a step, or --run N, or --range A..B')
    if args.sha is not None and (args.step is None or not SHA_ARG.fullmatch(args.sha)):
        raise Fatal(EXIT_USAGE, f'verify --sha {args.sha}: give a step and a commit sha (7 to 64 hex digits, lower '
                                f'case)')
    if args.step is not None and args.step not in plan.all_ids():
        raise Fatal(EXIT_USAGE, f'verify {args.step}: no step file and no {plan.cfg.files["done"]} entry for it')
    if args.run is not None:
        run_or_fail(plan, args.run, f'verify --run {args.run}')
    if args.range is not None:
        a, b = range_or_fail('verify --range', args.range)
    by = cli_text(args.by, '--by') or ''
    git = plan.repo()
    left = background(git.leftovers) if args.range is None else None      # git status meanwhile (a range: none)
    early_revs = [args.sha] if args.sha else []
    if args.range is not None:
        early_revs += [a, b]
    sids = [args.step] if args.step is not None else plan.runs[args.run].get('steps', []) if args.run is not None \
        else []
    ck = Checks(plan, git, early_revs + plan_revs(plan, [s for s in sids if isinstance(s, str)]))
    known, branch = plan.all_ids(), plan.cfg.project['branch'] or 'HEAD'
    early, steady, sha = [], set(), None
    if args.run is not None:
        what = f'--run {args.run}'
        commits = run_commits(plan, git, args.run, ck.walk())[0]
        target = [s for s in plan.runs[args.run].get('steps', []) if s in known]
    elif args.range is not None:
        what = f'--range {args.range}'
        got = ck.resolve([a, b])
        missing = [r for r in (a, b) if not got[r]]
        if missing:
            raise Fatal(EXIT_USAGE, f'verify --range {args.range}: ' + '; '.join(f'{r} {git.no_commit(r)}'
                                                                                 for r in missing))
        commits, target = git.log([got[b]], [got[a]]), None
    else:
        what, target = args.step, [args.step]
        rev = args.sha or recorded_commit(plan, args.step)
        sha = ck.resolve([rev])[rev] if rev else None
        if args.sha:                   # the commit to check as this step's, as done would
            steady.add(args.step)
            if not sha:
                early.append(error('V-SHA', step_where(plan, args.step), f'{rev} {git.no_commit(rev)}', args.step))
        commits = git.log([sha], walk=False) if sha else []
    rows = commit_steps(plan, commits)
    if args.step is not None:
        given = 'given' if args.sha else 'recorded'
        rows = [(c, steps if any(s == args.step for s, _ in steps) else steps + [(args.step, given)])
                for c, steps in rows]
    merges = [(c, any(s in known for s, _ in steps)) for c, steps in rows if len(c.parents) > 1]
    changes = git.changes([c.sha for c in commits], {c.sha: c.parents[0] for c, named in merges if named})
    own = git.own_changes([c.sha for c, named in merges if not named])
    counts = dict.fromkeys(('commits', 'scope_checked', 'scope_not_recorded', 'no_step', 'plan_only'), 0)
    counts['commits'] = len(rows)
    listed, off_branch = [], set()
    for c, steps in rows:
        cf, where = [], commit_where(c.sha)
        if not ck.on_branch(c.sha):
            off_branch.add(c.sha)
            cf.append(error('V-ANCESTOR', where, f'the integration branch ({branch}) does not reach it'))
        ids = [s for s, _ in steps if s in known]
        cf += [error('V-TRAILER', where, f'names {s}, which is not in the plan') for s, _ in steps if s not in known]
        if not ids:
            scope = 'merge' if len(c.parents) > 1 else 'no step'
            if scope == 'merge':       # a merge that names no step: only a change of its own is reported
                cf += ck.merge_scope(c.sha, own.get(c.sha, []))
            elif not steps and git.plan_only(changes.get(c.sha, [])):
                scope = 'plan only'    # the plan's own files only (start, done, a snapshot): no V-ORPHAN
                counts['plan_only'] += 1
            else:                      # its trailer names only ids the plan does not have: V-TRAILER says so
                counts['no_step'] += 1
                if not steps:
                    cf.append(error('V-ORPHAN', where, 'names no step: no trailer, and no step records it'))
                cf += ck.scope(c.sha, [], changes.get(c.sha, []))[1]       # protected paths, always
        else:
            recorded, found = ck.scope(c.sha, ids, changes.get(c.sha, []))
            cf += found
            scope = 'checked' if recorded else 'not recorded'
            counts['scope_checked' if recorded else 'scope_not_recorded'] += 1
        listed.append((c, steps, scope, cf))
    if target is None:
        target = plan.plan_order({s for _, steps in rows for s, _ in steps if s in known})
        ck.resolve(plan_revs(plan, target))        # one call for every commit the checks below ask for
    carried = {}
    for c, _ in rows:
        for s in c.trailers:
            carried.setdefault(s, []).append(c.sha)
    late = list(early)
    forced = {e.get('step') for e in plan.events() if e.get('event') == 'force' and e.get('sha') == 'none'} \
        if args.run is not None else set()
    for sid in target:
        where, st = step_where(plan, sid), plan.status(sid)
        rev = args.sha if sid in steady else recorded_commit(plan, sid)
        full = (ck.resolve([rev])[rev] if rev else None) if sid not in steady else sha
        if rev and not full and sid not in steady:
            late.append(error('V-SHA', where, f'{sid} records {rev}, which {git.no_commit(rev)}', sid))
        elif args.run is not None and st == 'done' and not rev and sid in plan.steps and not carried.get(sid) and \
                plan.steps[sid].get('kind') not in plan.cfg.steps['close_without_commit'] and sid not in forced:
            c = plan.steps[sid].get('commit')
            late.append(error('V-ORPHAN', where, f'{sid} is done in the plan, but no commit names it: it records '
                                                 f'{json.dumps(c) if isinstance(c, str) and c else "no commit"}, no '
                                                 f'commit of the run carries its trailer, and its kind does not close '
                                                 f'without a commit', sid))
        elif full and not ck.on_branch(full) and full not in off_branch:
            off_branch.add(full)
            late.append(error('V-ANCESTOR', where, f'{sid} records {rev}, which the integration branch ({branch}) does '
                                                   f'not reach', sid))
        if full and sid not in ck.trailers_of(full) and (sid in ck.by_tool or sid in steady):
            late.append(error('V-TRAILER', commit_where(full), f'is the commit of {sid} but carries no '
                                                                f'"{plan.cfg.git["trailer"]}: {sid}" trailer', sid))
        if st == 'done' or sid in steady:
            late += dep_findings(plan, sid, full or '', where, ck)
        if args.step is None and st in WORK_STATUS and carried.get(sid):
            n = len(carried[sid])
            late.append(error('V-ORPHAN', where, f'{sid} is {st} in the plan, but '
                                                 f'{"1 commit carries" if n == 1 else f"{n} commits carry"} its '
                                                 f'trailer: {", ".join(x[:7] for x in carried[sid])}', sid))
    if args.range is None:
        late += ck.leftovers(target, left.result())
    findings = [f for _, _, _, cf in listed for f in cf] + late
    errors = sum(f.severity == 'error' for f in findings)
    code = EXIT_FINDINGS if errors else EXIT_OK
    warns = len(findings) - errors
    summary = (f'{what}: {counts["commits"]} commit{"s" if counts["commits"] != 1 else ""}: '
               f'{counts["scope_checked"]} scope checked, {counts["scope_not_recorded"]} scope not recorded, '
               f'{counts["no_step"]} naming no step' +
               (f', {counts["plan_only"]} plan only' if counts['plan_only'] else '') +
               f'; {errors} error{"s"[:errors != 1]}, {warns} warning{"s"[:warns != 1]}')
    if args.record:
        last = sha or (commits[-1].sha if commits else '')
        append_events(plan, [event('verify', args.step or '', last, by, summary)])
    if args.json:
        return json_out('verify', plan.cfg.findings + findings, {
            'step': args.step, 'sha': sha, 'run': args.run, 'range': args.range,
            'commits': [dict(commit_json(c, steps, known), scope=scope) for c, steps, scope, _ in listed],
            'counts': counts}, code)
    for c, steps, scope, cf in listed:
        print(commit_line(c, steps, known, scope == 'plan only') +
              ('  (scope not recorded)' if scope == 'not recorded' else ''))
        for f in cf:
            print(f.line())
    for f in late:
        print(f.line())
    if not args.quiet:
        print(f'verify {summary}')
    return code


def cmd_run(plan, args):
    """A run's steps in its order, with kind, status, hours, title and the fields [fields] shows in runs; below each
    step that is not done or dropped its blockers, notes and gates; the hours, the review lenses, the look
    checkpoint. --json is a run script's input: each step also with its commit (a script that resumes the run builds
    on the done ones), ready, blockers, notes and gates."""
    r = run_or_fail(plan, args.n, f'run {args.n}')
    shown = [f for f, spec in plan.cfg.fields.items() if spec['run']]
    rows, lo, hi, known = [], 0.0, 0.0, False
    for s in r.get('steps', []):
        e = plan.entry(s)
        h = hours_pair(e) or (('?', '?') if e.get('hours') else (0, 0))
        if h[0] != '?':
            lo, hi = lo + h[0], hi + h[1]
        known = known or hours_pair(e) is not None
        rows.append((s, e, h, not e or plan.status(s) in CLOSED))
    if args.json:
        return json_out('run', plan.cfg.findings, {
            'run': {'id': args.n, 'stage': r.get('stage'), 'title': r.get('title'), 'review': r.get('review', []),
                    'look': r.get('look')},
            'steps': [dict(step_json(plan, s), commit=e.get('commit') or None, fields={f: e.get(f) for f in shown},
                           ready=plan.status(s) == 'open' and not plan.blockers(s), **readiness_json(plan, s, closed))
                      for s, e, h, closed in rows],
            'hours': [lo, hi] if known else None}, EXIT_OK)
    print(f'Run {args.n} ({r.get("stage")}): {r.get("title")}')
    for s, e, h, closed in rows:
        extra = ''.join(f'  {f}: {e[f]}' for f in shown if e.get(f) and e.get(f) != 'none')
        print(f'  {s:12} {plan.status(s):11} {str(e.get("kind", "")):9} {h[0]}-{h[1]} h  {e.get("title", "")}{extra}')
        if not closed:
            for x in readiness_lines(plan, s, 15):
                print(x)
    print(f'  hours {lo:g}-{hi:g}')
    for i, lens in enumerate(r.get('review', []), 1):
        print(f'  review lens {i}: {lens}')
    if r.get('look'):
        print(f'  look checkpoint: {r["look"]}')
    return EXIT_OK


# ---------------------------------------------------------------- the graph, on demand
#
# Nothing is stored: graph derives the typed graph from the plan on every call. Nodes have the types of GRAPH_TYPES and
# ids '<type>:<the plan's id>' (step:T-1, decision:D2, external:parts, glob:src/**, test:LampTests, section:S-3), so
# ids of different kinds never clash; an edge only joins two nodes.

GRAPH_TYPES = ('step', 'decision', 'external', 'glob', 'test', 'section')
GRAPH_EDGES = ('depends_on', 'replaced_by', 'decisions', 'mentions', 'needs', 'gates', 'may_change', 'tests')
MERMAID_STATUS = {'done': 'done', 'in_progress': 'prog', 'waits': 'wait', 'dropped': 'drop'}     # else 'open'
MERMAID_CLASSES = (
    ('done', 'fill:#e6e6e6,stroke:#999,color:#555'), ('prog', 'fill:#dbeafe,stroke:#1d4ed8'),
    ('wait', 'fill:#fde68a,stroke:#b45309'), ('drop', 'fill:#f3f4f6,stroke:#9ca3af,stroke-dasharray:3 3'),
    ('open', 'fill:#fff,stroke:#333'), ('ext', 'fill:#fff3cd,stroke:#b58900'), ('gate', 'fill:#ede9fe,stroke:#6d28d9'))


def section_node(sec, n):
    """The graph id of number n of a [[sections]] entry: section:<prefix><n>, or section:<id>-<n> without a prefix."""
    return f'section:{sec["prefix"]}{n}' if sec['prefix'] else f'section:{sec["id"]}-{n}'


def plan_graph(plan):
    """The typed graph: (nodes, edges). nodes: {id: node} in output order: the steps (step files and done entries) in
    plan order, then the decisions, externals, file globs (the may_change entries), tests and sections, each in natural
    id order. A node is {"id", "type", ...}: a step adds title, stage, run, kind, status, hours; a decision value,
    status, meaning; an external title, kind, status, mode; a section section, number, title. edges: sorted (from,
    to, type) triples; type is the field that makes the edge (GRAPH_EDGES, then the project fields with a ref, then
    superseded_by from a replaced decision to its successor); mentions: a decision a step's texts mention. A
    reference to something that is no node (an unknown id, a need without an external) gives no edge: check reports
    it."""
    cfg, nodes = plan.cfg, {}

    def add(node_type, name, **info):
        key = f'{node_type}:{name}'
        nodes.setdefault(key, dict(id=key, type=node_type, **info))

    steps = plan.ordered_step_ids()
    for sid in steps:
        info = step_json(plan, sid)
        del info['id']
        add('step', sid, **info)
    for did in sorted(plan.decisions, key=natural_key):
        d = plan.decisions[did]
        add('decision', did, value=d.get('value'), status=d.get('status'), meaning=d.get('meaning'))
    for xid in sorted(plan.externals, key=natural_key):
        x = plan.externals[xid]
        add('external', xid, title=x.get('title'), kind=x.get('kind'), status=x.get('status'),
            mode=x.get('mode', 'start'))
    for field, kind in (('may_change', 'glob'), ('tests', 'test')):
        for name in sorted({v for s in steps for v in str_list(plan.entry(s), field)}, key=natural_key):
            add(kind, name)
    for sec in cfg.sections:
        texts = plan.sections.get(sec['id'], {})
        for n in sorted(texts, key=natural_key):
            nodes.setdefault(section_node(sec, n), {'id': section_node(sec, n), 'type': 'section',
                                                    'section': sec['id'], 'number': n,
                                                    'title': texts[n].split('\n')[0].lstrip('#').strip()})
    edges = set()

    def link(frm, to, kind):
        if frm in nodes and to in nodes:
            edges.add((frm, to, kind))

    def decision(x):
        return 'decision:' + plan.aliases.get(x, x) if x not in plan.bad_names else ''

    refs = [(f, spec['ref']) for f, spec in cfg.fields.items() if spec['ref']]
    for sid in steps:
        e, me = plan.entry(sid), 'step:' + sid
        for d in str_list(e, 'depends_on'):
            link(me, 'step:' + d, 'depends_on')
        if isinstance(e.get('replaced_by'), str):
            link(me, 'step:' + e['replaced_by'], 'replaced_by')
        for x in str_list(e, 'decisions'):
            link(me, decision(x), 'decisions')
        if sid in plan.steps:
            for did in plan.mentioned(e):
                link(me, 'decision:' + did, 'mentions')
        for field in ('needs', 'gates'):
            for name in str_list(e, field) + str_list(plan.stage_of(sid), field):
                link(me, 'external:' + name, field)
        for g in str_list(e, 'may_change'):
            link(me, 'glob:' + g, 'may_change')
        for t in str_list(e, 'tests'):
            link(me, 'test:' + t, 'tests')
        for field, ref in refs:
            v = e.get(field)
            for x in (v if isinstance(v, list) else [] if v is None else [v]):
                if ref == 'step' and isinstance(x, str):
                    link(me, 'step:' + x, field)
                elif ref == 'decision' and isinstance(x, str):
                    link(me, decision(x), field)
                elif ref not in ('step', 'decision') and isinstance(x, (int, str)) and not isinstance(x, bool):
                    link(me, section_node(cfg.section(ref), x), field)
    for did, d in plan.decisions.items():
        if isinstance(d.get('superseded_by'), str):
            link('decision:' + did, 'decision:' + d['superseded_by'], 'superseded_by')
    rank = {k: i for i, k in enumerate(nodes)}
    kinds = {k: i for i, k in enumerate(GRAPH_EDGES + tuple(f for f, _ in refs) + ('superseded_by',))}
    return nodes, sorted(edges, key=lambda x: (rank[x[0]], kinds[x[2]], rank[x[1]]))


def graph_text(nodes, edges):
    """graph's text: each node with its label, and below it the edges that start at it; then the counts."""
    out_edges = {}
    for frm, to, kind in edges:
        out_edges.setdefault(frm, []).append(f'    {kind} {to}')
    lines = []
    for key, n in nodes.items():
        label = {'step': lambda: f'{n["status"]}  run {n["run"]}  {n["title"]}',
                 'decision': lambda: f'= {n["value"]} ({n["status"]})',
                 'external': lambda: f'{n["status"]} ({n["mode"]})  {n["title"]}',
                 'section': lambda: n['title']}.get(n['type'], lambda: '')()
        lines.append(f'{key}  {label}'.rstrip())
        lines += out_edges.get(key, [])
    count = {t: 0 for t in GRAPH_TYPES}
    for n in nodes.values():
        count[n['type']] += 1
    lines.append(f'{len(nodes)} nodes ({", ".join(f"{c} {t}" + "s" * (c != 1) for t, c in count.items())}), '
                 f'{len(edges)} edges')
    return lines


def graph_mermaid(plan):
    """graph --mermaid: Markdown with one Mermaid flowchart per stage that has a step that is not done or dropped
    (stages in plan order): those steps and the steps they depend on, with their status as a class, an arrow from each
    dependency, and the registered externals that still block them (dashed) or are still pending as their gates
    (dotted, „gate“), as readiness finds them."""
    name = plan.cfg.project['name']
    md = [f'# Plan graph{": " + name if name else ""}', '', 'Order: ' + ' → '.join(plan.order), '']
    mids = {}

    def mid(key):
        """A Mermaid node id for a graph id: letters, digits and _ only, unique."""
        if key not in mids:
            base = re.sub(r'[^A-Za-z0-9]', '_', key.replace(':', '_', 1))
            m, n = base, 1
            while m in mids.values():
                n += 1
                m = f'{base}_{n}'
            mids[key] = m
        return mids[key]

    def label(text):
        return str(text)[:48].replace('"', "'").replace('\n', ' ')

    for st in sorted(plan.stages, key=lambda s: (plan.stage_rank(s), natural_key(s))):
        ids = [s for s in plan.ordered_step_ids() if plan.entry(s).get('stage') == st]
        active = [s for s in ids if plan.status(s) not in CLOSED]
        if not active:
            continue
        deps = {s: [d for d in str_list(plan.entry(s), 'depends_on') if d in plan.all_ids()] for s in active}
        shown = plan.plan_order(set(active) | {d for ds in deps.values() for d in ds})
        lines, links, seen = [], [], set()
        for s in shown:
            cls = MERMAID_STATUS.get(plan.status(s), 'open')
            lines.append(f'  {mid("step:" + s)}["{label(f"{s} {plan.title(s)}")}"]:::{cls}')
        for s in active:
            for d in deps[s]:
                links.append(f'  {mid("step:" + d)} --> {mid("step:" + s)}')
            r = plan.readiness(s)
            for b in r.blockers + r.gates:     # what still blocks the step or is pending for it
                if b.kind not in ('external', 'gate') or b.id not in plan.externals:
                    continue
                key = 'external:' + b.id
                if key not in seen:
                    seen.add(key)
                    status = plan.externals[b.id].get('status')
                    lines.append(f'  {mid(key)}{{{{"{label(f"{b.id} ({status})")}"}}}}:::'
                                 f'{"gate" if b.kind == "gate" else "ext"}')
                links.append(f'  {mid(key)} {"-. gate .->" if b.kind == "gate" else "-.->"} {mid("step:" + s)}')
        md += [f'## {st}: {plan.stages[st].get("title", "")}', '', '```mermaid', 'flowchart LR'] + lines + links
        md += [f'  classDef {c} {style};' for c, style in MERMAID_CLASSES] + ['```', '']
    return '\n'.join(md)


def cmd_graph(plan, args):
    """The typed graph on stdout: text (nodes with their edges), --json (the envelope with nodes and edges) or
    --mermaid (one flowchart per stage). With --out DIR it writes DIR/graph.json (what --json prints) and DIR/graph.md
    (what --mermaid prints) instead and says so; without --out it writes nothing."""
    if args.mermaid and not args.out and not args.json:
        print(graph_mermaid(plan))     # the flowcharts need no typed graph
        return EXIT_OK
    nodes, edges = plan_graph(plan)
    data = {'nodes': list(nodes.values()), 'edges': [{'from': f, 'to': t, 'type': k} for f, t, k in edges]}
    if args.out:
        os.makedirs(args.out, exist_ok=True)
        write_text_atomic(os.path.join(args.out, 'graph.json'), json_text('graph', plan.cfg.findings, data, EXIT_OK))
        write_text_atomic(os.path.join(args.out, 'graph.md'), graph_mermaid(plan) + '\n')
        if not args.json:
            if not args.quiet:
                print(f'wrote {os.path.join(args.out, "graph.json")} ({len(nodes)} nodes, {len(edges)} edges) and '
                      f'{os.path.join(args.out, "graph.md")}')
            return EXIT_OK
    if args.json:
        return json_out('graph', plan.cfg.findings, data, EXIT_OK)
    print(graph_mermaid(plan) if args.mermaid else '\n'.join(graph_text(nodes, edges)))
    return EXIT_OK


# ---------------------------------------------------------------- times: actual against estimate, the remaining time
#
# A done step's actual minutes come from events.jsonl, from the first start event of its last round of work (a round
# ends with a done event) to its last done event, less the minutes it waited in that round (each wait event to the
# resume event after it); or from git, from the commit before its recorded commit (the commit's first parent) to that
# commit, by author date: such a gap includes any waiting before the step began, and the output says so. When the
# commit before names no step of the step's run (the first step of a run: the commit before ends the run before),
# the gap includes the wait between the runs: the step keeps its minutes but is marked, and left out of the kinds'
# reference, the run's span and status's actual time. Minutes count as a clock shows them, each time cut to its
# minute (09:58:40 to 10:01:05 is 3 minutes), so the minutes of consecutive steps add up to their span. A step's
# ratio is its actual minutes against its estimate, the midpoint of hours [low, high] in minutes. A kind's reference
# is the ratios of its done steps (not a time of 0 minutes, which is under a minute: no measure): their median
# (statistics.median: the middle one, or the mean of the two middle ones) and their range (the lowest and the
# highest). An open step's remaining time is its kind's median ratio times the midpoint of its hours, its range the
# kind's lowest and highest ratio times that midpoint; a kind without a ratio has no reference. A gap between two runs
# is known only when the later run's start comes from a start event. Text and JSON carry the same numbers: ratios and
# hours rounded to 2 decimals (Python's round: half to even), minutes whole.

TIME_SOURCES = ('events', 'git')


class Timing(NamedTuple):
    """A done step's actual time: start and end (aware datetimes), minutes (clock_minutes, less the minutes waited)
    and source ('events' or 'git'); without a time, minutes is None and note says why (with a time: what it leaves
    out, or that it includes the wait between runs). between: by git, the commit before names no step of the step's
    run, so the time includes the wait between the runs (left out of the reference and the span)."""
    start: object
    end: object
    minutes: object
    source: str
    note: str
    between: bool = False


def parse_time(v):
    """An ISO 8601 time with an offset (an event's ts, git's %aI) as an aware datetime, else None."""
    try:
        t = datetime.datetime.fromisoformat(v) if isinstance(v, str) else None
    except ValueError:
        return None
    return t if t is not None and t.tzinfo is not None else None


def clock_minutes(a, b):
    """The minutes from a to b as a clock shows them: each time cut to its minute (09:58:40 to 10:01:05 is 3)."""
    return round((b.replace(second=0, microsecond=0) - a.replace(second=0, microsecond=0)).total_seconds() / 60)


def rounded(x):
    return None if x is None else round(x, 2)


def num(x):
    """A number as the text shows it: rounded to 2 decimals, without trailing zeros (0.5, 12, 0.33)."""
    return f'{round(x, 2):.2f}'.rstrip('0').rstrip('.')


def estimate_of(e):
    """A step's hours as (low, high) when both are finite, 0 <= low <= high and high > 0; else None."""
    h = hours_pair(e)
    if h is None or not all(math.isfinite(x) for x in h) or not 0 <= h[0] <= h[1] or h[1] <= 0:
        return None
    return float(h[0]), float(h[1])


def kind_of(e):
    k = e.get('kind')
    return k if isinstance(k, str) and k else None


def event_rounds(plan):
    """{step: (start or None, end, waited, rounds)} from events.jsonl, in the file's order: each step's last done
    event, the first start event after the done event before it (its last round of work), the minutes it waited in
    that round (from each wait event after the start to the resume event after it, or to the done event; clock
    minutes), and how many rounds of work it had (its done events). An event whose ts does not read is left out."""
    out, started, waits, rounds = {}, {}, {}, {}
    for e in plan.events():
        sid, t = e.get('step'), parse_time(e.get('ts'))
        if not isinstance(sid, str) or not sid or t is None:
            continue
        kind = e.get('event')
        if kind == 'start':
            started.setdefault(sid, t)
        elif kind == 'wait' and sid in started:
            waits.setdefault(sid, []).append([t, None])
        elif kind == 'resume' and waits.get(sid) and waits[sid][-1][1] is None:
            waits[sid][-1][1] = t
        elif kind == 'done':
            rounds[sid] = rounds.get(sid, 0) + 1
            waited = sum(max(0, clock_minutes(w, r or t)) for w, r in waits.pop(sid, []))
            out[sid] = (started.pop(sid, None), t, waited, rounds[sid])
    return out


def step_runs(plan):
    """{step: run id} from the [[run]] tables in plan order (a step listed twice: its first run)."""
    out = {}
    for r in plan.runs_in_order():
        for s in r.get('steps', []):
            if isinstance(s, str):
                out.setdefault(s, r['id'])
    return out


def git_gaps(plan, sids):
    """{step: Timing} from git for the steps sids: from the commit before its recorded commit (the first parent) to
    that commit, by author date, in three git calls (one cat-file, two git log --no-walk). No time when the step
    records no commit, the commit is not in the repository or is a root commit, another step records it too, or it is
    older than the commit before it. A step of a run whose commit before names no step of that run (by trailer or
    recorded commit) is marked between: its time includes the wait between the runs. When the plan folder lies in the
    project repository, a commit that names no step and changes only the plan's own files is no work: the commit
    before is the first one before it that is not such a commit (plan_before)."""
    rec = {s: recorded_commit(plan, s) for s in sids}
    out = {s: Timing(None, None, None, 'git', 'it records no commit') for s, c in rec.items() if not c}
    rec = {s: c for s, c in rec.items() if c}
    if not rec:
        return out
    git = plan.repo()
    full = git.resolve(list(dict.fromkeys(rec.values())))
    shas = [x for x in dict.fromkeys(full.values()) if x]
    commits = {c.sha: c for c in git.log(shas, walk=False)} if shas else {}
    before = list(dict.fromkeys(c.parents[0] for c in commits.values() if c.parents and c.parents[0] not in commits))
    commits.update((c.sha, c) for c in (git.log(before, walk=False) if before else []))
    prev = plan_before(plan, git, commits, shas)
    sharing = recorded_steps(plan, shas)
    parents = recorded_steps(plan, [x for x in prev.values() if x])
    run_of = step_runs(plan)
    for s, c in rec.items():
        sha = full.get(c)
        commit = commits.get(sha)
        if commit is None:
            out[s] = Timing(None, None, None, 'git', f'its commit {c} ' + (
                'is ambiguous (it starts more than one commit)' if c in git.ambiguous else 'is not in the repository'))
            continue
        others = [x for x in sharing.get(sha, []) if x != s]
        parent = commits.get(prev.get(sha)) if prev.get(sha) else None
        start, end = (parse_time(parent.author_date) if parent else None), parse_time(commit.author_date)
        if others:
            note = f'it shares its commit {sha[:7]} with {and_list(others)}'
        elif parent is None:
            note = f'its commit {sha[:7]} has no commit before it'
        elif start is None or end is None or end < start:
            note = f'its commit {sha[:7]} is older than the commit before it'
        else:
            run = run_of.get(s)
            named = {*parent.trailers, *parents.get(parent.sha, ())}
            between = run is not None and not any(run_of.get(x) == run for x in named)
            out[s] = Timing(start, end, clock_minutes(start, end), 'git', (
                f'the commit before it, {parent.sha[:7]}, names no step of run {run}: the time includes the wait '
                f'before the run, so it is not in the reference or the span') if between else '', between)
            continue
        out[s] = Timing(None, None, None, 'git', note)
    return out


def plan_before(plan, git, commits, shas, limit=50):
    """{sha: the sha of the commit before it} for the commits shas (in commits, {sha: Commit}, which this fills with
    the commits it reads): the first parent, and while that names no step (no trailer, no step records it) and
    changes only the plan's own files (Git.plan_only: the plan folder lies in the project repository), its first
    parent in turn, at most limit times; None for a root commit."""
    prev = {sha: (commits[sha].parents[0] if commits[sha].parents else None) for sha in shas if sha in commits}
    todo = dict(prev) if git.plan_rel else {}
    for _ in range(limit):
        todo = {sha: p for sha, p in todo.items() if p}
        if not todo:
            break
        need = [p for p in dict.fromkeys(todo.values()) if p not in commits]
        commits.update((c.sha, c) for c in (git.log(need, walk=False) if need else []))
        bare = [p for p in dict.fromkeys(todo.values()) if p in commits and not commits[p].trailers]
        named = recorded_steps(plan, bare)
        bare = [p for p in bare if not named.get(p)]
        changes = git.changes(bare) if bare else {}
        skip = {p for p in bare if git.plan_only(changes.get(p, []))}
        todo = {sha: p for sha, p in todo.items() if p in skip}
        for sha, p in todo.items():
            nxt = commits[p].parents[0] if commits[p].parents else None
            prev[sha] = todo[sha] = nxt
    need = [p for p in dict.fromkeys(prev.values()) if p and p not in commits]
    commits.update((c.sha, c) for c in (git.log(need, walk=False) if need else []))
    return prev


def step_timings(plan, sids, source=None):
    """{step: Timing} of the done steps sids: source 'events' or 'git' only, else (None) events when the step has a
    round with a start, else git (which is read only when a step needs it)."""
    rounds = event_rounds(plan) if source != 'git' else {}
    out, need = {}, []
    for s in sids:
        start, end, waited, n = rounds.get(s, (None, None, 0, 0))
        if start is not None and end >= start:
            notes = ([f'{waited} min of waiting left out (wait to resume)'] if waited else []) + \
                ([f'the last of {n} rounds of work'] if n > 1 else [])
            out[s] = Timing(start, end, max(0, clock_minutes(start, end) - waited), 'events', '; '.join(notes))
        elif source == 'events':
            out[s] = Timing(None, None, None, 'events', 'no done event' if end is None else 'no start event before '
                                                                                            'its done event'
                            if start is None else 'its start event is later than its done event')
        else:
            need.append(s)
    out.update(git_gaps(plan, need))
    return out


def kind_stats(rows):
    """[(kind, [ratios])] -> {kind: (n, median, lowest, highest)}; a kind without a ratio: (0, None, None, None)."""
    out = {}
    for kind, ratios in rows:
        out[kind] = (len(ratios), statistics.median(ratios), min(ratios), max(ratios)) if ratios else \
            (0, None, None, None)
    return out


def kind_order(plan, kinds):
    """Kinds in [steps] kinds order, then the others in natural order, a step without a kind (None) last."""
    listed = list(plan.cfg.steps['kinds'])
    return sorted(set(kinds), key=lambda k: (k is None, listed.index(k) if k in listed else len(listed),
                                             natural_key(k or '')))


def times_data(plan, source=None, run=None):
    """The data of times (README: times): steps (the done steps, in plan order, with their Timing, estimate and
    ratio), runs (each run's span), gaps (between runs that have a span), kinds (the ratios of the steps shown, by
    kind; without run also the kinds of the open steps, which may have no reference) and remaining (the open steps by
    run: the plan-wide kinds' median ratios times their estimates, with the range). run: only run N's steps, span,
    kinds and open steps (no gaps)."""
    order = plan.ordered_step_ids()
    run_of = step_runs(plan)
    known = plan.all_ids()
    done = [s for s in order if s in known and plan.status(s) == 'done']
    timing = step_timings(plan, done, source)
    rows = {}
    for s in done:
        e, t = plan.entry(s), timing[s]
        est = estimate_of(e)
        ratio = t.minutes / ((est[0] + est[1]) * 30) if est and t.minutes is not None else None
        note = t.note
        if ratio is not None and t.minutes == 0:          # no measure: left out of the reference and status's actual
            note = '; '.join(x for x in (note, 'under a minute: not in the reference') if x)
        rows[s] = {'id': s, 'run': run_of.get(s), 'kind': kind_of(e), 'status': 'done',
                   'hours': list(est) if est else None,
                   'start': t.start.isoformat() if t.start else None, 'end': t.end.isoformat() if t.end else None,
                   'minutes': t.minutes, 'source': t.source if t.minutes is not None else None,
                   'includes_waiting': t.minutes is not None and t.source == 'git',
                   'between_runs': t.minutes is not None and t.between, 'ratio': ratio, 'note': note}

    def counts(s):                     # a ratio the reference takes: not between runs, not under a minute
        return rows[s]['ratio'] is not None and not rows[s]['between_runs'] and rows[s]['minutes'] > 0

    ref_rows = {}
    for s in done:
        if counts(s):
            ref_rows.setdefault(rows[s]['kind'], []).append(rows[s]['ratio'])
    reference = kind_stats(ref_rows.items())
    shown = [s for s in done if run is None or run_of.get(s) == run]
    runs, gaps = [], []
    for r in plan.runs_in_order():
        timed = [s for s in shown if run_of.get(s) == r['id'] and rows[s]['minutes'] is not None and
                 not rows[s]['between_runs']]
        if not timed:
            continue
        first = min(timed, key=lambda s: timing[s].start)
        start, end = timing[first].start, max(timing[s].end for s in timed)
        if runs:                       # known only when the run's start is a start event, not a commit
            gaps.append({'from': runs[-1]['id'], 'to': r['id'], 'minutes': clock_minutes(runs[-1]['_end'], start)
                         if timing[first].source == 'events' else None})
        runs.append({'id': r['id'], 'start': start.isoformat(), 'end': end.isoformat(),
                     'minutes': clock_minutes(start, end), 'includes_waiting': any(rows[s]['includes_waiting']
                                                                                   for s in timed),
                     'steps': len(timed), '_end': end})
    open_ids = [s for s in order if s in known and plan.status(s) in WORK_STATUS and (run is None or
                                                                                      run_of.get(s) == run)]
    kinds_seen = [rows[s]['kind'] for s in shown] + ([kind_of(plan.entry(s)) for s in open_ids] if run is None else [])
    shown_ratios = {k: [] for k in kinds_seen}
    for s in shown:
        if counts(s):
            shown_ratios[rows[s]['kind']].append(rows[s]['ratio'])
    stats = kind_stats(shown_ratios.items())
    kinds = [{'kind': k, 'steps': stats[k][0], 'median': rounded(stats[k][1]), 'low': rounded(stats[k][2]),
              'high': rounded(stats[k][3])} for k in kind_order(plan, kinds_seen)]
    groups = [(r['id'], [s for s in open_ids if run_of.get(s) == r['id']]) for r in plan.runs_in_order()]
    remaining = {'runs': [remaining_of(plan, n, ids, reference) for n, ids in groups if ids],
                 'total': remaining_of(plan, None, open_ids, reference)}
    for r in runs:
        del r['_end']
    steps = [dict(rows[s], ratio=rounded(rows[s]['ratio'])) for s in shown]
    return {'source': source, 'run': run, 'steps': steps, 'runs': runs, 'gaps': gaps, 'kinds': kinds,
            'remaining': remaining}


def remaining_of(plan, n, ids, reference):
    """The remaining time of the open steps ids (of run n, or None for a total): their hours, the sums of median,
    lowest and highest ratio times each midpoint (in hours) over the steps whose kind has a reference, the steps
    without one by kind, and the steps without an estimate. hours is None when open steps have no estimate at all,
    and remaining None when no open step has an estimate and a reference: unknown, not 0 (0 h: no open step)."""
    hours, med, low, high, unref, no_est, known = [0.0, 0.0], 0.0, 0.0, 0.0, {}, [], 0
    for s in ids:
        e = plan.entry(s)
        est, kind = estimate_of(e), kind_of(e)
        if est is None:
            no_est.append(s)
            continue
        hours = [hours[0] + est[0], hours[1] + est[1]]
        k, m, lo, hi = reference.get(kind, (0, None, None, None))
        mid = (est[0] + est[1]) / 2
        if k:
            med, low, high, known = med + m * mid, low + lo * mid, high + hi * mid, known + 1
        else:
            unref.setdefault(kind, []).append(s)
    unknown = bool(ids) and not known
    return {'id': n, 'steps': list(ids),
            'hours': None if ids and len(no_est) == len(ids) else [rounded(hours[0]), rounded(hours[1])],
            'remaining': None if unknown else {'median': rounded(med), 'low': rounded(low), 'high': rounded(high)},
            'no_reference': [{'kind': k, 'steps': unref[k], 'hours': [
                rounded(sum(estimate_of(plan.entry(s))[0] for s in unref[k])),
                rounded(sum(estimate_of(plan.entry(s))[1] for s in unref[k]))]} for k in kind_order(plan, unref)],
            'no_estimate': no_est}


def hours_text(h):
    return f'{num(h[0])}-{num(h[1])} h' if h else 'no estimate'


def clock_text(iso, day=''):
    """'2026-03-02 09:30' of an ISO time; only '09:30' when its day is day."""
    return iso[11:16] if iso[:10] == day else f'{iso[:10]} {iso[11:16]}'


def remaining_text(r):
    """A remaining-time entry (remaining_of) as text: the open steps, their estimate, the remaining hours with their
    range (for the steps whose kind has a reference), the steps without a reference by kind, those without an
    estimate."""
    n = len(r['steps'])
    if not n:
        return 'no open step'
    line = f'{n} open step{"" if n == 1 else "s"}' + (f', {hours_text(r["hours"])} estimated' if r['hours'] else '')
    rem = r['remaining']
    if n - len(r['no_estimate']) - sum(len(x['steps']) for x in r['no_reference']):
        line += f': {num(rem["median"])} h ({num(rem["low"])}-{num(rem["high"])} h)'
    if r['no_reference']:
        line += '; no reference: ' + '; '.join(f'{x["kind"] or "no kind"} ({", ".join(x["steps"])}, '
                                               f'{hours_text(x["hours"])})' for x in r['no_reference'])
    if r['no_estimate']:
        line += f'; no estimate: {", ".join(r["no_estimate"])}'
    return line


def remaining_line(label, r):
    return f'  {label:8} {remaining_text(r)}'


def cmd_times(plan, args):
    """Actual times against estimates (the section above): per done step its minutes, estimate and ratio; per run its
    span, and the gaps between runs; --by-kind the kinds' median ratios and ranges; --remaining the open steps' time
    by run and in total. --run N: only run N. --source events or git: only that source (default: events, else git)."""
    if args.run is not None:
        run_or_fail(plan, args.run, f'times --run {args.run}')
    data = times_data(plan, args.source, args.run)
    if args.json:
        return json_out('times', plan.cfg.findings, data, EXIT_OK)
    out = []
    if not (args.by_kind or args.remaining):
        out.append(f'source: {args.source or "events, else git"}; minutes as the clock shows them; ratio: minutes '
                   f'against the midpoint of hours')
        groups = [(r, [x for x in data['steps'] if x['run'] == r['id']]) for r in plan.runs_in_order()]
        groups.append(({}, [x for x in data['steps'] if x['run'] is None]))
        spans = {r['id']: r for r in data['runs']}
        for r, rows in groups:
            if not rows:
                continue
            out.append(f'run {r["id"]}  {r.get("title") or ""}'.rstrip() if r else 'in no run')
            for x in rows:
                if x['minutes'] is None:
                    how = f'no time: {x["note"]}'
                elif x['between_runs']:
                    how = 'git (includes the wait before the run; not in the reference or the span)'
                else:
                    how = ('git (includes waiting)' if x['includes_waiting'] else x['source']) + \
                        (f' ({x["note"]})' if x['note'] else '')
                mins = f'{x["minutes"]:>5} min' if x['minutes'] is not None else '    - min'
                ratio = num(x['ratio']) if x['ratio'] is not None else '-'
                out.append(f'  {x["id"]:12} {x["kind"] or "-":10} {mins}  {hours_text(x["hours"]):>12}  '
                           f'ratio {ratio:5} {how}')
            span = spans.get(r.get('id')) if r else None
            if span:
                out.append(f'  span {span["minutes"]} min, {clock_text(span["start"])} → '
                           f'{clock_text(span["end"], span["start"][:10])}' +
                           (' (includes waiting)' if span['includes_waiting'] else ''))
        for g in data['gaps']:
            m = g['minutes']
            out.append(f'gap run {g["from"]} → run {g["to"]}: ' + (
                'unknown (by git the run starts at a commit, not at a start event)' if m is None else
                f'overlaps by {-m} min' if m < 0 else f'{m} min'))
        if not args.quiet:
            timed = [x for x in data['steps'] if x['minutes'] is not None]
            by = {s: sum(1 for x in timed if x['source'] == s) for s in TIME_SOURCES}
            n, ratios = len(data['steps']), sum(1 for x in timed if x['ratio'] is not None)
            out.append(f'{n} done step{"" if n == 1 else "s"}: {len(timed)} with a time ({by["events"]} by events, '
                       f'{by["git"]} by git), {n - len(timed)} without; {ratios} with a ratio, '
                       f'{sum(1 for x in data["steps"] if x["hours"] is None)} without an estimate')
    if args.by_kind:
        out.append('by kind: the median ratio and its range' +
                   (f' (of run {args.run}\'s done steps)' if args.run is not None else ''))
        for k in data['kinds']:
            n = k['steps']
            steps = f'{n} step' + ('' if n == 1 else 's')
            out.append(f'  {k["kind"] or "no kind":12} ' + (
                f'{steps:9} median {num(k["median"])}  range {num(k["low"])}-{num(k["high"])}' if n else
                'no reference'))
    if args.remaining:
        out.append('remaining: each open step\'s kind\'s median ratio times the midpoint of its hours (range: the '
                   'kind\'s lowest and highest ratio)' +
                   ('; the ratios of every done step of the plan, not only run ' + str(args.run) + '\'s'
                    if args.run is not None else ''))
        for r in data['remaining']['runs']:
            out.append(remaining_line(f'run {r["id"]}', r))
        out.append(remaining_line('total', data['remaining']['total']))
    print('\n'.join(out))
    return EXIT_OK


# ---------------------------------------------------------------- status: the runs, the next run, the decision queue
#
# status is what the orchestrator reads before a run: per run its steps by status, its estimate, the actual time of
# its done steps against their estimates and the remaining time of its open ones (both from times); the next run (the
# first run in plan order with a step that is open, in progress or waits; --run N names another) with its ready steps,
# its steps in progress and what holds it back (open decisions with their age, start externals not met, waiting steps,
# dependencies outside the run; a dependency inside it only orders the run), and its gates; the question queue (the
# open decisions, oldest first, with their age and the steps they hold back); the last recorded verify (events.jsonl)
# and the remaining time. decisions lists the register and the queue. Ages count in whole days from today, the date of
# the tool's clock (now(); PLAN_TEST_NOW sets it for tests).

def day_of(v):
    """A decision's date (a TOML date or ISO text such as 2026-03-01) as a date, else None."""
    if isinstance(v, datetime.datetime):
        return v.date()
    if isinstance(v, datetime.date):
        return v
    if isinstance(v, str):
        for read in (datetime.date.fromisoformat, lambda s: datetime.datetime.fromisoformat(s).date()):
            try:
                return read(v.strip())
            except ValueError:
                pass
    return None


def days_text(n):
    """An age in days as text; a date after today says so instead of a negative age."""
    if n < 0:
        return f'dated {-n} day{"" if n == -1 else "s"} ahead'
    return f'{n} day' + ('' if n == 1 else 's')


def wait_of(e):
    """A step's wait table as (on, note), each a text or None."""
    w = e.get('wait')
    w = w if isinstance(w, dict) else {}
    return tuple(w.get(k) if isinstance(w.get(k), str) and w.get(k) else None for k in ('on', 'note'))


def open_decisions(plan):
    """The decisions whose status means open, in natural id order."""
    return [d for d in sorted(plan.decisions, key=natural_key)
            if plan.cfg.meaning(plan.decisions[d].get('status')) == 'open']


def decision_holds(plan):
    """{decision id: [steps]}: the steps that are open, in progress or wait and that a decision holds back (a decision
    blocker of their readiness, or a wait on it), in plan order."""
    out = {}
    for sid in plan.ordered_step_ids():
        st = plan.status(sid)
        if st not in WORK_STATUS:
            continue
        ids = [b.id for b in plan.blockers(sid) if b.kind == 'decision']
        on = wait_of(plan.entry(sid))[0]
        if st == 'waits' and on is not None:
            ids.append(plan.aliases.get(on, on))
        for d in dict.fromkeys(ids):
            out.setdefault(d, []).append(sid)
    return out


def decision_queue(plan, today):
    """The question queue: the open decisions, oldest first (by date, then natural id order; a decision whose date does
    not read comes last), each {id, since, age, steps, topic}: since its date, age the days from it to today, steps the
    steps it holds back (decision_holds), topic its topic field."""
    holds, out = decision_holds(plan), []
    for did in open_decisions(plan):
        e = plan.decisions[did]
        day, topic = day_of(e.get('date')), e.get('topic')
        out.append({'id': did, 'since': day.isoformat() if day else None, 'age': (today - day).days if day else None,
                    'steps': holds.get(did, []), 'topic': topic if isinstance(topic, str) and topic else None})
    return sorted(out, key=lambda q: (q['since'] is None, q['since'] or '', natural_key(q['id'])))


def decision_json(plan, did):
    """A decision of the register as decisions --json gives it: its fields as the plan holds them, what its status
    means (in_force, open, replaced, not_ours; null for a status [decisions] status does not name) and who decided."""
    e = plan.decisions[did]
    return {'id': did, 'value': e.get('value'), 'status': e.get('status'), 'means': plan.cfg.meaning(e.get('status')),
            'date': e.get('date'), 'decided_by': plan.decided_by(did), 'superseded_by': e.get('superseded_by'),
            'aliases': e.get('aliases', []), 'topic': e.get('topic'), 'meaning': e.get('meaning')}


def queue_lines(queue, topics=False):
    """The question queue as text: one line per open decision (its date and age, the steps it blocks), with
    topics its topic on a line below."""
    if not queue:
        return ['open decisions: none']
    w = max(len(q['id']) for q in queue)
    out = ['open decisions, oldest first:']
    for q in queue:
        since = f'since {q["since"]} ({days_text(q["age"])})' if q['since'] else 'no date'
        out.append(f'  {q["id"]:{w}}  {since}  blocks {", ".join(q["steps"]) or "no step"}')
        if topics and q['topic']:
            out.append(f'  {"":{w}}  {" ".join(q["topic"].split())}')
    return out


def cmd_decisions(plan, args):
    """The decision register (each decision with its status, who decided, its date and value; --open: only the open
    ones) and the question queue (decision_queue)."""
    queue = decision_queue(plan, now().date())
    ids = open_decisions(plan) if args.open else sorted(plan.decisions, key=natural_key)
    if args.json:
        return json_out('decisions', plan.cfg.findings, {'open': args.open, 'decisions': [
            decision_json(plan, d) for d in ids], 'queue': queue}, EXIT_OK)
    out = []
    if not args.open:
        means = [plan.cfg.meaning(plan.decisions[d].get('status')) for d in ids]
        words = (('in_force', 'in force'), ('open', 'open'), ('replaced', 'replaced'), ('not_ours', 'not ours'),
                 (None, 'of a status the configuration does not name'))
        counts = ', '.join(f'{means.count(m)} {word}' for m, word in words if means.count(m))
        out.append(f'{len(ids)} decision{"" if len(ids) == 1 else "s"}' + (f': {counts}' if counts else ''))
        rows = []
        for d in ids:
            e = plan.decisions[d]
            extra = f'  (replaced by {plan.replaced_by_text(d)})' if plan.is_replaced(d) else ''
            if is_type('list[str]', e.get('aliases')) and e['aliases']:
                extra += f'  (aliases {", ".join(e["aliases"])})'
            rows.append((d, str(e.get('status', '')), plan.decided_by(d), str(e.get('date', '')) or '-',
                         ' '.join(str(e.get('value', '')).split()) + extra))
        widths = [max((len(r[i]) for r in rows), default=0) for i in range(4)]
        out += ['  ' + '  '.join(f'{x:{w}}' for x, w in zip(r[:4], widths)) + f'  {r[4]}' for r in rows]
    print('\n'.join(out + queue_lines(queue, topics=True)))
    return EXIT_OK


def open_rounds(plan):
    """{step: the ts of the first start event after its last done event}: the steps whose round of work is open."""
    out = {}
    for e in plan.events():
        sid = e.get('step')
        if not isinstance(sid, str) or not sid:
            continue
        if e.get('event') == 'start':
            out.setdefault(sid, e.get('ts'))
        elif e.get('event') == 'done':
            out.pop(sid, None)
    return out


def next_run_data(plan, r, today):
    """What status says about a run (the next one, or --run N): its ready steps, its steps in progress (since their
    start event), and its steps' blockers grouped by what blocks them: open decisions (with their date and age; a step
    that waits on one counts, as in the queue), start externals that are not met and needs without status, waiting
    steps (the run's own, and dependencies that wait), dependencies outside the run that are not done (one inside it
    that is open, in progress or waits only orders the run), and the gates; each entry with the run's steps it holds,
    in plan order, the entries in natural id order."""
    ids = [s for s in dict.fromkeys(r.get('steps', [])) if isinstance(s, str)]
    members = set(ids)
    active = [s for s in ids if plan.status(s) in WORK_STATUS]
    started = open_rounds(plan) if any(plan.status(s) == 'in_progress' for s in active) else {}
    groups = {k: {} for k in ('decision', 'external', 'waits', 'dep', 'gate')}
    for s in active:
        rd = plan.readiness(s)
        items = list(rd.blockers + rd.gates)
        if plan.status(s) == 'waits':
            groups['waits'].setdefault(s, [])
            on = wait_of(plan.entry(s))[0]
            did = plan.aliases.get(on, on) if on else None
            if did in plan.decisions and plan.cfg.meaning(plan.decisions[did].get('status')) == 'open':
                items.append(Blocker('decision', did, f'{s} waits on {did}'))       # as the queue counts it
        for b in items:
            if b.kind == 'dep' and b.id in members and plan.status(b.id) in WORK_STATUS:
                continue
            held = groups[b.kind].setdefault(b.id, [])
            if s not in held:
                held.append(s)
    run_of = {}
    for x in plan.runs_in_order():
        for s in x.get('steps', []):
            if isinstance(s, str):
                run_of.setdefault(s, x['id'])

    def entries(kind, fields):
        return [dict({'id': i}, **fields(i), steps=groups[kind][i]) for i in sorted(groups[kind], key=natural_key)]

    def decision(i):
        q = day_of(plan.decisions[i].get('date')) if i in plan.decisions else None
        return {'since': q.isoformat() if q else None, 'age': (today - q).days if q else None}

    def external(i):
        x = plan.externals.get(i) or {}
        title, st = x.get('title'), x.get('status')
        return {'title': title if isinstance(title, str) else None, 'status': st if isinstance(st, str) else None}

    def waiting(i):
        on, note = wait_of(plan.entry(i))
        return {'on': on, 'note': note}

    return {'id': r['id'], 'stage': r.get('stage'), 'title': r.get('title'),
            'ready': [s for s in active if plan.status(s) == 'open' and not plan.blockers(s)],
            'in_progress': [{'id': s, 'since': started.get(s) if isinstance(started.get(s), str) else None}
                            for s in active if plan.status(s) == 'in_progress'],
            'decisions': entries('decision', decision), 'externals': entries('external', external),
            'waiting': entries('waits', waiting),
            'dependencies': entries('dep', lambda i: {'status': plan.status(i), 'run': run_of.get(i)}),
            'gates': entries('gate', external)}


def status_data(plan, source=None, run=None):
    """The data of status (the section above): today, the times source and the run as given, the runs (each with its
    step ids, their counts by status, its estimate and the actual time of its timed done steps against their
    estimates), next (next_run_data of the next run, or of run N; None when no run has a step that is open, in
    progress or waits), the question queue, the last verify event, and the remaining time as times gives it."""
    today = now().date()
    times = times_data(plan, source)
    rows = {x['id']: x for x in times['steps']}
    runs, nxt, then = [], None, None
    for r in plan.runs_in_order():
        ids = [s for s in dict.fromkeys(r.get('steps', [])) if isinstance(s, str)]
        counts = dict.fromkeys(STEP_STATUS + ('other',), 0)
        for s in ids:
            st = plan.status(s)
            counts[st if st in counts else 'other'] += 1
        ests = [e for e in (estimate_of(plan.entry(s)) for s in ids) if e]
        timed = [rows[s] for s in ids if s in rows and rows[s]['minutes'] and rows[s]['hours'] and
                 not rows[s]['between_runs']]     # as the reference: no time under a minute
        actual = None
        if timed:
            minutes, mid = sum(x['minutes'] for x in timed), sum(sum(x['hours']) / 2 for x in timed)
            actual = {'steps': len(timed), 'minutes': minutes, 'estimate': rounded(mid),
                      'ratio': rounded(minutes / (mid * 60)),
                      'includes_waiting': any(x['includes_waiting'] for x in timed)}
        runs.append({'id': r['id'], 'stage': r.get('stage'), 'title': r.get('title'), 'steps': ids, 'counts': counts,
                     'hours': [rounded(sum(e[0] for e in ests)), rounded(sum(e[1] for e in ests))] if ests else None,
                     'actual': actual})
        if nxt is None and (r['id'] == run if run is not None else any(plan.status(s) in WORK_STATUS for s in ids)):
            nxt = next_run_data(plan, r, today)
        elif nxt is not None and then is None and run is None and not nxt['ready'] and not nxt['in_progress'] and \
                any(plan.status(s) in WORK_STATUS for s in ids):
            then = next_run_data(plan, r, today)      # the next run cannot go on: the run after it too
    last = None
    for e in plan.events():
        if e.get('event') == 'verify':
            last = e
    return {'today': today.isoformat(), 'source': source, 'run': run, 'runs': runs, 'next': nxt, 'then': then,
            'decisions': decision_queue(plan, today),
            'last_verify': {k: last.get(k, '') for k in EVENT_KEYS} if last else None,
            'remaining': times['remaining']}


def run_status_line(r, rem):
    """A run's line in status: its id, stage, steps by status, estimate, actual time against the estimate and, with
    open steps, the remaining time (rem: its remaining_of entry, or None)."""
    c = r['counts']
    work = c['open'] + c['in_progress'] + c['waits']
    parts = [f'{c["done"]} done'] + ([f'{c["dropped"]} dropped'] if c['dropped'] else [])
    if work:
        detail = ', '.join(f'{c[k]} {word}' for k, word in (('in_progress', 'in progress'), ('waits', 'waits')) if c[k])
        parts.append(f'{work} open' + (f' ({detail})' if detail else ''))
    if c['other']:
        parts.append(f'{c["other"]} without a known status')
    line = f'  run {r["id"]}  {r["stage"] if isinstance(r["stage"], str) else "-"}  {", ".join(parts)}  ' \
           f'{hours_text(r["hours"])}'
    a = r['actual']
    if a:
        line += f'  actual {a["minutes"]} min against {num(a["estimate"])} h: ratio {num(a["ratio"])}' + \
                (' (includes waiting)' if a['includes_waiting'] else '')
    if rem and rem['steps']:
        unref = {s for x in rem['no_reference'] for s in x['steps']}
        unref = [s for s in rem['steps'] if s in unref]                    # plan order
        ref = len(rem['steps']) - len(unref) - len(rem['no_estimate'])
        x = rem['remaining']
        line += f'  remaining {num(x["median"])} h ({num(x["low"])}-{num(x["high"])} h)' if ref else \
            '  remaining unknown'
        for what, ids in (('no reference', unref), ('no estimate', rem['no_estimate'])):
            line += f', {what} for {", ".join(ids)}' if ids else ''
    return line


def next_run_lines(n, what):
    """A run as status describes it (next_run_data): its heading ('<what> N (<stage>): <title>'), its ready steps,
    its steps in progress, then one line per thing that holds its steps back, each with those steps."""
    out = [f'{what} {n["id"]} ({n["stage"] if isinstance(n["stage"], str) else "-"}): '
           f'{n["title"] if isinstance(n["title"], str) else ""}'.rstrip(),
           f'  ready: {", ".join(n["ready"]) or "none"}']
    if n['in_progress']:
        out.append('  in progress: ' + '; '.join(
            f'{x["id"]} (since {clock_text(x["since"])})' if parse_time(x['since']) else f'{x["id"]} (no start event)'
            for x in n['in_progress']))
    held = []
    for x in n['decisions']:
        since = f', open since {x["since"]} ({days_text(x["age"])})' if x['since'] else ''
        held.append((f'decision {x["id"]}{since}', x['steps']))
    for x in n['externals']:
        held.append((f'external {x["id"]} ({x["status"]})' if x['status'] else f'prerequisite „{x["id"]}“ (no '
                                                                                f'status)', x['steps']))
    for x in n['waiting']:
        why = ': '.join(t for t in (x['on'], x['note']) if t)
        held.append((f'{x["id"]} waits' + (f' (on {why})' if why else ''), x['steps']))
    for x in n['dependencies']:
        where = f' (run {x["run"]})' if x['run'] is not None else ''
        held.append((f'dependency {x["id"]}{where} is {x["status"].replace("_", " ")}', x['steps']))
    for x in n['gates']:
        held.append((f'gate {x["id"]} ({x["status"]})' if x['status'] else f'gate „{x["id"]}“ (no status)',
                     x['steps']))
    return out + [f'  {label}: {", ".join(steps)}' if steps else f'  {label}' for label, steps in held]


def cmd_status(plan, args):
    """What the orchestrator reads before a run (status_data): one line per run, the next run (or run N) and what
    holds it back, the question queue, the last recorded verify and the remaining time. --source as for times."""
    if args.run is not None:
        run_or_fail(plan, args.run, f'status --run {args.run}')
    data = status_data(plan, args.source, args.run)
    if args.json:
        return json_out('status', plan.cfg.findings, data, EXIT_OK)
    rem = {x['id']: x for x in data['remaining']['runs']}
    out = [f'status on {data["today"]}; actual times by {args.source or "events, else git"}']
    out += [run_status_line(r, rem.get(r['id'])) for r in data['runs']] or ['  no runs']
    n = data['next']
    if n is None:
        out.append('next run: none (no run has a step that is open, in progress or waits)')
    else:
        out += next_run_lines(n, 'run' if args.run is not None else 'next run')
    if data['then'] is not None:
        out += next_run_lines(data['then'], 'then run')
    out += queue_lines(data['decisions'])
    v = data['last_verify']
    if v:
        ts = v['ts'] if isinstance(v['ts'], str) else ''
        when = clock_text(ts) if parse_time(ts) else str(v['ts'])
        out.append(f'last recorded verify: {when}  {v["note"]}' + (f' (by {v["by"]})' if v['by'] else ''))
    else:
        out.append('last recorded verify: none')
    out.append(f'remaining (all runs): {remaining_text(data["remaining"]["total"])}')
    print('\n'.join(out))
    return EXIT_OK


# ---------------------------------------------------------------- state changes: front-matter edits, done, snapshot
#
# tomllib reads TOML but cannot write it, and a step file is text that people edit: a front-matter edit replaces only
# the values of the keys it sets, where they stand, and keeps every other byte. Values are written by toml_value,
# strings by toml_string, which escapes every control character (json.dumps leaves U+007F raw, which TOML rejects).
# The edited front matter is parsed again and compared with the old one: unless exactly the intended keys changed, to
# exactly the intended values, nothing is written and the command exits 3. A command writes each file once, whole,
# with write_text_atomic.

TOML_ESCAPES = {'"': '\\"', '\\': '\\\\', '\b': '\\b', '\t': '\\t', '\n': '\\n', '\f': '\\f', '\r': '\\r'}
TOML_UNSAFE = re.compile(r'["\\\x00-\x1f\x7f]')
SURROGATE = re.compile(r'[\ud800-\udfff]')
TOML_BARE_KEY = re.compile(r'[A-Za-z0-9_-]+')
TOML_LITERAL = re.compile(r"[^'\x00-\x08\x0a-\x1f\x7f\ud800-\udfff]*")      # what a 'literal string' can hold
TOML_SCALAR = re.compile(r'\d{4}-\d\d-\d\d[Tt ]\d\d:\d\d(?::\d\d(?:\.\d+)?)?(?:[Zz]|[+-]\d\d:\d\d)?|[^\s,\]}#]+')
LINE_BREAKS = re.compile('\\s*[\n\r\x0b\x0c\x1c\x1d\x1e\x85\u2028\u2029]+\\s*')
MISSING = object()


def toml_string(s):
    """s as a TOML basic string: the quote, the backslash and the control characters U+0000-U+001F and U+007F
    escaped, everything else as it is. ValueError for a lone surrogate (bytes that were not UTF-8), which no TOML
    string can hold."""
    if SURROGATE.search(s):
        raise ValueError(f'{s!r} holds bytes that are not UTF-8')
    return '"' + TOML_UNSAFE.sub(lambda m: TOML_ESCAPES.get(m.group(), '\\u%04X' % ord(m.group())), s) + '"'


def toml_key(k):
    return k if TOML_BARE_KEY.fullmatch(k) else toml_string(k)


def toml_value(v):
    """The TOML text of a str, bool, int, float, list or dict (an inline table)."""
    if isinstance(v, str):
        return toml_string(v)
    if isinstance(v, bool):
        return 'true' if v else 'false'
    if isinstance(v, (int, float)):
        return repr(v)
    if isinstance(v, (list, tuple)):
        return '[' + ', '.join(toml_value(x) for x in v) + ']'
    if isinstance(v, dict):
        return '{ ' + ', '.join(f'{toml_key(k)} = {toml_value(x)}' for k, x in v.items()) + ' }' if v else '{}'
    raise TypeError(f'no TOML value for {v!r}')


def toml_value_as(old, v):
    """toml_value(v) to replace the value text old: a string that a 'literal string' can hold stays one when old was
    one, so an edit keeps the file's quoting."""
    if isinstance(v, str) and old[:1] == "'" and old[:3] != "'''" and TOML_LITERAL.fullmatch(v):
        return "'" + v + "'"
    return toml_value(v)


def _toml_blank(s, i, lines=False):
    """i moved past blanks (with lines: also past line breaks and comments)."""
    while i < len(s):
        if s[i] in ' \t' or (lines and s[i] in '\r\n'):
            i += 1
        elif lines and s[i] == '#':
            j = s.find('\n', i)
            i = len(s) if j < 0 else j
        else:
            break
    return i


def _toml_string_end(s, i):
    """The end of the string at s[i], in any of TOML's four forms: "basic", 'literal', \"\"\"multi-line basic\"\"\"
    and '''multi-line literal'''."""
    q = s[i]
    if s.startswith(q * 3, i):
        j = i + 3
        while True:
            k = s.find(q * 3, j)
            if k < 0:
                raise ValueError('a multi-line string does not end')
            b = k
            while q == '"' and b > j and s[b - 1] == '\\':
                b -= 1
            if (k - b) % 2:                # an escaped quote
                j = k + 1
                continue
            end = k + 3
            while end < len(s) and s[end] == q and end - k < 5:
                end += 1                   # one or two quotes right before the closing ones belong to the string
            return end
    j = i + 1
    while j < len(s) and s[j] not in '\r\n':
        if s[j] == q:
            return j + 1
        j += 2 if q == '"' and s[j] == '\\' else 1
    raise ValueError('a string does not end on its line')


def _toml_key(s, i):
    """The key at s[i] (bare, quoted or dotted) as a tuple of its parts, and the index after it and its blanks."""
    parts = []
    while True:
        i = _toml_blank(s, i)
        if i < len(s) and s[i] in '"\'':
            end = _toml_string_end(s, i)
            parts.append(tomllib.loads('k = ' + s[i:end])['k'])
        else:
            m = TOML_BARE_KEY.match(s, i)
            if not m:
                raise ValueError('a key is missing')
            parts.append(m.group())
            end = m.end()
        i = _toml_blank(s, end)
        if i >= len(s) or s[i] != '.':
            return tuple(parts), i
        i += 1


def _toml_value_end(s, i):
    """The end of the value at s[i]: a string, an array or an inline table (both may span lines), or a number,
    boolean or date."""
    if i >= len(s):
        raise ValueError('a value is missing')
    c = s[i]
    if c in '"\'':
        return _toml_string_end(s, i)
    if c in '[{':
        close = ']' if c == '[' else '}'
        i = _toml_blank(s, i + 1, True)
        while i < len(s) and s[i] != close:
            if c == '{':
                i = _toml_key(s, i)[1]
                if i >= len(s) or s[i] != '=':
                    raise ValueError('= is missing in an inline table')
                i = _toml_blank(s, i + 1, True)
            i = _toml_blank(s, _toml_value_end(s, i), True)
            if i < len(s) and s[i] == ',':
                i = _toml_blank(s, i + 1, True)
            elif i < len(s) and s[i] != close:
                raise ValueError(f'„,“ or „{close}“ is missing')
        if i >= len(s):
            raise ValueError(f'„{close}“ is missing')
        return i + 1
    m = TOML_SCALAR.match(s, i)
    if not m:
        raise ValueError('a value is missing')
    return m.end()


def toml_top_level(s):
    """The key/value pairs of a TOML text's top level (the part before its first table header): {key: (start, end)
    of its value} for each key that is not dotted, and the index where the top level ends (the start of the first
    header's line, else len(s)). ValueError when the text does not read so."""
    pairs, i = {}, 0
    while True:
        i = _toml_blank(s, i, True)
        if i >= len(s):
            return pairs, len(s)
        if s[i] == '[':
            return pairs, s.rfind('\n', 0, i) + 1
        key, i = _toml_key(s, i)
        if i >= len(s) or s[i] != '=':
            raise ValueError('= is missing after a key')
        start = _toml_blank(s, i + 1)
        end = _toml_value_end(s, start)
        i = _toml_blank(s, end)
        if i < len(s) and s[i] == '#':
            j = s.find('\n', i)
            i = len(s) if j < 0 else j
        if i < len(s) and s[i] not in '\r\n':
            raise ValueError('more text after a value')
        if len(key) == 1:
            pairs[key[0]] = (start, end)


def toml_line_span(s, start, end):
    """The span of s to cut for the top-level key whose value is s[start:end] (toml_top_level): from the start of the
    key's line (key, '=' and the value's start share a line in TOML) to the end of the value's last line, its comment
    and its line end; for the last line of s, which has no line end, from the line end before it instead."""
    head = s.rfind('\n', 0, start) + 1
    nl = s.find('\n', end)
    if nl >= 0:
        return head, nl + 1
    if head:
        head -= 2 if s[head - 2:head] == '\r\n' else 1
    return head, len(s)


def edit_front_matter(text, changes, rel, remove=()):
    """text (a step file) with the top-level front-matter keys of changes ({key: value}) set to their values and the
    keys of remove taken out, every other byte kept: a key's value is replaced where it stands, whatever its form (a
    string in any of TOML's four forms, an array over several lines, ...), a missing key gets a line of its own at the
    end of the top level (before the first table), and a removed key loses its lines (toml_line_span). The new front
    matter is parsed again: unless exactly the keys of changes changed, to exactly their values, and exactly the keys
    of remove are gone, Fatal (exit 3) and nothing is written. Returns the new text. An added line ends as the file's
    lines end ('\\r\\n' when the file has one, else '\\n')."""
    m = FM_RE.match(text)
    if not m:
        raise Fatal(EXIT_REFUSED, f'{rel}: no +++ front matter at the top; nothing was written')
    fm, nl = m.group(1), line_end(text)
    old = parse_toml(fm, rel, 2)
    try:
        pairs, end = toml_top_level(fm)
        new = fm
        added = [f'{toml_key(k)} = {toml_value(v)}' for k, v in changes.items() if k not in pairs]
        if added and end < len(fm):
            new = new[:end] + ''.join(a + nl for a in added) + new[end:]
        elif added:
            new += (nl if new and not new.endswith('\n') else '') + nl.join(added)
        edits = [(pairs[k][0], pairs[k][1], toml_value_as(fm[slice(*pairs[k])], changes[k]))
                 for k in changes if k in pairs]
        edits += [toml_line_span(fm, *pairs[k]) + ('',) for k in remove if k in pairs]
        for start, stop, value in sorted(edits, key=lambda x: -x[0]):
            new = new[:start] + value + new[stop:]
        got = tomllib.loads(new)
    except ValueError as e:            # TOMLDecodeError is a ValueError
        raise Fatal(EXIT_REFUSED, f'{rel}: the front matter cannot be edited safely ({e}); nothing was written') \
            from None
    want = {k: v for k, v in dict(old, **changes).items() if k not in remove}
    diff = sorted(k for k in set(got) | set(want) if got.get(k, MISSING) != want.get(k, MISSING))
    if diff:
        raise Fatal(EXIT_REFUSED, f'{rel}: the edit would change {", ".join(diff)} instead of exactly '
                                  f'{", ".join(list(changes) + list(remove))}; nothing was written')
    return text[:m.start(1)] + new + text[m.end(1):]


def line_end(text):
    """How a text's lines end: '\\r\\n' when it holds one, else '\\n'."""
    return '\r\n' if '\r\n' in text else '\n'


CHANGE_LOG = re.compile(r'^## Change log', re.M)
NEXT_HEADING = re.compile(r'^#{1,2} ', re.M)
LAST_TEXT_LINE = re.compile(r'\n(?:[ \t]*\r?\n)*\Z')      # the line end after which only blank lines follow


def append_change_log(text, line, start=0):
    """text with line as the last line of its '## Change log' section (searched for from start, the step's text after
    its front matter): right after the section's last line that is not blank, before the blank lines and the next
    heading of level 1 or 2. A section that ends the file ends with the new line; without a section, v0's layout: the
    section is added at the end of the file. The new lines end as the file's lines end."""
    nl = line_end(text)
    head = CHANGE_LOG.search(text, start)
    if head is None:
        return text.rstrip('\r\n') + nl + nl + '## Change log' + nl + line + nl
    eol = text.find('\n', head.end())
    nxt = NEXT_HEADING.search(text, eol + 1) if eol >= 0 else None
    if nxt is None:
        return text.rstrip('\r\n') + nl + line + nl
    cut = LAST_TEXT_LINE.search(text, 0, nxt.start()).start() + 1
    return text[:cut] + line + nl + text[cut:]


SHA_ARG = re.compile(r'[0-9a-f]{7,64}')


def same_commit(a, b):
    """Two recorded commits are the same: equal, or two shas of which one abbreviates the other."""
    return a == b or (bool(SHA_ARG.fullmatch(a) and SHA_ARG.fullmatch(b)) and (a.startswith(b) or b.startswith(a)))


def cli_text(s, what):
    """A free-text argument as it goes into a plan file: on one line (line breaks become spaces); None stays None.
    Fatal (exit 2) when it holds bytes that are not UTF-8."""
    if s is None:
        return None
    if SURROGATE.search(s):
        raise Fatal(EXIT_USAGE, f'{what}: the text holds bytes that are not UTF-8')
    return LINE_BREAKS.sub(' ', s).strip()


def cmd_done(plan, args):
    """Mark a step done at a commit (or 'none'): status and commit in its front matter (edit_front_matter) and a line
    in its change log, written at once (write_text_atomic), then a done event in events.jsonl. The same commit again
    changes nothing (exit 0). done_checks first: when it finds an error, nothing is written (exit 3) unless --force
    REASON records the step anyway, with the reason and the refusals in the change-log line and a force event before
    the done event; its warnings (V-SCOPE, V-TRAILER, a waiting dependency) go into the change-log line and the done
    event's note, and with V-LEFTOVER to stderr."""
    sid, sha = args.step, args.sha
    e = plan.steps.get(sid)
    if e is None:
        raise Fatal(EXIT_USAGE, f'done {sid}: no step file for {sid}')
    if sha != 'none' and not SHA_ARG.fullmatch(sha):
        raise Fatal(EXIT_USAGE, f'done {sid}: {sha!r} is neither a commit sha (7 to 64 hex digits, lower case) nor '
                                f'"none"')
    note, reason = cli_text(args.note, '--note'), cli_text(args.force, '--force')
    if reason == '':
        raise Fatal(EXIT_USAGE, f'done {sid}: --force needs a reason')
    rel = f'steps/{e["_file"]}'
    path = plan.path('steps', e['_file'])
    text = read_text(path, rel, raw=True)          # the file as it is now, every byte of it
    m = FM_RE.match(text)
    fm = parse_toml(m.group(1), rel, 2) if m else {}
    old = fm.get('commit')
    if fm.get('status') == 'done' and isinstance(old, str) and old and same_commit(old, sha):
        if not args.quiet:
            print(f'{sid}: done at {old} already; nothing changed')
        return EXIT_OK
    by = cli_text(args.by, '--by') or ''
    findings = done_checks(plan, sid, fm, sha)
    refusals = [f for f in findings if f.severity == 'error']
    if refusals and reason is None:
        for f in refusals + [f for f in findings if f.severity != 'error']:
            print(f.line(), file=sys.stderr)
        raise Fatal(EXIT_REFUSED, f'done {sid}: refused, nothing was written (--force REASON records it anyway)')
    for f in findings:
        if f.severity != 'error':
            print(f.line(), file=sys.stderr)
    recorded = [f for f in findings if f.severity != 'error' and f.code != 'V-LEFTOVER']
    when, logged = now(), events_text(plan)        # both before any write: a bad clock or log stops done here
    line = f'- {when.date().isoformat()}: done at {sha}' + (f' ({note})' if note else '')
    if refusals:
        line += f' [forced: {reason}; ' + '; '.join(f'{f.code} {f.msg}' for f in refusals) + ']'
    if recorded:
        line += ' [warnings: ' + '; '.join(f'{f.code} {f.msg}' for f in recorded) + ']'
    line = LINE_BREAKS.sub(' ', line)              # one change-log line, whatever a message holds
    text = edit_front_matter(text, {'status': 'done', 'commit': sha}, rel)
    write_text_atomic(path, append_change_log(text, line, FM_RE.match(text).start(2)))
    events = [event('force', sid, sha, by, '; '.join([reason] + [f'{f.code} {f.msg}' for f in refusals]), when)] \
        if refusals else []
    events.append(event('done', sid, sha, by, '; '.join(([note] if note else []) +
                                                        [f'{f.code} {f.msg}' for f in recorded]), when))
    append_events(plan, events, logged)
    if not args.quiet:
        print(f'{sid}: done at {sha}')
    return EXIT_OK


def start_refusals(plan, sid, status, rel):
    """Why start refuses step sid (status: its front matter's, as the file is now): a step that is not open
    (E-START-STATUS: done, dropped, waits, in progress is handled before), else one E-START-BLOCKED per blocker of
    its readiness (the blocker's kind in brackets: a 'waits' blocker means wait for that step, not a failure)."""
    if status != 'open':
        w = plan.entry(sid).get('wait')
        on = f' (on {w["on"]})' if status == 'waits' and isinstance(w, dict) and w.get('on') else ''
        what = 'waits' if status == 'waits' else f'is {status}'
        return [error('E-START-STATUS', rel, f'{sid} {what}{on}; only an open step starts', sid)]
    return [error('E-START-BLOCKED', rel, f'{sid} is blocked ({"dependency" if b.kind == "dep" else b.kind}): '
                                          f'{b.reason}', sid) for b in plan.blockers(sid)]


def cmd_start(plan, args):
    """Start a step: status in_progress in its front matter (a verified edit, one write), then a start event in
    events.jsonl. A step in progress already changes nothing (exit 0). Refused, with nothing written (exit 3, the
    reasons on stderr), unless --force REASON: a step that is done, dropped or waits (E-START-STATUS) and an open step
    with a blocker (E-START-BLOCKED, as ready and brief find them); forced, a force event with the reason and the
    refusals comes before the start event."""
    sid = args.step
    e = plan.steps.get(sid)
    if e is None:
        raise Fatal(EXIT_USAGE, f'start {sid}: no step file for {sid}')
    reason = cli_text(args.force, '--force')
    if reason == '':
        raise Fatal(EXIT_USAGE, f'start {sid}: --force needs a reason')
    rel = f'steps/{e["_file"]}'
    path = plan.path('steps', e['_file'])
    text = read_text(path, rel, raw=True)          # the file as it is now, every byte of it
    m = FM_RE.match(text)
    status = parse_toml(m.group(1), rel, 2).get('status') if m else None
    if status == 'in_progress':
        if not args.quiet:
            print(f'{sid}: in progress already; nothing changed')
        return EXIT_OK
    refusals = start_refusals(plan, sid, status, rel)
    if refusals and reason is None:
        for f in refusals:
            print(f.line(), file=sys.stderr)
        raise Fatal(EXIT_REFUSED, f'start {sid}: refused, nothing was written (--force REASON starts it anyway)')
    by = cli_text(args.by, '--by') or ''
    when, logged = now(), events_text(plan)        # both before any write: a bad clock or log stops start here
    write_text_atomic(path, edit_front_matter(text, {'status': 'in_progress'}, rel))
    events = [event('force', sid, '', by, '; '.join([reason] + [f'{f.code} {f.msg}' for f in refusals]), when)] \
        if refusals else []
    append_events(plan, events + [event('start', sid, '', by, '', when)], logged)
    if not args.quiet:
        print(f'{sid}: in progress' + (f' (forced: {reason})' if refusals else ''))
    return EXIT_OK


# wait and resume. wait <step> --on <decision or external> [--note TEXT] sets status waits and the wait table
# {on, note, was} (was: the status before, open or in progress) in one verified edit, then a wait event whose note is
# 'on <id>: <note>'. resume takes the wait table out and sets the status it was (open when the table names none),
# then a resume event with the same note. brief prints the wait first while the step waits, and the resume event
# (which keeps the note) while the resumed step's round of work is open, so an agent restarted on it reads the note.

WAIT_FROM = ('open', 'in_progress')    # the statuses a step may wait from, and that resume sets back


def wait_target(plan, name):
    """What a wait's on names: ('decision', its id) for a decision id or alias (a decision first, as status counts
    it), ('external', the id) for an external, else None (also for an ambiguous alias)."""
    if not isinstance(name, str) or not name or name in plan.bad_names:
        return None
    did = plan.aliases.get(name, name)
    if did in plan.decisions:
        return 'decision', did
    return ('external', name) if name in plan.externals else None


def wait_text(on, note):
    """A wait as its events note it: 'on <id>: <note>' (each part only when given)."""
    return ': '.join(x for x in (f'on {on}' if on else '', note or '') if x)


def front_matter_now(plan, sid):
    """(rel, path, text, front matter) of a step's file as it is now, every byte of it: what a state change edits."""
    e = plan.steps[sid]
    rel, path = f'steps/{e["_file"]}', plan.path('steps', e['_file'])
    text = read_text(path, rel, raw=True)
    m = FM_RE.match(text)
    return rel, path, text, parse_toml(m.group(1), rel, 2) if m else {}


def cmd_wait(plan, args):
    """Set a step that is open or in progress to wait on a decision or an external, with a resume note: status
    waits and wait = {on, note, was} (a verified edit, one write), then a wait event. The same wait again changes
    nothing (exit 0). Refused (exit 3, E-WAIT-STATUS, nothing written): a step that waits on something else (resume
    it first), is done, dropped or of another status. An unknown step, or an --on that names no decision (id or
    alias) or external, exits 2."""
    sid = args.step
    if sid not in plan.steps:
        raise Fatal(EXIT_USAGE, f'wait {sid}: no step file for {sid}')
    target = wait_target(plan, args.on)
    if target is None:
        why = plan.bad_names[args.on] if args.on in plan.bad_names else \
            f'no decision (id or alias) or external of that name in decisions.toml or {EXTERNALS_FILE}'
        raise Fatal(EXIT_USAGE, f'wait {sid} --on {args.on}: {why}')
    on, note, by = target[1], cli_text(args.note, '--note') or '', cli_text(args.by, '--by') or ''
    rel, path, text, fm = front_matter_now(plan, sid)
    status = fm.get('status')
    if status == 'waits' and wait_of(fm) == (on, note or None):
        if not args.quiet:
            print(f'{sid}: waits on {on} already; nothing changed')
        return EXIT_OK
    if status not in WAIT_FROM:
        was = wait_of(fm)[0] if status == 'waits' else None
        what = f'waits already (on {was})' if was else 'waits already' if status == 'waits' else f'is {status}'
        f = error('E-WAIT-STATUS', rel, f'{sid} {what}; only an open step or one in progress waits' +
                  ('; resume it first' if status == 'waits' else ''), sid)
        print(f.line(), file=sys.stderr)
        raise Fatal(EXIT_REFUSED, f'wait {sid}: refused, nothing was written')
    when, logged = now(), events_text(plan)        # both before any write: a bad clock or log stops wait here
    write_text_atomic(path, edit_front_matter(text, {'status': 'waits',
                                                     'wait': {'on': on, 'note': note, 'was': status}}, rel))
    append_events(plan, [event('wait', sid, '', by, wait_text(on, note), when)], logged)
    if not args.quiet:
        print(f'{sid}: waits on {on} ({target[0]})')
    return EXIT_OK


def cmd_resume(plan, args):
    """Resume a step that waits: its wait table out and the status it had before (its was: open or in progress;
    open when it names none), in one verified edit, then a resume event whose note is the wait's. A step that is
    open or in progress changes nothing (exit 0); one that is done, dropped or of another status is refused (exit
    3, E-RESUME-STATUS, nothing written)."""
    sid = args.step
    if sid not in plan.steps:
        raise Fatal(EXIT_USAGE, f'resume {sid}: no step file for {sid}')
    by = cli_text(args.by, '--by') or ''
    rel, path, text, fm = front_matter_now(plan, sid)
    status = fm.get('status')
    if status in WAIT_FROM:
        if not args.quiet:
            print(f'{sid}: does not wait ({status.replace("_", " ")}); nothing changed')
        return EXIT_OK
    if status != 'waits':
        f = error('E-RESUME-STATUS', rel, f'{sid} is {status}; only a step that waits resumes', sid)
        print(f.line(), file=sys.stderr)
        raise Fatal(EXIT_REFUSED, f'resume {sid}: refused, nothing was written')
    w = fm.get('wait')
    back = w.get('was') if isinstance(w, dict) and w.get('was') in WAIT_FROM else 'open'
    on, note = wait_of(fm)
    when, logged = now(), events_text(plan)        # both before any write: a bad clock or log stops resume here
    write_text_atomic(path, edit_front_matter(text, {'status': back}, rel, remove=('wait',)))
    append_events(plan, [event('resume', sid, '', by, wait_text(on, note), when)], logged)
    if not args.quiet:
        target, still = wait_target(plan, on), ''
        if target and target[0] == 'decision' and plan.cfg.meaning(plan.decisions[target[1]].get('status')) == 'open':
            still = f'; decision {target[1]} is still open'
        elif target and target[0] == 'external' and plan.externals[target[1]].get('status') == 'open':
            still = f'; external {target[1]} is still open'
        print(f'{sid}: resumed, {back.replace("_", " ")}{still}')
    return EXIT_OK


def snapshot_copy(plan, label):
    """[history] vcs = "none": copy the plan folder into .history/<stamp>-<label> (.history, graph and archive left
    out). The copy is made under a hidden temporary name in .history, then renamed to the first free name:
    <stamp>-<label>, else <stamp>-<label>-2, -3 and so on. So snapshots in the same second all succeed, none replaces
    another, and a crash leaves no half copy under a snapshot's name. A link is copied as a link: the copy never
    follows one out of the plan folder (a link loop is no loop), and a .history that is a link, or that leads out of
    the plan folder, is refused (exit 3): a snapshot is never written outside the plan folder."""
    stamp = now().strftime('%Y%m%d-%H%M%S')
    base = f'{stamp}-{re.sub(r"[^A-Za-z0-9_.-]", "_", label)}'
    history = plan.path('.history')
    root = os.path.realpath(plan.root)
    if os.path.islink(history) or (os.path.lexists(history) and not os.path.isdir(history)):
        raise Fatal(EXIT_REFUSED, f'snapshot {label}: .history in {plan.root} is a link or no folder; a snapshot is '
                                  f'never written outside the plan folder (make .history a folder of its own)')
    os.makedirs(history, exist_ok=True)
    if os.path.dirname(os.path.realpath(history)) != root:
        raise Fatal(EXIT_REFUSED, f'snapshot {label}: .history leads out of the plan folder {plan.root}; nothing '
                                  f'was written')
    tmp = tempfile.mkdtemp(prefix='.snapshot-', suffix='.tmp', dir=history)
    try:
        try:
            shutil.copytree(plan.root, tmp, symlinks=True, dirs_exist_ok=True,
                            ignore=shutil.ignore_patterns('.history', 'graph', 'archive', '.git'))
        except shutil.Error as e:      # its message is the list of every file that failed: one line instead
            failed = [x for x in (e.args[0] if e.args and isinstance(e.args[0], list) else []) if len(x) == 3]
            first = f'; the first: {failed[0][0]} ({failed[0][2]})' if failed else f' ({e})'
            raise Fatal(EXIT_ENV, f'snapshot {label}: {len(failed) or "some"} files could not be copied{first}; '
                                  f'nothing was kept') from None
        n = 1
        while True:
            dst = os.path.join(history, base if n == 1 else f'{base}-{n}')
            n += 1
            if os.path.lexists(dst):
                continue
            try:
                os.rename(tmp, dst)
            except OSError as e:
                if e.errno in (errno.EEXIST, errno.ENOTEMPTY) or os.path.lexists(dst):
                    continue
                raise
            break
    except BaseException:
        shutil.rmtree(tmp, ignore_errors=True)
        raise
    print(dst)
    return EXIT_OK


# ---------------------------------------------------------------- history: the plan's own repository (PF3)
#
# [history] vcs = "nested-git" keeps the plan's history in a git repository of its own in the plan folder
# (<plan>/.git, the plan folder its work tree). snapshot <label> stages the plan's files by explicit path (plan.toml,
# .gitignore, decisions.toml, externals.toml, the done file, events.jsonl, the files of [files] scan and
# [[sections]], steps/*.md, stages/*.toml and what [history] track names, as may_change entries read) and commits
# them; nothing changed: no commit. diff shows what changed between two snapshots, since one, or during a run. Every
# call passes --git-dir=<plan>/.git --work-tree=<plan>, so git never looks for a repository around the plan folder,
# and an outer repository (the project's) is never read or written. No hook of the plan repository runs
# (core.hooksPath points at nothing, core.fsmonitor is off) and snapshot commits are not signed. vcs = "none" keeps
# folder copies in .history/ (snapshot_copy). There is no restore: git restores a plan repository (README).

HISTORY_IGNORE = ('.history/', '.DS_Store')       # the .gitignore snapshot --init-repo writes
ATOMIC_TMP = re.compile(r'\..+\.[0-9a-f]{12}\.tmp')  # write_text_atomic's temporary files: never part of a snapshot
STEP_FILE = re.compile(r'steps/([^/]+)\.md')
STAGE_FILE = re.compile(r'stages/[^/]+\.toml')


class PlanRepo(Git):
    """The plan's history repository: <plan>/.git with the plan folder as its work tree. run() puts
    --git-dir=<plan>/.git --work-tree=<plan> before every git command (never discovery), with no hooks and no
    fsmonitor. what: the command, for messages."""

    def __init__(self, plan, what):
        super().__init__(os.path.realpath(plan.root))
        self.dot_git, self.what, self.shown, self.plan = os.path.join(self.top, '.git'), what, plan.root, plan
        self.paths = None              # check(): what ls-files lists, tracked first ([path], {tracked})

    def run(self, args, stdin=None, cwd=None, ok=(0,), env=None):
        return super().run([f'--git-dir={self.dot_git}', f'--work-tree={self.top}', '-c',
                            f'core.hooksPath={os.devnull}', *args], stdin, cwd, ok, env)

    def init(self):
        """git init in the plan folder (refused, exit 3, when it has a .git already), then the .gitignore: its lines
        HISTORY_IGNORE added to the plan folder's own .gitignore, if it has one."""
        if os.path.lexists(self.dot_git):
            raise Fatal(EXIT_REFUSED, f'{self.what}: the plan folder {self.shown} has a .git already: when it is the '
                                      f'plan history, take snapshots without --init-repo (a project repository whose '
                                      f'top folder is the plan folder cannot hold the plan history)')
        self.run(['init', '-q'])       # with --git-dir and --work-tree its parent: no core.worktree is recorded
        path = os.path.join(self.top, '.gitignore')
        old = read_text(path, '.gitignore', raw=True) if os.path.isfile(path) else ''
        lines = old.splitlines()
        add = [x for x in HISTORY_IGNORE if x not in lines]
        if add:
            write_text_atomic(path, old + ('\n' if old and not old.endswith('\n') else '') + '\n'.join(add) + '\n')

    def check(self):
        """Exit 4 unless the plan folder has a .git folder of its own (not a link, not a file that points to
        another repository), git sees the plan folder as that repository's work tree, and the repository tracks
        only the plan's files (history_paths): one that tracks others is a project's repository whose top is the
        plan folder, and a snapshot would commit into it, with whatever its user has staged. Exit 2 when [project]
        repo names the plan folder (repo_is_plan_folder). Before any write."""
        repo_is_plan_folder(self.plan)
        if not os.path.lexists(self.dot_git):
            raise Fatal(EXIT_ENV, f'{self.what}: the plan folder {self.shown} has no .git: [history] vcs = '
                                  f'"nested-git" keeps the plan history in a git repository of its own there; '
                                  f'snapshot --init-repo <label> starts it')
        if os.path.islink(self.dot_git) or not os.path.isdir(self.dot_git):
            raise Fatal(EXIT_ENV, f'{self.what}: {self.dot_git} is a link or a file, no repository of the plan\'s '
                                  f'own; the plan history needs a .git folder in the plan folder')
        p = self.run(['rev-parse', '--show-toplevel', '--absolute-git-dir'], ok=(0, 128))
        got = git_text(p.stdout).split('\n')
        if p.returncode or len(got) < 2 or os.path.realpath(got[0]) != self.top or \
                os.path.realpath(got[1]) != os.path.realpath(self.dot_git):
            msg = ' '.join(git_text(p.stderr).split())
            raise Fatal(EXIT_ENV, f'{self.what}: git does not see the plan folder {self.shown} as the work tree of '
                                  f'{self.dot_git}' + (f' ({msg})' if msg else ''))
        listed, tracked = self.listed()
        plans = set(history_paths(self.plan, sorted(tracked)))
        foreign = [p for p in listed if p in tracked and p not in plans]
        if foreign:
            more = f' and {len(foreign) - 3} more' if len(foreign) > 3 else ''
            raise Fatal(EXIT_ENV, f'{self.what}: the git repository in the plan folder {self.shown} tracks files '
                                  f'that are not the plan\'s ({", ".join(path_text(p) for p in foreign[:3])}{more}), '
                                  f'so it is no plan history of its own (a project repository whose top folder is '
                                  f'the plan folder?); [history] vcs = "nested-git" needs a repository of the plan\'s '
                                  f'own; nothing was written')

    def head(self):
        """The full sha of the last snapshot (HEAD), or None when the plan history has no commit yet."""
        p = self.run(['rev-parse', '-q', '--verify', 'HEAD^{commit}'], ok=(0, 1, 128))
        sha = git_text(p.stdout).strip()
        return sha if not p.returncode and SHA_FULL.fullmatch(sha) else None

    def listed(self):
        """([path], {tracked path}): the paths git sees in the plan folder, tracked ones (also when deleted from the
        work tree) and untracked ones that no ignore file excludes, relative to the plan folder (surrogateescape
        keeps any bytes), in one `git ls-files -t` (its tag '?' marks an untracked path)."""
        raw = self.run(['ls-files', '-z', '-t', '--cached', '--others', '--exclude-standard']).stdout
        entries = [x.decode('utf-8', 'surrogateescape') for x in raw.split(b'\0') if len(x) > 2]
        self.paths = (list(dict.fromkeys(x[2:] for x in entries)), {x[2:] for x in entries if x[0] != '?'})
        return self.paths

    def snapshots(self):
        """[(sha, time, label)] of the snapshots on HEAD's first-parent line, oldest first (time: the commit time
        as an aware datetime, label: the subject)."""
        p = self.run(['log', '-z', '--first-parent', '--reverse', '--no-show-signature', '--encoding=UTF-8',
                      '--format=%H%x00%cI%x00%s', 'HEAD', '--'], ok=(0, 128))
        if p.returncode:               # HEAD without a commit (check() has made sure the repository is there)
            return []
        fields = git_text(p.stdout).split('\0')
        return [(f[0].strip(), parse_time(f[1]), f[2]) for f in
                (fields[i:i + 3] for i in range(0, len(fields) - 2, 3)) if SHA_FULL.fullmatch(f[0].strip())]


def scan_match(pattern, rel):
    """True when a [files] scan entry names the plan-relative path rel as check reads it (glob.glob in the plan
    folder: '*', '?' and '[...]' within one segment, a hidden name only for a pattern segment that starts with '.')."""
    if not any(c in pattern for c in '*?['):
        return os.path.normpath(pattern) == os.path.normpath(rel)
    ps, rs = pattern.split('/'), rel.split('/')
    return len(ps) == len(rs) and all(fnmatch.fnmatchcase(r, p) and (p.startswith('.') or not r.startswith('.'))
                                      for p, r in zip(ps, rs))


def history_paths(plan, listed):
    """Of the paths git lists in the plan folder, the ones a snapshot stages, in their order: the files the tool
    reads (plan.toml, .gitignore, decisions.toml, externals.toml, the done file, events.jsonl, the files of [files]
    scan and [[sections]], steps/*.md, stages/*.toml, the --config file when it is in the plan folder) and what
    [history] track names (read as may_change entries); never .history/, .git or a temporary file of
    write_text_atomic."""
    cfg = plan.cfg
    fixed = {'plan.toml', '.gitignore', 'decisions.toml', EXTERNALS_FILE, cfg.files['done'], EVENTS_FILE}
    fixed |= {os.path.normpath(s['file']) for s in cfg.sections}
    config = os.path.relpath(os.path.realpath(cfg.name), os.path.realpath(plan.root)) \
        if cfg.name != 'plan.toml' else 'plan.toml'
    if not config.startswith('..'):
        fixed.add(config)
    out = []
    for rel in listed:
        parts = rel.split('/')
        if rel.endswith('/') or parts[0] in ('.history', '.git') or any(ATOMIC_TMP.fullmatch(x) for x in parts):
            continue
        if rel in fixed or STEP_FILE.fullmatch(rel) or STAGE_FILE.fullmatch(rel) or \
                any(scan_match(x, rel) for x in cfg.files['scan']) or \
                any(glob_match(g, rel) for g in cfg.history['track']):
            out.append(rel)
    return out


def cmd_snapshot(plan, args):
    """[history] vcs = "nested-git": stage the plan's files by explicit path (history_paths; a deleted one as
    deleted) and commit them with the label as the message, at the tool's clock; nothing changed: no commit (exit 0).
    --init-repo first runs git init in the plan folder and writes the .gitignore. vcs = "none": snapshot_copy."""
    label = cli_text(args.label, 'snapshot')
    if not label:
        raise Fatal(EXIT_USAGE, 'snapshot needs a label (a word for the snapshot, such as before-run-3)')
    if plan.cfg.history['vcs'] != 'nested-git':
        if args.init_repo:
            raise Fatal(EXIT_USAGE, f'snapshot --init-repo needs [history] vcs = "nested-git" ({plan.cfg.name} has '
                                    f'{plan.cfg.history["vcs"]!r})')
        return snapshot_copy(plan, label)
    when = now()                       # before any write: a bad clock stops snapshot here
    repo = PlanRepo(plan, f'snapshot {label}')
    if args.init_repo:
        repo_is_plan_folder(plan)      # before git init writes anything
        repo.init()
    repo.check()
    paths = history_paths(plan, repo.paths[0])
    if paths:
        repo.run(['update-index', '--add', '--remove', '-z', '--stdin'],
                 b''.join(p.encode('utf-8', 'surrogateescape') + b'\0' for p in paths))
    stamp = when.isoformat()
    p = repo.run(['commit', '-q', '--no-verify', '--no-gpg-sign', '--cleanup=verbatim', '-m', label],
                 ok=(0, 1, 128), env={'GIT_AUTHOR_DATE': stamp, 'GIT_COMMITTER_DATE': stamp})
    if p.returncode and repo.run(['diff', '--cached', '--quiet', '--no-ext-diff', '--'], ok=(0, 1)).returncode == 0:
        head = repo.head()             # nothing staged differs from the last snapshot: no commit
        if not args.quiet:
            print(f'snapshot {label}: nothing changed since ' + (head[:12] if head else 'the start') + '; no commit')
        return EXIT_OK
    if p.returncode:
        who = [repo.run(['var', v], ok=(0, 1, 128)).returncode for v in ('GIT_AUTHOR_IDENT', 'GIT_COMMITTER_IDENT')]
        if any(who):
            raise Fatal(EXIT_ENV, f'snapshot {label}: git has no identity for the commit; set user.name and '
                                  f'user.email (git config) or GIT_AUTHOR_NAME, GIT_AUTHOR_EMAIL, GIT_COMMITTER_NAME '
                                  f'and GIT_COMMITTER_EMAIL; the files stay staged in {repo.dot_git}')
        msg = ' '.join(git_text(p.stderr).split()) or f'exit code {p.returncode}'
        raise Fatal(EXIT_ENV, f'snapshot {label}: git commit failed in {plan.root}: {msg}')
    sha = repo.head() or ''
    if not args.quiet:
        print(f'snapshot {label}: {sha[:12]}, {len(paths)} files')
    return EXIT_OK


def run_span(plan, r):
    """(start, end) of a run from events.jsonl: the first start event of its steps (none: its first done event) and
    the last done event (None while there is none); None when its steps have no start or done event."""
    ids, starts, dones = set(r.get('steps', [])), [], []
    for e in plan.events():
        t = parse_time(e.get('ts'))
        if t is not None and e.get('step') in ids:
            if e.get('event') == 'start':
                starts.append(t)
            elif e.get('event') == 'done':
                dones.append(t)
    if not starts and not dones:
        return None
    return min(starts or dones), (max(dones) if dones else None)


def diff_names(raw):
    """[(change, path)] of `git diff --name-status -z --no-renames`."""
    toks, out, i = raw.split(b'\0'), [], 0
    while i + 1 < len(toks):
        kind = toks[i].decode('ascii', 'replace')
        if DIFF_STATUS.fullmatch(kind):
            out.append((kind[0], toks[i + 1].decode('utf-8', 'surrogateescape')))
            i += 2
        else:
            i += 1
    return out


def snapshot_json(s):
    return {'sha': s[0], 'time': s[1].isoformat() if s[1] else None, 'label': s[2]}


def snapshot_text(s):
    return f'{s[0][:12]} {s[1].isoformat() if s[1] else "?"} {s[2]}'


@contextlib.contextmanager
def index_copy(repo):
    """For the git calls of a read command that compare with the files now: {'GIT_INDEX_FILE': a copy of the plan
    repository's index in a temporary folder outside the plan} (repo None: None, no copy). A porcelain `git diff`
    against the work tree refreshes stale stat data and writes the index back, also without optional locks; with
    the copy, the plan's .git stays as it was. The copy goes afterwards."""
    if repo is None:
        yield None
        return
    fd, tmp = tempfile.mkstemp(prefix='plan-index-', suffix='.tmp')
    os.close(fd)
    try:
        src = os.path.join(repo.dot_git, 'index')
        if os.path.isfile(src):
            shutil.copyfile(src, tmp)
        else:
            os.unlink(tmp)             # no index yet: git reads none
        yield {'GIT_INDEX_FILE': tmp}
    finally:
        for p in (tmp, tmp + '.lock'):
            with contextlib.suppress(FileNotFoundError):
                os.unlink(p)


def cmd_diff(plan, args):
    """What changed in the plan history (vcs = "nested-git"): diff [A] [B] as git diff (no revision: the last
    snapshot against the files now; A: A against the files now; A B: A against B; the files now as git sees the
    files it tracks), or --run N: the run's span from events.jsonl, the snapshots inside it, and the change from the
    last snapshot at or before its start to the first one at or after its end (none: the last snapshot). --stat (the
    default) lists the changed step ids and the other files; --full adds the whole diff."""
    if plan.cfg.history['vcs'] != 'nested-git':
        raise Fatal(EXIT_USAGE, f'diff needs [history] vcs = "nested-git" (the plan history as a git repository of '
                                f'its own; {plan.cfg.name} has {plan.cfg.history["vcs"]!r}, whose snapshots are '
                                f'folder copies in .history/)')
    what = 'diff' + (f' --run {args.run}' if args.run is not None else '')
    if args.run is not None and args.a:
        raise Fatal(EXIT_USAGE, 'diff: give two revisions or --run N, not both')
    r = run_or_fail(plan, args.run, what) if args.run is not None else None
    repo = PlanRepo(plan, what)
    repo.check()
    span, inside, frm, to, note = None, [], None, None, ''
    if r is not None:
        snaps = repo.snapshots()
        if not snaps:
            raise Fatal(EXIT_USAGE, f'{what}: the plan history has no snapshot yet')
        span = run_span(plan, r)
        if span is None:
            note = f'run {args.run} has no start or done event in {EVENTS_FILE}'
        else:
            start, end = span
            known = [s for s in snaps if s[1] is not None]
            before = [s for s in known if s[1] <= start]
            inside = [s for s in known if start <= s[1] and (end is None or s[1] <= end)]
            after = [s for s in known if end is not None and s[1] >= end]
            base = before[-1] if before else (inside[0] if inside else None)
            last = after[0] if after else snaps[-1]
            if base is None:
                note = f'no snapshot before or during run {args.run}'
            else:
                frm, to = base, last
    else:
        revs = [x for x in (args.a, args.b) if x is not None]
        got = repo.resolve(revs or ['HEAD'])
        for x in revs or ['HEAD']:
            if not got.get(x):
                raise Fatal(EXIT_USAGE, f'diff: {x} names no snapshot of the plan history' if revs else
                                        'diff: the plan history has no snapshot yet')
        names = {s[0]: s for s in repo.snapshots()}
        frm = names.get(got[(revs or ['HEAD'])[0]], (got[(revs or ['HEAD'])[0]], None, ''))
        to = names.get(got[args.b], (got[args.b], None, '')) if args.b else None
    changes, full = [], None
    if frm is not None and (to is None or to[0] != frm[0]):
        pair = [frm[0]] + ([to[0]] if to else [])
        with index_copy(repo if to is None else None) as env:
            changes = [(k, path_text(p)) for k, p in diff_names(repo.run(
                ['diff', '-z', '--name-status', '--no-renames', '--no-ext-diff', *pair, '--'], env=env).stdout)]
            if args.full:
                full = git_text(repo.run(['diff', '--no-ext-diff', '--no-textconv', '--no-color', *pair, '--'],
                                         env=env).stdout)
    steps = {}
    for kind, path in changes:
        m = STEP_FILE.fullmatch(path)
        if m:
            steps.setdefault(m.group(1), []).append(path)
    order = plan.ordered_step_ids()
    rank = {s: i for i, s in enumerate(order)}
    step_ids = sorted(steps, key=lambda s: (s not in rank, rank.get(s, 0), natural_key(s)))
    files = sorted(({'path': p, 'change': k, 'step': (STEP_FILE.fullmatch(p) or [None, None])[1]}
                    for k, p in changes), key=lambda f: natural_key(f['path']))
    if args.json:
        data = {'run': args.run, 'span': {'start': span[0].isoformat(), 'end': span[1].isoformat() if span[1]
                                          else None} if span else None,
                'from': snapshot_json(frm) if frm else None, 'to': snapshot_json(to) if to else None,
                'snapshots': [snapshot_json(s) for s in inside], 'steps': step_ids, 'files': files, 'diff': full,
                'note': note or None}
        return json_out('diff', plan.cfg.findings, data, EXIT_OK)
    if r is not None:
        end = (span[1].isoformat() if span[1] else '(no done event yet)') if span else ''
        print(f'run {args.run}: ' + (f'{span[0].isoformat()} → {end}' if span else note))
        if span:
            print('  snapshots in the run: ' + (', '.join(snapshot_text(s) for s in inside) or 'none'))
            print(f'  from {snapshot_text(frm)}' if frm else f'  {note}')
            if frm:
                print(f'  to   {snapshot_text(to)}')
    else:
        print(f'from {snapshot_text(frm)}')
        print(f'to   {snapshot_text(to)}' if to else 'to   the files now (the ones the plan history tracks)')
    for sid in step_ids:
        print(f'{sid:<12} ' + ', '.join(f'{k} {p}' for k, p in changes if p in steps[sid]))
    others = [f for f in files if f['step'] is None]
    if others:
        print('other files: ' + ', '.join(f'{f["change"]} {f["path"]}' for f in others))
    if not args.quiet:
        print(f'{len(step_ids)} step{"s"[:len(step_ids) != 1]} changed, {len(others)} other '
              f'file{"s"[:len(others) != 1]}')
    if full:
        print(full, end='' if full.endswith('\n') else '\n')
    return EXIT_OK


# ---------------------------------------------------------------- standalone use: the version, init, doctor
#
# A project vendors this one file. VERSION names it, and the tool's CHANGELOG.md lists each release with the sha256 of
# its plan.py. A plan pins the plan.py it is checked with in plan.toml ([tool] version and sha256): init writes both
# for the plan.py that runs, and doctor compares the running copy with them. init [DIR] writes a new plan folder from
# the templates of init_files, each file through write_text_atomic, plan.toml last. doctor checks the environment and
# the plan's setup, one line per check (ok, warning, problem, or skipped when an earlier check failed), and writes
# nothing; what it finds missing (git, a repository) is its finding (exit 1), never exit 4.

GIT_MIN = (2, 22)                  # the oldest git the git link works with (%(trailers:key=...,valueonly,separator))
GIT_TRAILER_OPTION = (2, 32)       # git commit --trailer, which agents-md and SKILL.md tell agents to use
INIT_DIR = 'plan'                  # init's folder when none is given: ./plan
INIT_EMPTY = ('.DS_Store',)        # files a folder may hold and still count as empty for init (macOS Finder's file)
SHA256_TEXT = re.compile(r'[0-9a-fA-F]{64}')
DOCTOR_STATUS = ('ok', 'warning', 'problem', 'skipped')
DOCTOR_CHECKS = ('python', 'git', 'plan folder', 'plan.toml', 'plan files', 'plan.py version', 'plan.py sha256',
                 'project repository', 'plan history', 'plan folder ignored')


def tool_sha256():
    """The sha256 of the running plan.py (this file), as 64 lowercase hex digits."""
    with open(os.path.abspath(__file__), 'rb') as f:
        return hashlib.sha256(f.read()).hexdigest()


def init_files(sha256):
    """{path: text} of a new plan folder, in the order init writes them (plan.toml last, so that a folder left half
    written is no plan folder yet): the stage order with one stage and an empty first run, the decision register and
    the externals (each with a commented example), the rules stub, and a minimal plan.toml that pins this plan.py."""
    return {
        'stages/order.toml': (
            '# The stages in their order, then each stage and its runs (README.md of plantool: "A plan folder").\n'
            '# A run lists its steps in the order it builds them; each step file names its stage and run too.\n'
            'order = ["S1"]\n'
            '\n'
            '[[stage]]\n'
            'id = "S1"\n'
            'title = "The first stage"\n'
            '\n'
            '[[run]]\n'
            'id = 1\n'
            'stage = "S1"\n'
            'title = "The first run"\n'
            'steps = []                         # the run\'s step ids in their order, such as ["T-1", "T-2"]\n'),
        'decisions.toml': (
            '# The plan\'s decisions, one [[decision]] table each (README.md of plantool: "A plan folder" and\n'
            '# "Decisions and their mentions"). A step names the decisions it follows in its front matter,\n'
            '# decisions = ["D1"]; check compares each mention in the texts, such as "D1 b", with the value.\n'
            '# An example, to copy without the leading "# ":\n'
            '#\n'
            '# [[decision]]\n'
            '# id = "D1"\n'
            '# value = "b"                      # answer letters (a choice, such as "a+c"), or a text\n'
            '# status = "binding"               # binding, open, superseded (then superseded_by) or info\n'
            '#                                  # an open question: status = "open", value = the options ("a or b")\n'
            '# meaning = "what the answer means for the steps"\n'
            '# date = "2026-01-31"\n'),
        EXTERNALS_FILE: (
            '# What the plan waits for outside itself, one [[external]] table each (README.md of plantool: "A plan\n'
            '# folder", externals.toml). A step names the ones it waits for in needs = [...] (mode "start": not ready\n'
            '# until met) and the approvals it only shows in gates = [...] (mode "gate": listed, never blocking). An\n'
            '# example, to copy without the leading "# ":\n'
            '#\n'
            '# [[external]]\n'
            '# id = "parts-delivery"\n'
            '# title = "The parts arrive"\n'
            '# kind = "resource"                # plan, approval, resource or other\n'
            '# status = "open"                  # open, met or dropped\n'
            '# mode = "start"                   # start or gate\n'),
        RULES_FILE: (
            '# Rules\n'
            '\n'
            'The standing rules of this plan: every step follows them. decisions.toml wins over this file,\n'
            'and this file over a step\'s text. check reads this file too: a decision named here with an\n'
            'answer must carry its binding value.\n'
            '\n'
            '## Before a step\n'
            '- Read the step\'s brief first (the plan tool\'s `brief <step>`, as the block agents-md prints\n'
            '  names it), then start it (`start <step>`).\n'
            '\n'
            '## During a step\n'
            '- Change only the files the step\'s `may_change` names; run the tests its brief lists.\n'
            '\n'
            '## After a step\n'
            '- Commit with the trailer `Plan-Step: <step>`, close the step with `plan.py done <step> <sha>`, and\n'
            '  `plan.py check` passes.\n'
            '\n'
            '## This project\n'
            '- (The project\'s own rules: conventions, tools, what a step must never do.)\n'),
        'plan.toml': (
            '# This plan\'s configuration. README.md of plantool ("plan.toml") lists every key and its default; the\n'
            '# minimal file is [ids] step alone.\n'
            '\n'
            '[ids]\n'
            'step = [\'T-\\d+\']                   # the step ids: T-1, T-2, ... (regexes, one per id style)\n'
            '\n'
            '[files]\n'
            f'scan = ["{RULES_FILE}"]                # plan files check reads, as it reads the steps\' texts\n'
            '\n'
            '[history]\n'
            'vcs = "none"                       # snapshots as folder copies in .history/; "nested-git": a git\n'
            '                                   # repository of the plan\'s own (README.md: "The plan history")\n'
            '\n'
            '# [project]\n'
            '# repo = ".."                      # the project repository\'s top folder, relative to this folder\n'
            '#                                  # (default: the repository that holds this folder)\n'
            '# branch = "main"                  # the integration branch (default: the current branch)\n'
            '\n'
            '# [brief]\n'
            f'# also_read = ["{RULES_FILE}"]         # files every agent reads besides its brief (the default)\n'
            '# max_tokens = 16000               # brief warns above this size of a brief and those files, in tokens\n'
            '#                                  # of about 4 bytes (default 0: no limit)\n'
            '\n'
            '[tool]                             # the plan.py this plan is checked with: doctor compares it\n'
            f'version = "{VERSION}"\n'
            f'sha256 = "{sha256}"\n'),
    }


def cmd_init(args):
    """init [DIR]: a new plan folder (DIR, else --plan, else ./plan), created when missing, with the files of
    init_files and an empty steps/ folder, each file written through write_text_atomic. A path that is a file, or a
    folder that holds anything but INIT_EMPTY, is refused (exit 3) and nothing is written."""
    given = args.dir or args.plan or INIT_DIR
    path = os.path.abspath(given)
    if os.path.lexists(path) and not os.path.isdir(path):
        raise Fatal(EXIT_REFUSED, f'init {given}: that is a file, not a folder; nothing was written')
    held = sorted((x for x in os.listdir(path) if x not in INIT_EMPTY), key=natural_key) \
        if os.path.isdir(path) else []
    if held:
        more = f' and {len(held) - 3} more' if len(held) > 3 else ''
        raise Fatal(EXIT_REFUSED, f'init {given}: the folder is not empty ({", ".join(held[:3])}{more}); init '
                                  f'writes only into a new or empty folder: name another one; nothing was written')
    files = init_files(tool_sha256())
    for folder in ('steps', 'stages'):
        os.makedirs(os.path.join(path, folder), exist_ok=True)
    for rel, text in files.items():
        write_text_atomic(os.path.join(path, rel), text)
    if not args.quiet:
        try:
            found = locate_plan_dir(None)[0]
        except Fatal:
            found = ''
        here = os.path.abspath(__file__)
        rel = under_cwd(os.path.dirname(here))     # links resolved: on macOS /var is a link to /private/var
        tool = shlex.quote(os.path.basename(here) if rel == '.' else f'{rel}/{os.path.basename(here)}' if rel else
                           min(os.path.relpath(here), here, key=len))
        where = '' if found and same_folder(found, path) else f' --plan {shlex.quote(given)}'
        print(f'init: a new plan in {given.rstrip(os.sep) or given}{os.sep}: plan.toml (version {VERSION}, its '
              f'sha256 pinned), decisions.toml, {EXTERNALS_FILE}, stages/order.toml, steps/, {RULES_FILE}')
        base = given.rstrip(os.sep) or given
        print(f'next: write the first step, {base}/steps/T-1.md, list it in run 1 of {base}/stages/order.toml, then '
              f'run python3 -I {tool}{where} check (README.md: "Use in a new project")')
    return EXIT_OK


class Check(NamedTuple):
    """One line of doctor: name (DOCTOR_CHECKS), status (DOCTOR_STATUS), value (the main fact as text, or None), msg
    (what it found and, for a warning or a problem, what to do); code and where: the finding of a warning or a
    problem."""
    name: str
    status: str
    value: object
    msg: str
    code: str = ''
    where: str = ''


class Place(NamedTuple):
    """A plan folder and its configuration: what open_repo and PlanRepo read of a Plan, for doctor when the plan's
    files do not load."""
    root: str
    cfg: object


def doctor_git():
    """The git check: (Check, found) where found tells whether git runs at all."""
    try:
        g = Git(tempfile.gettempdir())             # a neutral folder: git --version reads no repository
        out = git_text(g.run(['--version']).stdout).strip()
    except Fatal as e:
        return Check('git', 'problem', None, f'{e.msg}; the git link (done with a commit, verify, log, check --git) '
                                             f'and a nested-git plan history need it: install git '
                                             f'{GIT_MIN[0]}.{GIT_MIN[1]} or newer', 'E-DOCTOR-GIT'), False
    m = re.match(r'git version ((\d+)\.(\d+)\S*)', out)
    need = f'{GIT_MIN[0]}.{GIT_MIN[1]}'
    if not m:
        return Check('git', 'warning', None, f'{g.exe} says {out!r}, a version plan.py cannot read (it needs {need} '
                                             f'or newer)', 'W-DOCTOR-GIT'), True
    if (int(m.group(2)), int(m.group(3))) < GIT_MIN:
        return Check('git', 'problem', m.group(1), f'{m.group(1)} at {g.exe} is older than {need}, which the git '
                                                   f'link needs (its trailer format): install a newer git',
                     'E-DOCTOR-GIT'), True
    if (int(m.group(2)), int(m.group(3))) < GIT_TRAILER_OPTION:
        return Check('git', 'warning', m.group(1), f'{m.group(1)} at {g.exe}: the git link works, but git commit '
                                                   f'--trailer needs {GIT_TRAILER_OPTION[0]}.{GIT_TRAILER_OPTION[1]} '
                                                   f'or newer: end a step\'s commit message with its trailer as a '
                                                   f'paragraph of its own ("Plan-Step: <step>", [git] trailer) '
                                                   f'instead, or install a newer git',
                     'W-DOCTOR-GIT'), True
    return Check('git', 'ok', m.group(1), f'{m.group(1)} at {g.exe} (plan.py needs {need} or newer)'), True


def doctor_pins(cfg):
    """The two checks of the running plan.py against [tool] version and sha256."""
    name, path, running = cfg.name, os.path.abspath(__file__), tool_sha256()
    pinned_v, pinned_s = cfg.tool['version'], cfg.tool['sha256']
    pin_this = f'version = "{VERSION}" and sha256 = "{running}" under [tool]'
    if not pinned_v:
        version = Check('plan.py version', 'warning', None, f'{name} pins no version: this plan.py is {VERSION}; add '
                                                           f'version = "{VERSION}" under [tool] (README.md: "Versions '
                                                           f'and releases")', 'W-DOCTOR-VERSION', name)
    elif pinned_v == VERSION:
        version = Check('plan.py version', 'ok', pinned_v, f'{VERSION}, as {name} pins it')
    else:
        version = Check('plan.py version', 'problem', pinned_v, f'{name} pins version {pinned_v}, but this plan.py '
                                                               f'({path}) is {VERSION}: use the plan.py of version '
                                                               f'{pinned_v}, or pin this one ({pin_this})',
                        'E-DOCTOR-VERSION', name)
    if not pinned_s:
        sha = Check('plan.py sha256', 'warning', None, f'{name} pins no sha256: add sha256 = "{running}" under [tool], '
                                                      f'so that doctor tells a changed copy of plan.py ({path})',
                    'W-DOCTOR-SHA256', name)
    elif not SHA256_TEXT.fullmatch(pinned_s):
        sha = Check('plan.py sha256', 'problem', pinned_s, f'{name}: [tool] sha256 = {pinned_s!r} is no sha256 (64 '
                                                          f'hex digits); this plan.py ({path}) has {running}',
                    'E-DOCTOR-SHA256', name)
    elif pinned_s.lower() == running:
        sha = Check('plan.py sha256', 'ok', pinned_s, f'{running} of {path}, as {name} pins it')
    else:
        sha = Check('plan.py sha256', 'problem', pinned_s, f'this plan.py ({path}) has sha256 {running}, but {name} '
                                                          f'pins {pinned_s}: local edits or another version; put back '
                                                          f'the plan.py the plan pins (the CHANGELOG.md of plantool '
                                                          f'lists the sha256 of each release), or pin this one '
                                                          f'({pin_this})', 'E-DOCTOR-SHA256', name)
    return [version, sha]


def doctor_project(place):
    """The project repository check: (Check, the repository as a Git, or None when none opens)."""
    cfg, notes = place.cfg, []
    try:
        g = open_repo(place, notes)
    except Fatal as e:
        hint = ('; the git link (done with a commit, verify, log, check --git) needs the project\'s repository: '
                'run git init in the project, or set [project] repo to its top folder, relative to the plan '
                'folder') if e.msg.startswith('no git work tree') else ''
        return Check('project repository', 'problem', None, f'none: {e.msg}{hint}', 'E-DOCTOR-REPO', cfg.name), None
    try:
        tip = g.tip(cfg.project['branch'])
    except Fatal as e:                 # no such branch (exit 2 elsewhere), or no commit yet (exit 4)
        return Check('project repository', 'problem', g.top, f'{g.top}: {e.msg}', 'E-DOCTOR-REPO', cfg.name), g
    head, repo = g.head_ref(), cfg.project['repo']
    branch = cfg.project['branch'] or (head[1].removeprefix('refs/heads/') if head and head[0] == 'ref' else
                                       'HEAD (detached)')
    how = f'[project] repo = {json.dumps(repo, ensure_ascii=False)}' if repo else \
        '[project] repo is empty: the repository that holds the plan folder'
    msg = f'{g.top} ({how}); integration branch {branch} at {tip[:7]}'
    if notes:
        return Check('project repository', 'warning', g.top, f'{msg}; {"; ".join(notes)}', 'W-DOCTOR-REPO',
                     cfg.name), g
    return Check('project repository', 'ok', g.top, msg), g


def doctor_repos(place):
    """The checks of the project repository, the plan history and, under nested-git, whether the project repository
    keeps out of the plan folder ('plan folder ignored'). Reads only: git runs through the git layer."""
    cfg = place.cfg
    nested = cfg.history['vcs'] == 'nested-git'
    project, g = doctor_project(place)
    out = [project]
    if not nested:
        out.append(Check('plan history', 'ok', None, f'none of its own: [history] vcs = "{cfg.history["vcs"]}" keeps '
                                                     f'snapshots as folder copies in .history/ (vcs = "nested-git": '
                                                     f'a git repository of the plan\'s own; README.md: "The plan '
                                                     f'history")'))
        out.append(Check('plan folder ignored', 'ok', None, 'nothing to check: without a repository of its own, the '
                                                            'plan folder may be part of the project\'s'))
        return out
    try:
        history = PlanRepo(place, 'doctor')
        history.check()
        snaps = history.snapshots()
        if snaps:
            out.append(Check('plan history', 'ok', history.dot_git, f'{history.dot_git} (nested-git): {len(snaps)} '
                                                                    f'snapshot{"s"[:len(snaps) != 1]}, the last '
                                                                    f'{snaps[-1][0][:7]} {path_text(snaps[-1][2])}'))
        else:
            out.append(Check('plan history', 'warning', history.dot_git, f'{history.dot_git} (nested-git) holds no '
                                                                         f'snapshot yet: take one (snapshot <label>)',
                             'W-DOCTOR-HISTORY'))
    except Fatal as e:
        out.append(Check('plan history', 'problem', None, 'none: ' + e.msg.removeprefix('doctor: '),
                         'E-DOCTOR-HISTORY', cfg.name))
    if g is None:
        out.append(Check('plan folder ignored', 'skipped', None, 'not checked: no project repository'))
        return out
    rel = os.path.relpath(os.path.realpath(place.root), os.path.realpath(g.top)).replace(os.sep, '/')
    if rel == '.':                     # a guard: open_repo and repo_is_plan_folder refuse this setup under nested-git
        out.append(Check('plan folder ignored', 'skipped', None, 'not checked: the plan folder is the project '
                                                                 'repository\'s top folder'))
    elif rel == '..' or rel.startswith('../'):
        out.append(Check('plan folder ignored', 'ok', None, f'nothing to ignore: the plan folder lies outside the '
                                                            f'project repository {g.top}'))
    else:
        out.append(doctor_ignored(g, rel))
    return out


def doctor_ignored(g, rel):
    """Whether the project repository g keeps out of the plan folder rel (relative to its top): it tracks no file of
    it (git ls-files) and ignores it (git check-ignore); two reads."""
    try:
        tracked = [x for x in g.run(['--literal-pathspecs', 'ls-files', '-z', '--', rel + '/']).stdout.split(b'\0')
                   if x]
        ignored = not tracked and g.run(['check-ignore', '-q', '--', rel + '/'], ok=(0, 1)).returncode == 0
    except Fatal as e:
        return Check('plan folder ignored', 'skipped', None, f'not checked: {e.msg}')
    if tracked:
        return Check('plan folder ignored', 'warning', rel, f'the project repository {g.top} tracks files of the plan '
                                                            f'folder {rel}/: run git rm -r --cached {rel} there, then '
                                                            f'add {rel}/ to its .gitignore (README.md: "The plan '
                                                            f'history")', 'W-DOCTOR-IGNORE')
    if not ignored:
        return Check('plan folder ignored', 'warning', rel, f'the project repository {g.top} does not ignore the plan '
                                                            f'folder {rel}/: its git status lists the plan history as '
                                                            f'an embedded repository, and git add there would record '
                                                            f'a gitlink; add {rel}/ to its .gitignore (or to '
                                                            f'.git/info/exclude)', 'W-DOCTOR-IGNORE')
    return Check('plan folder ignored', 'ok', rel, f'the project repository {g.top} ignores {rel}/')


def cmd_doctor(args):
    """doctor: the environment and the plan's setup, one Check per name of DOCTOR_CHECKS, in that order, then a
    summary line; a check that cannot run after an earlier one failed is skipped, with the reason. Exit 1 when a check
    found a problem, else 0. Reads only."""
    py = '%d.%d.%d' % tuple(sys.version_info[:3])
    checks = [Check('python', 'ok', py, f'{py} at {sys.executable} (plan.py needs 3.11 or newer)')]
    git, has_git = doctor_git()
    checks.append(git)
    try:
        root, how = locate_plan_dir(args.plan)
    except Fatal as e:
        checks.append(Check('plan folder', 'problem', None, e.msg, 'E-DOCTOR-PLAN'))
        return doctor_out(args, checks, 'no plan folder')
    checks.append(Check('plan folder', 'ok', os.path.abspath(root), f'{os.path.abspath(root)} ({how})'))
    path, name = config_path(args.config, root)
    path = os.path.abspath(path)
    try:
        cfg = load_config(args.config, root)
    except Fatal as e:
        checks.append(Check('plan.toml', 'problem', path, e.msg, 'E-DOCTOR-CONFIG', name))
        return doctor_out(args, checks, f'{name} does not load')
    unknown = [f.msg.removeprefix('unknown key ') for f in cfg.findings]
    checks.append(Check('plan.toml', 'warning', path, f'{path} loads, with unknown keys: {", ".join(unknown)} (a typo? '
                                                      f'README.md: "plan.toml")', 'W-DOCTOR-CONFIG', name) if unknown
                  else Check('plan.toml', 'ok', path, f'{path} loads'))
    try:
        plan = Plan(root, cfg)
        n = ((len(plan.steps), 'step file', 'step files'), (len(plan.done), 'done entry', 'done entries'),
             (len(plan.decisions), 'decision', 'decisions'), (len(plan.externals), 'external', 'externals'),
             (len(plan.runs), 'run', 'runs'))
        checks.append(Check('plan files', 'ok', None, ', '.join(f'{k} {one if k == 1 else many}' for k, one, many in n)
                            + ' load (check validates them)'))
    except Fatal as e:
        bad = e.msg.split('\n')
        more = f' (and {len(bad) - 1} more such file{"s"[:len(bad) != 2]})' if len(bad) > 1 else ''
        checks.append(Check('plan files', 'problem', None, f'{bad[0]}{more}: every command that reads it stops; fix '
                                                           f'it', 'E-DOCTOR-FILES'))
        plan = Place(root, cfg)
    checks += doctor_pins(cfg)
    if has_git:
        checks += doctor_repos(plan)
    return doctor_out(args, checks, 'git is missing')


def doctor_out(args, checks, why):
    """doctor's output, after the checks named in DOCTOR_CHECKS that did not run are added as skipped ('not checked:
    <why>'): one line per check, '<status> <name>: <msg>', then the summary line (text), or the JSON envelope with
    the warnings and problems as findings. Exit 1 on a problem, else 0."""
    done = {c.name for c in checks}
    checks = checks + [Check(n, 'skipped', None, f'not checked: {why}') for n in DOCTOR_CHECKS if n not in done]
    counts = {s: sum(c.status == s for c in checks) for s in DOCTOR_STATUS}
    code = EXIT_FINDINGS if counts['problem'] else EXIT_OK
    if args.json:
        findings = [(error if c.status == 'problem' else warning)(c.code, c.where, f'{c.name}: {c.msg}')
                    for c in checks if c.status in ('problem', 'warning')]
        return json_out('doctor', findings, {
            'tool': {'version': VERSION, 'sha256': tool_sha256(), 'path': os.path.abspath(__file__)},
            'checks': [{'name': c.name, 'status': c.status, 'value': c.value, 'msg': c.msg} for c in checks],
            'counts': counts}, code)
    for c in checks:
        print(f'{c.status:<8}{c.name}: {c.msg}')
    if not args.quiet:
        w, p = counts['warning'], counts['problem']
        print(f'doctor: {counts["ok"]} ok, {w} warning{"s"[:w != 1]}, {p} problem{"s"[:p != 1]}, '
              f'{counts["skipped"]} skipped')
    return code


# ---------------------------------------------------------------- agent instructions: agents-md
#
# agents-md prints the block a project puts into its AGENTS.md or CLAUDE.md: at most AGENTS_MD_LINES lines of
# Markdown (brief first, the commands an agent may run, status only through the tool, the commit trailer of
# [git] trailer, check must pass). It never writes a file: the user pastes the block. Its commands name this plan.py
# and the plan folder as an agent in the working folder types them: paths relative to the working folder, and
# --plan (or --config) only when the lookup would not find the plan folder (or its plan.toml) from there without
# them. A path outside the working folder cannot be named for the agents, so a placeholder stands for it
# (AGENTS_PLACEHOLDERS), with the warning W-AGENTS-PATH (README.md: "Agent instructions"). The skill, skill/SKILL.md
# next to plan.py in this tool's repository, holds the longer form.

AGENTS_MD_LINES = 10               # the most lines agents-md prints: a small, fixed cost in every agent's context
AGENTS_PLACEHOLDERS = {'tool': '<path to plan.py>', 'plan': '<plan folder>', 'config': '<plan.toml>'}
AGENT_READS = ('brief', 'ready', 'run', 'who', 'tests-for', 'deps', 'affects', 'check', 'verify', 'status',
               'decisions')        # the read commands the block offers an agent


def under_cwd(path):
    """path relative to the working folder, with '/' between its parts, when it lies inside it, else None. Both are
    compared with their links resolved (on macOS /var is a link to /private/var, and the working folder is given
    resolved)."""
    try:
        rel = os.path.relpath(os.path.realpath(path), os.path.realpath(os.getcwd()))
    except ValueError:             # another drive (Windows)
        return None
    if rel == os.pardir or rel.startswith(os.pardir + os.sep) or os.path.isabs(rel):
        return None
    return rel.replace(os.sep, '/')


def agents_call(plan, args):
    """(the command line that runs this plan.py on this plan from the working folder, the plan folder as the block
    names it, the placeholders used): 'python3 -I <plan.py>', plus '--plan <folder>' when the lookup without --plan
    and PLAN_DIR finds another folder or none, plus '--config <file>' when the configuration is not the plan folder's
    plan.toml."""
    here = os.path.abspath(__file__)
    used = []

    def shown(path, what, name=''):
        """path as the block names it: relative to the working folder (name, a file in that folder, kept as it is,
        so a linked plan.py keeps its own name), else the placeholder of what."""
        rel = under_cwd(path)
        if rel is None:
            used.append(AGENTS_PLACEHOLDERS[what])
            return AGENTS_PLACEHOLDERS[what]
        return shlex.quote((name if rel == '.' else f'{rel}/{name}') if name else rel)

    call = f'python3 -I {shown(os.path.dirname(here), "tool", os.path.basename(here))}'
    folder = shown(plan.root, 'plan')
    found = lookup_plan_dir()
    if not (found and same_folder(found[0], plan.root)):
        call += f' --plan {folder}'
    config = args.config or os.environ.get('PLAN_CONFIG') or ''
    if config and not (os.path.isfile(config) and os.path.isfile(os.path.join(plan.root, 'plan.toml')) and
                       os.path.samefile(config, os.path.join(plan.root, 'plan.toml'))):
        call += f' --config {shown(config, "config")}'
    return call, folder, sorted(set(used), key=natural_key)


def agents_lines(plan, call, folder):
    """The block's Markdown lines (at most AGENTS_MD_LINES, which tests/test_standalone.py holds it to)."""
    base = folder if folder.endswith('/') else ('./' if folder == '.' else folder + '/')
    rules = f', and `{base}{RULES_FILE}` (the plan\'s standing rules)' \
        if os.path.isfile(os.path.join(plan.root, RULES_FILE)) else ''
    key = plan.cfg.git['trailer']
    reads = and_list(f'`{c}`' for c in AGENT_READS)
    return [
        '## The plan',
        f'- The work follows the plan in `{base}`; run its tool as `{call} <command>` (exit 0 ok, 1 findings, '
        f'2 usage error, 3 refused, 4 environment).',
        f'- Before any work on a step, read its brief first, `{call} brief <step>`{rules}; then '
        f'`{call} start <step>`.',
        f'- You may run {reads} (`--json`: one JSON document), and `start` and `done` for your own step.',
        '- Change a step\'s status only through the tool, never by editing its file; `wait`, `resume`, `snapshot`, '
        '`--force` and `verify --record` are the orchestrator\'s.',
        f'- Change only the files the brief\'s `may_change` lists; `{call} tests-for <changed paths>` names the tests '
        f'to run.',
        f'- Commit with the trailer that names the step, `git commit -m "<subject>" --trailer "{key}: <step>"`, then '
        f'`{call} done <step> <sha>`.',
        '- If `start` or `done` refuses (exit 3), report what it names; never rewrite a commit to get past it. If '
        '`done` prints warnings (exit 0), name them in your report.',
        f'- `{call} check` must pass (exit 0) before you report a step as finished.',
    ]


def cmd_agents_md(plan, args):
    """agents-md: the block for AGENTS.md or CLAUDE.md (agents_lines), on stdout; --json: {call, plan, trailer,
    lines}. A placeholder in it is the warning W-AGENTS-PATH (stderr in text). Writes nothing; exit 0."""
    call, folder, used = agents_call(plan, args)
    lines = agents_lines(plan, call, folder)
    findings = list(plan.cfg.findings)
    if used:
        findings.append(warning('W-AGENTS-PATH', '', f'agents-md: {and_list(used)} stand{"s"[:len(used) == 1]} for '
                                                     f'a path outside the working folder, which the block cannot '
                                                     f'name for the agents: run agents-md in the folder the agents '
                                                     f'work in, with the project\'s copy of plan.py, or replace '
                                                     f'{"them" if len(used) > 1 else "it"} in the block (README.md: '
                                                     f'"Agent instructions")'))
    if args.json:
        return json_out('agents-md', findings, {'call': call, 'plan': folder, 'trailer': plan.cfg.git['trailer'],
                                                'lines': lines}, EXIT_OK)
    for f in findings[len(plan.cfg.findings):]:
        print(f.line(), file=sys.stderr)
    print('\n'.join(lines))
    return EXIT_OK


# ---------------------------------------------------------------- command line

COMMANDS = {'check': cmd_check, 'ready': cmd_ready, 'brief': cmd_brief, 'start': cmd_start, 'done': cmd_done,
            'wait': cmd_wait, 'resume': cmd_resume, 'who': cmd_who, 'tests-for': cmd_tests_for,
            'affects': cmd_affects, 'deps': cmd_deps, 'run': cmd_run, 'graph': cmd_graph, 'log': cmd_log,
            'verify': cmd_verify, 'times': cmd_times, 'status': cmd_status, 'decisions': cmd_decisions,
            'snapshot': cmd_snapshot, 'diff': cmd_diff, 'agents-md': cmd_agents_md}
SETUP_COMMANDS = {'init': cmd_init, 'doctor': cmd_doctor}        # they find (or make) the plan folder themselves
READ_COMMANDS = ('check', 'ready', 'brief', 'who', 'tests-for', 'affects', 'deps', 'run', 'graph', 'log', 'verify',
                 'times', 'status', 'decisions', 'diff', 'doctor', 'agents-md')                      # with --json
JSON_HELP = 'print the result as one JSON document (schema plan/1; see README.md)'
QUIET_HELP = 'leave out the summary and confirmation lines (README.md: "Output", --quiet, names them per command)'


def command_help():
    """{command: what it does}: the command list of this file's docstring (the main help), each entry's description
    joined from its lines, for the command's own -h."""
    out, name = {}, None
    text = (__doc__ or '').split('Commands (', 1)[-1]
    for line in text.split('\n')[1:]:
        if not line.startswith('  '):
            break
        m = re.match(r'  (\S+) .*?\s{3,}(\S.*)$', line) if not line.startswith('   ') else None
        if m:
            name = m.group(1)
            out[name] = m.group(2).strip()
        elif name and line.strip():
            out[name] += ' ' + line.strip()
    return out


def parser():
    """The command line. --json and --quiet work before the command and after it."""
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--plan', help='the plan folder (else $PLAN_DIR, else the nearest folder upwards with a plan.toml, '
                                   'else ../plan next to plan.py)')
    ap.add_argument('--config', help='the configuration file (else $PLAN_CONFIG, else <plan folder>/plan.toml)')
    ap.add_argument('--json', action='store_true', help=JSON_HELP + ' (read commands)')
    ap.add_argument('--quiet', action='store_true', help=QUIET_HELP)
    ap.add_argument('--version', action='version', version=f'plan.py {VERSION}', help='print the version of this '
                                                                                     'plan.py and exit')
    as_json = argparse.ArgumentParser(add_help=False)      # after the command: set only when given
    as_json.add_argument('--json', action='store_true', default=argparse.SUPPRESS, help=JSON_HELP)
    quiet = argparse.ArgumentParser(add_help=False)
    quiet.add_argument('--quiet', action='store_true', default=argparse.SUPPRESS, help=QUIET_HELP)
    sub = ap.add_subparsers(dest='cmd', required=True, metavar='<command>')
    read = [as_json, quiet]
    p = sub.add_parser('check', parents=read)
    p.add_argument('--stage', action='append', help='only check the steps of this stage; repeatable')
    p.add_argument('--scan', nargs='*', help='more files to scan for decision mentions (e.g. a run script)')
    p.add_argument('--strict', action='store_true', help='exit 1 on any finding, warnings included (a launch gate)')
    p.add_argument('--git', action='store_true', help='also compare the steps\' statuses with the project\'s git '
                                                      'history (done at a commit the branch has; no trailer commits '
                                                      'for a step that is not done)')
    p = sub.add_parser('ready', parents=read)
    p.add_argument('--all', action='store_true', help='also list the blocked open steps, with their blockers')
    p.add_argument('--run', type=int, metavar='N', help='only the steps of run N')
    p = sub.add_parser('brief', parents=read)
    p.add_argument('step')
    p.add_argument('--raw', action='store_true', help='show the step\'s texts as written: a decision reference such '
                                                      'as {D2} stays as it is instead of showing the decision\'s '
                                                      'value')
    p = sub.add_parser('start', parents=[quiet])
    p.add_argument('step')
    p.add_argument('--force', metavar='REASON', help='start the step even when start refuses (a blocker; a step that '
                                                     'is done, dropped or waits), with this reason in a force event')
    p.add_argument('--by', metavar='WHO', default='', help='who starts the step, for the event (default: empty)')
    p = sub.add_parser('done', parents=[quiet])
    p.add_argument('step')
    p.add_argument('sha', help='the commit sha (7 to 64 hex digits), or none')
    p.add_argument('--note', default='', help='a note for the change-log line')
    p.add_argument('--force', metavar='REASON', help='record the step even when done refuses (V-SHA, V-ANCESTOR, '
                                                     'V-DEPS, done at another commit, dropped, none for its kind), '
                                                     'with this reason in the change-log line and a force event')
    p.add_argument('--by', metavar='WHO', default='', help='who closes the step, for the event (default: empty)')
    p = sub.add_parser('wait', parents=[quiet])
    p.add_argument('step')
    p.add_argument('--on', required=True, metavar='ID', help='the decision (id or alias) or external the step waits '
                                                             'on')
    p.add_argument('--note', default='', help='the resume note: brief prints it first, while the step waits and '
                                              'after it resumes')
    p.add_argument('--by', metavar='WHO', default='', help='who sets the step to wait, for the event (default: empty)')
    p = sub.add_parser('resume', parents=[quiet])
    p.add_argument('step')
    p.add_argument('--by', metavar='WHO', default='', help='who resumes the step, for the event (default: empty)')
    p = sub.add_parser('who', parents=read)
    p.add_argument('path')
    p = sub.add_parser('tests-for', parents=read)
    p.add_argument('paths', nargs='+', metavar='path', help='a changed path, relative to the repository (an absolute '
                                                            'path under [project] repo works too)')
    p.add_argument('--all', action='store_true', help='also the tests of the open and dropped steps, whose tests '
                                                      'mostly do not exist yet')
    p = sub.add_parser('affects', parents=read)
    p.add_argument('id')
    p = sub.add_parser('deps', parents=read)
    p.add_argument('step')
    p = sub.add_parser('run', parents=read)
    p.add_argument('n', type=int)
    p = sub.add_parser('graph', parents=read)
    p.add_argument('--mermaid', action='store_true', help='one Mermaid flowchart per stage instead of the node list')
    p.add_argument('--out', metavar='DIR', help='write DIR/graph.json (what --json prints) and DIR/graph.md (what '
                                                '--mermaid prints) instead of printing the graph')
    p = sub.add_parser('log', parents=read)
    which = p.add_mutually_exclusive_group()
    which.add_argument('--run', type=int, metavar='N', help='the commits of run N: after the run before it, up to its '
                                                            'last step commit (the newest run: up to the tip); with '
                                                            '[git] run_commits = "steps" from its first step commit '
                                                            'to its last (README: the commits of a run)')
    which.add_argument('--range', metavar='A..B', help='the commits B reaches and A does not, as git log A..B')
    p = sub.add_parser('verify', parents=read)
    p.add_argument('step', nargs='?', help='a step: its recorded commit (or --sha)')
    p.add_argument('--sha', help='check this commit as the step\'s, as done would')
    which = p.add_mutually_exclusive_group()
    which.add_argument('--run', type=int, metavar='N', help='the commits of run N: after the run before it, up to its '
                                                            'last step commit (the newest run: up to the tip); with '
                                                            '[git] run_commits = "steps" from its first step commit '
                                                            'to its last (README: the commits of a run)')
    which.add_argument('--range', metavar='A..B', help='the commits B reaches and A does not, as git log A..B')
    p.add_argument('--record', action='store_true', help='add a verify event with the summary to events.jsonl (the '
                                                         'only write verify makes)')
    p.add_argument('--by', metavar='WHO', default='', help='who verifies, for the event of --record')
    p = sub.add_parser('times', parents=read)
    p.add_argument('--run', type=int, metavar='N', help='only the steps of run N')
    p.add_argument('--by-kind', action='store_true', help='per kind: the median ratio of actual to estimated time '
                                                          'and its range')
    p.add_argument('--remaining', action='store_true', help='the open steps\' remaining time, per open run and in '
                                                            'total: the kinds\' median ratios times the estimates')
    p.add_argument('--source', choices=TIME_SOURCES, help='take actual times only from events.jsonl (start to done) '
                                                          'or only from git (the gap from the commit before); '
                                                          'default: events, else git')
    p = sub.add_parser('status', parents=read)
    p.add_argument('--run', type=int, metavar='N', help='describe run N instead of the next run (the first run with a '
                                                        'step that is open, in progress or waits)')
    p.add_argument('--source', choices=TIME_SOURCES, help='take actual times only from events.jsonl or only from git, '
                                                          'as times does; default: events, else git')
    p = sub.add_parser('decisions', parents=read)
    p.add_argument('--open', action='store_true', help='only the open decisions (the question queue)')
    p = sub.add_parser('snapshot', parents=[quiet])
    p.add_argument('label', help='a word for the snapshot: the commit message of the plan history (vcs nested-git), '
                                 'or the copy\'s name .history/<date>-<time>-<label> (vcs none)')
    p.add_argument('--init-repo', action='store_true', help='first start the plan history: git init in the plan '
                                                            'folder and a .gitignore (.history/, .DS_Store)')
    p = sub.add_parser('init', parents=[quiet])
    p.add_argument('dir', nargs='?', metavar='DIR', help='the new plan folder, created when missing; it must be empty '
                                                         '(default: the --plan folder, else ./plan)')
    p = sub.add_parser('doctor', parents=read)
    p = sub.add_parser('agents-md', parents=read)
    p = sub.add_parser('diff', parents=read)
    p.add_argument('a', nargs='?', metavar='A', help='a snapshot (sha, HEAD~1, ...); default: the last one')
    p.add_argument('b', nargs='?', metavar='B', help='another snapshot; default: the files now')
    p.add_argument('--run', type=int, metavar='N', help='the change during run N (its span from events.jsonl)')
    how = p.add_mutually_exclusive_group()
    how.add_argument('--stat', action='store_true', help='the changed step ids and other files (the default)')
    how.add_argument('--full', action='store_true', help='also the whole diff')
    for name, text in command_help().items():          # each command's -h says what it does, as the main help does
        if name in sub.choices:
            sub.choices[name].description = text
    return ap


_PARSER = None


def cli_parser():
    """parser(), built once per process and reused: parsing does not change it, and main() may run many times in one
    process (the tests call it in process; building the parser costs about a millisecond)."""
    global _PARSER
    if _PARSER is None:
        _PARSER = parser()
    return _PARSER


def internal_error(e):
    """The one line main() prints for an exception no command expects (a defect of plan.py): its type, its message
    and the line of plan.py where it happened."""
    here = [f for f in traceback.extract_tb(e.__traceback__) if os.path.abspath(f.filename) == os.path.abspath(
        __file__)]
    place = f' (plan.py line {here[-1].lineno}, in {here[-1].name})' if here else ''
    return f'plan.py: internal error: {type(e).__name__}: {e}{place}; please report it'


def main(argv=None):
    """Run one command; returns its exit code (2 for a usage error, as argparse reports it on stderr). Results and
    diagnostics are written as UTF-8 whatever the locale says. An exception no command expects prints one line
    (internal_error) and exits 4, never 1 (findings), so a script can tell a defect of the tool from findings."""
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, 'reconfigure') and (stream.encoding or '').lower().replace('-', '') != 'utf8':
            stream.reconfigure(encoding='utf-8', errors=stream.errors)
    try:
        args = cli_parser().parse_args(argv)
    except SystemExit as e:            # argparse: a usage error (2), or -h (0)
        return e.code if isinstance(e.code, int) else EXIT_OK
    try:
        if args.json and args.cmd not in READ_COMMANDS:
            raise Fatal(EXIT_USAGE, f'{args.cmd} has no --json output (the read commands have it: '
                                    f'{", ".join(READ_COMMANDS)})')
        if args.cmd in SETUP_COMMANDS:
            return SETUP_COMMANDS[args.cmd](args)
        root = find_plan_dir(args.plan)
        cfg = load_config(args.config, root)
        if args.cmd != 'check' and not args.json:
            for f in cfg.findings:     # with --json they are the envelope's warnings
                print(f.line(), file=sys.stderr)
        return COMMANDS[args.cmd](Plan(root, cfg), args)
    except Fatal as e:
        print(e.msg if e.plain else f'plan.py: {e.msg}', file=sys.stderr)
        return e.code
    except OSError as e:               # a file the command needs cannot be written (or read): the environment
        why = e.strerror or str(e)
        print(f'plan.py: {args.cmd}: {why[:1].lower()}{why[1:]}' + (f': {e.filename}' if e.filename else '') +
              (f' -> {e.filename2}' if e.filename2 else ''), file=sys.stderr)
        return EXIT_ENV
    except Exception as e:             # a defect of plan.py: one line, and an exit code that is no finding
        print(internal_error(e), file=sys.stderr)
        return EXIT_ENV


if __name__ == '__main__':
    sys.exit(main())
