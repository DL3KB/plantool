#!/usr/bin/env python3
"""The plan as small files: check it, ask it, brief a step, draw its graph.

Layout (default plan dir: ../plan next to this tools/ folder; see plan/README.md):
  decisions.toml   every decision once ([[decision]]: id, value, status, meaning, ...)
  rules.md, own-calls.md ('## OC-<n> <title>' sections), data.md, mockups.md, checklists/*.md
  stages/*.toml    [[stage]] and [[run]] tables; stages/order.toml: order = [...]
  done.toml        [[step]] entries for steps finished before the conversion
  steps/<id>.md    one step each: TOML front matter between '+++' lines, then its text
  notes.json       the old plan's add-on notes (written by 'notes'), for the coverage check
  dropped*.md      add-on notes deliberately not carried over: '- <note id>: <reason>' (one file per writer)
  history.md       answers and run results in order (orchestrator only)

Commands (python3 -I plan.py <command> -h for details):
  check [--stage K] [--scan FILE ...]   validate everything; exit 1 on errors
  ready [--all]                         open steps whose dependencies are done, in run order
  brief <step>                          what a build agent reads: the step, its decisions' binding values, its own calls
  done <step> <sha>                     mark a step done (front matter + change log)
  who <path>                            steps allowed to change a repo path
  affects <id>                          steps that use a decision, an own call (OC-n) or depend on a step
  deps <step>                           upstream and downstream steps
  run <n>                               the steps of a run in order
  graph [--out DIR]                     graph.json + graph.md (Mermaid per stage, indexes, hours)
  snapshot <label>                      copy the plan into .history/ before edits
  notes <old-plan.md>                   list the old plan's add-on notes into notes.json
Stdlib only (tomllib needs Python 3.11+).
"""
import argparse
import datetime
import json
import os
import re
import shutil
import sys
import tomllib

HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_PLAN = os.path.normpath(os.path.join(HERE, '..', 'plan'))
REPO = ''

STEP_KINDS = {'build', 'refresh', 'review', 'apk', 'docs', 'stage-end'}
STEP_STATUS = {'open', 'done', 'dropped'}
DONE_STATUS = {'done', 'in_progress', 'dropped'}
DECISION_STATUS = {'binding', 'superseded', 'open', 'orchestrator', 'info'}
STEP_FIELDS = {
    'id': str, 'title': str, 'stage': str, 'run': int, 'kind': str, 'status': str, 'commit': str, 'hours': list,
    'depends_on': list, 'needs': list, 'decisions': list, 'own_calls': list, 'merged_notes': list, 'scenes': str,
    'may_change': list, 'tests': list, 'playmode': bool, 'stop_rules': list,
}
OPTIONAL_STEP_FIELDS = {'look': str}
FM_RE = re.compile(r'\A\+\+\+[ \t]*\n(.*?)\n\+\+\+[ \t]*\n?(.*)\Z', re.S)
LETTERS_RE = re.compile(r'^[a-e](\+[a-e])*$')
NOTE_RE = re.compile(r'^(\s*)- (?:\*\*)?From\s+([^:]{1,80}?)(?:\*\*)?:')
OWN_CALL_HEAD = re.compile(r'^## OC-(\d+)\b(.*)$', re.M)
OWN_CALL_MENTION = re.compile(r'\b[Oo]wn calls? (\d+)(?:\s*(?:,|and|und)\s*(\d+))*')
STEP_MENTION = re.compile(r'(?<![\w/.-])(C-\d+[a-z]?)(?![\w-])')
IGNORE = 'plan-check: ignore'


# ---------------------------------------------------------------- loading

class Plan:
    def __init__(self, root):
        self.root = root
        self.errors, self.warnings = [], []
        self.decisions, self.aliases = {}, {}
        self.steps, self.done = {}, {}
        self.stages, self.runs, self.order = {}, {}, []
        self.own_calls = {}
        self.notes = []
        self.dropped = {}
        self._load()

    def err(self, msg):
        self.errors.append(msg)

    def warn(self, msg):
        self.warnings.append(msg)

    def path(self, *p):
        return os.path.join(self.root, *p)

    def _toml(self, path):
        try:
            with open(path, 'rb') as f:
                return tomllib.load(f)
        except FileNotFoundError:
            return None
        except tomllib.TOMLDecodeError as e:
            self.err(f'{os.path.relpath(path, self.root)}: TOML error: {e}')
            return None

    def _load(self):
        d = self._toml(self.path('decisions.toml')) or {}
        for e in d.get('decision', []):
            i = e.get('id')
            if not i:
                self.err(f'decisions.toml: an entry without id: {e}')
                continue
            if i in self.decisions:
                self.err(f'decisions.toml: duplicate id {i}')
            self.decisions[i] = e
            for a in e.get('aliases', []) or []:
                self.aliases[a] = i
        dn = self._toml(self.path('done.toml')) or {}
        for e in dn.get('step', []):
            if e.get('id'):
                if e['id'] in self.done:
                    self.err(f'done.toml: duplicate id {e["id"]}')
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
                        self.err(f'stages/{fn}: duplicate stage {s.get("id")}')
                    self.stages[s.get('id')] = dict(s, _file=fn)
                for r in t.get('run', []):
                    if r.get('id') in self.runs:
                        self.err(f'stages/{fn}: duplicate run {r.get("id")}')
                    self.runs[r.get('id')] = dict(r, _file=fn)
        st = self.path('steps')
        if os.path.isdir(st):
            for fn in sorted(os.listdir(st)):
                if not fn.endswith('.md'):
                    continue
                p = os.path.join(st, fn)
                text = open(p, encoding='utf-8').read()
                m = FM_RE.match(text)
                if not m:
                    self.err(f'steps/{fn}: no +++ front matter at the top')
                    continue
                try:
                    fm = tomllib.loads(m.group(1))
                except tomllib.TOMLDecodeError as e:
                    self.err(f'steps/{fn}: front matter TOML error: {e}')
                    continue
                fm['_file'] = fn
                fm['_body'] = m.group(2)
                sid = fm.get('id')
                if sid != fn[:-3]:
                    self.err(f'steps/{fn}: id {sid!r} does not match the file name')
                if sid in self.steps:
                    self.err(f'steps/{fn}: duplicate id {sid}')
                self.steps[sid] = fm
        oc = self.path('own-calls.md')
        if os.path.exists(oc):
            text = open(oc, encoding='utf-8').read()
            heads = list(OWN_CALL_HEAD.finditer(text))
            for i, h in enumerate(heads):
                end = heads[i + 1].start() if i + 1 < len(heads) else len(text)
                n = int(h.group(1))
                if n in self.own_calls:
                    self.err(f'own-calls.md: OC-{n} twice')
                self.own_calls[n] = text[h.start():end].strip()
        nj = self.path('notes.json')
        if os.path.exists(nj):
            self.notes = json.load(open(nj, encoding='utf-8'))
        for fn in sorted(os.listdir(self.root)) if os.path.isdir(self.root) else []:
            if not (fn.startswith('dropped') and fn.endswith('.md')):
                continue
            for line in open(self.path(fn), encoding='utf-8'):
                m = re.match(r'^- (.+?#\d+):\s*(.+)$', line.strip())
                if m:
                    if m.group(1) in self.dropped:
                        self.err(f'{fn}: note {m.group(1)} dropped twice')
                    self.dropped[m.group(1)] = m.group(2)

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

    def decision_value_letters(self, did):
        v = str(self.decisions[did].get('value', '')).strip().replace(' ', '')
        return set(v.split('+')) if LETTERS_RE.match(v) else None

    def mention_regex(self):
        ids = sorted(set(self.decisions) | set(self.aliases), key=len, reverse=True)
        if not ids:
            return None
        alt = '|'.join(re.escape(i) for i in ids)
        return re.compile(r'(?<![\w/.-])(' + alt + r')\s+([a-e](?:\s*(?:\+|and|und|or|oder|,|/)\s*[a-e])*)(?![\w-])')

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

def scan_text(plan, where, text, rx, used=None):
    """Decision mentions against their binding values; leftover add-on notes; own calls; step ids."""
    for ln, line in enumerate(text.splitlines(), 1):
        if IGNORE in line:
            continue
        if NOTE_RE.match(line):
            plan.err(f'{where}:{ln}: an appended „From …“ note: work it into the text instead')
        if rx:
            for m in rx.finditer(line):
                did = plan.aliases.get(m.group(1), m.group(1))
                # single letters only: the a/d/e inside „and“, „und“, „oder“ are connectors, not answers
                letters = set(re.findall(r'(?<![A-Za-z])[a-e](?![A-Za-z])', m.group(2)))
                e = plan.decisions[did]
                st = e.get('status')
                if st == 'superseded':
                    plan.err(f'{where}:{ln}: mentions „{m.group(0).strip()}“ but {did} is superseded'
                             f' (by {e.get("superseded_by") or "?"})')
                    continue
                allowed = plan.decision_value_letters(did)
                if allowed is not None and not letters <= allowed:
                    plan.err(f'{where}:{ln}: mentions „{m.group(0).strip()}“ but {did} = {e.get("value")} ({st})')
                if used is not None:
                    used.add(did)
        for m in OWN_CALL_MENTION.finditer(line):
            for g in m.groups():
                if g and plan.own_calls and int(g) not in plan.own_calls:
                    plan.err(f'{where}:{ln}: own call {g} does not exist in own-calls.md')
        for m in STEP_MENTION.finditer(line):
            if plan.steps or plan.done:
                if m.group(1) not in plan.all_ids():
                    plan.warn(f'{where}:{ln}: mentions {m.group(1)}, which is neither a step file nor in done.toml')


def cmd_check(plan, args):
    rx = plan.mention_regex()
    # decisions
    for did, e in plan.decisions.items():
        for f in ('value', 'status', 'meaning', 'date'):
            if not str(e.get(f, '')).strip():
                plan.err(f'decisions.toml {did}: missing {f}')
        if e.get('status') not in DECISION_STATUS:
            plan.err(f'decisions.toml {did}: status {e.get("status")!r} not in {sorted(DECISION_STATUS)}')
        if e.get('status') == 'superseded' and e.get('superseded_by') not in plan.decisions:
            plan.err(f'decisions.toml {did}: superseded_by {e.get("superseded_by")!r} is not a decision')
    # done.toml
    for sid, e in plan.done.items():
        if e.get('status', 'done') not in DONE_STATUS:
            plan.err(f'done.toml {sid}: status {e.get("status")!r}')
        if sid in plan.steps:
            plan.err(f'{sid}: both in done.toml and steps/')
    # stages and runs
    if not plan.order:
        plan.warn('stages/order.toml: no order list')
    run_of = {}
    for rid, r in plan.runs.items():
        if r.get('stage') not in plan.stages:
            plan.err(f'stages/{r["_file"]}: run {rid} has unknown stage {r.get("stage")!r}')
        for s in r.get('steps', []):
            if s not in plan.all_ids():
                plan.err(f'stages/{r["_file"]}: run {rid} lists {s}, which has no step file and no done.toml entry')
            if s in run_of:
                plan.err(f'{s}: in run {run_of[s]} and run {rid}')
            run_of[s] = rid
    for sid in plan.done:
        if sid not in run_of:
            plan.warn(f'done.toml {sid}: in no run')
    # steps
    only = set(args.stage or [])
    for sid, e in plan.steps.items():
        if only and e.get('stage') not in only:
            continue
        where = f'steps/{e["_file"]}'
        for f, t in STEP_FIELDS.items():
            if f not in e:
                plan.err(f'{where}: missing field {f}')
            elif not isinstance(e[f], t):
                plan.err(f'{where}: field {f} should be {t.__name__}')
        for f, t in OPTIONAL_STEP_FIELDS.items():
            if f in e and not isinstance(e[f], t):
                plan.err(f'{where}: field {f} should be {t.__name__}')
        known = set(STEP_FIELDS) | set(OPTIONAL_STEP_FIELDS) | {'_file', '_body'}
        for f in e:
            if f not in known:
                plan.warn(f'{where}: unknown field {f}')
        if e.get('kind') not in STEP_KINDS:
            plan.err(f'{where}: kind {e.get("kind")!r} not in {sorted(STEP_KINDS)}')
        if e.get('status') not in STEP_STATUS:
            plan.err(f'{where}: status {e.get("status")!r} not in {sorted(STEP_STATUS)}')
        if e.get('status') == 'done' and not e.get('commit'):
            plan.err(f'{where}: done without a commit')
        h = e.get('hours')
        if isinstance(h, list) and (len(h) != 2 or not all(isinstance(x, (int, float)) for x in h) or h[0] > h[1]):
            plan.err(f'{where}: hours must be [low, high]')
        if run_of.get(sid) != e.get('run'):
            plan.err(f'{where}: run = {e.get("run")} but the stages list it in run {run_of.get(sid)}')
        r = plan.runs.get(e.get('run'))
        if r and r.get('stage') != e.get('stage'):
            plan.err(f'{where}: stage {e.get("stage")} but run {e.get("run")} belongs to {r.get("stage")}')
        for d in e.get('depends_on', []):
            if d not in plan.all_ids():
                plan.err(f'{where}: depends_on {d} is unknown')
        if sid in plan.upstream(sid):
            plan.err(f'{where}: depends on itself through a cycle')
        for d in e.get('decisions', []):
            did = plan.aliases.get(d, d)
            if did not in plan.decisions:
                plan.err(f'{where}: decision {d} is not in decisions.toml')
            elif plan.decisions[did].get('status') == 'superseded':
                plan.err(f'{where}: uses superseded decision {d} (by {plan.decisions[did].get("superseded_by")})')
        for n in e.get('own_calls', []):
            if plan.own_calls and n not in plan.own_calls:
                plan.err(f'{where}: own call {n} is not in own-calls.md')
        note_ids = {n['id'] for n in plan.notes}
        for n in e.get('merged_notes', []):
            if plan.notes and n not in note_ids:
                plan.err(f'{where}: merged note {n} is not in notes.json')
        if e.get('kind') == 'build' and e.get('status') == 'open' and not e.get('may_change'):
            plan.warn(f'{where}: an open build step without may_change')
        used = set()
        scan_text(plan, where, e.get('_body', ''), rx, used)
        for s in e.get('stop_rules', []):
            scan_text(plan, where + ' (stop_rules)', s, rx, used)
        missing = sorted(used - {plan.aliases.get(d, d) for d in e.get('decisions', [])})
        if missing:
            plan.warn(f'{where}: the text names {", ".join(missing)}; add to front matter decisions')
    # every add-on note carried over or dropped with a reason
    if plan.notes:
        merged = {}
        for sid, e in plan.steps.items():
            for n in e.get('merged_notes', []):
                merged.setdefault(n, []).append(sid)
        for n in plan.notes:
            if only and n.get('stage') not in only:
                continue
            if n['id'] not in merged and n['id'] not in plan.dropped:
                plan.err(f'note {n["id"]} ({n["source"]}, old line {n["line"]}): neither merged nor in a dropped*.md')
            if n['id'] in merged and n['id'] in plan.dropped:
                plan.err(f'note {n["id"]}: merged into {merged[n["id"]]} and dropped')
    # the other plan files and extra files
    for rel in ['rules.md', 'own-calls.md', 'data.md', 'mockups.md']:
        p = plan.path(rel)
        if os.path.exists(p):
            scan_text(plan, rel, open(p, encoding='utf-8').read(), rx)
        elif not only:
            plan.warn(f'{rel} is missing')
    cl = plan.path('checklists')
    if os.path.isdir(cl):
        for fn in sorted(os.listdir(cl)):
            if fn.endswith('.md'):
                scan_text(plan, f'checklists/{fn}', open(os.path.join(cl, fn), encoding='utf-8').read(), rx)
    for f in args.scan or []:
        scan_text(plan, f, open(f, encoding='utf-8').read(), rx)
    for w in plan.warnings:
        print('warning:', w)
    for e in plan.errors:
        print('ERROR:', e)
    print(f'{len(plan.steps)} step files, {len(plan.done)} done entries, {len(plan.decisions)} decisions, '
          f'{len(plan.runs)} runs, {len(plan.own_calls)} own calls, {len(plan.notes)} notes; '
          f'{len(plan.errors)} errors, {len(plan.warnings)} warnings')
    return 1 if plan.errors else 0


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
        line = f'{mark} {sid:12} run {e.get("run")}  {e.get("title")}  ({e.get("hours", ["?", "?"])[0]}-{e.get("hours", ["?", "?"])[-1]} h)'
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
    e = plan.steps.get(args.step)
    if not e:
        print(f'no step file for {args.step}', file=sys.stderr)
        return 1
    print(f'# Brief for {args.step}: {e.get("title")}  (stage {e.get("stage")}, run {e.get("run")}, {e.get("kind")}, '
          f'status {e.get("status")})')
    print('\nBinding for every step: plan/rules.md. This brief and rules.md win over anything else.')
    print(f'Hours: {e.get("hours")}   Scenes: {e.get("scenes")}   PlayMode classes needed: {e.get("playmode")}')
    if e.get('needs'):
        print('Outside prerequisites: ' + '; '.join(e['needs']))
    print('\n## Depends on')
    for d in e.get('depends_on', []) or ['(nothing)']:
        if d == '(nothing)':
            print('- nothing')
            continue
        c = (plan.steps.get(d) or plan.done.get(d) or {}).get('commit', '')
        print(f'- {d} {plan.title(d)}: {plan.status(d)}{" at " + c if c else ""}')
    print('\n## Decisions this step relies on (binding values)')
    ids = list(e.get('decisions', []))
    if not ids:
        print('- none named')
    for d in ids:
        did = plan.aliases.get(d, d)
        x = plan.decisions.get(did)
        if not x:
            print(f'- {d}: UNKNOWN (not in decisions.toml)')
            continue
        print(f'- {did} = {x.get("value")} ({x.get("status")}, {x.get("date")}): {x.get("meaning")}')
    if e.get('own_calls'):
        print('\n## Own calls')
        for n in e['own_calls']:
            print(plan.own_calls.get(n, f'## OC-{n}: MISSING in own-calls.md'))
            print()
    print('\n## May change')
    for g in e.get('may_change', []) or ['(nothing listed)']:
        print(f'- {g}')
    print('\n## Tests\n' + ('\n'.join(f'- {t}' for t in e.get('tests', [])) or '- none listed'))
    print('\n## Stop rules\n' + ('\n'.join(f'- {s}' for s in e.get('stop_rules', [])) or '- none beyond rules.md'))
    if e.get('look'):
        print('\n## Look checkpoint\n' + e['look'])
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
    text = open(p, encoding='utf-8').read()
    text = set_front_field(text, 'status', 'done')
    text = set_front_field(text, 'commit', args.sha)
    today = datetime.date.today().isoformat()
    text = append_change_log(text, f'- {today}: done at {args.sha}' + (f' ({args.note})' if args.note else ''))
    open(p, 'w', encoding='utf-8').write(text)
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


def cmd_who(plan, args):
    p = args.path
    if REPO and p.startswith(REPO + '/'):
        p = p[len(REPO) + 1:]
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
    m = re.match(r'^(?:OC-)?(\d+)$', x)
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
    elif m and x.startswith('OC-'):
        n = int(m.group(1))
        print(plan.own_calls.get(n, f'OC-{n} missing').split('\n')[0])
        for sid in plan.ordered_step_ids():
            e = plan.steps.get(sid)
            if e and n in e.get('own_calls', []):
                print(f'  {sid:12} {e.get("status"):6} run {e.get("run")}  {e.get("title")}')
    elif x in plan.all_ids():
        for s in plan.downstream(x):
            print(f'  {s:12} {plan.status(s):6} {plan.title(s)}')
    else:
        print(f'{x}: not a decision, own call (OC-n) or step')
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
    print(f'Run {args.n} ({r.get("stage")}): {r.get("title")}')
    lo = hi = 0.0
    for s in r.get('steps', []):
        e = plan.steps.get(s) or plan.done.get(s) or {}
        h = e.get('hours') or [0, 0]
        lo, hi = lo + h[0], hi + h[1]
        print(f'  {s:12} {plan.status(s):11} {e.get("kind", ""):9} {h[0]}-{h[1]} h  {e.get("title", "")}'
              f'{"  scenes: " + e["scenes"] if e.get("scenes") and e.get("scenes") != "none" else ""}')
    print(f'  hours {lo:g}-{hi:g}')
    for i, lens in enumerate(r.get('review', []), 1):
        print(f'  review lens {i}: {lens}')
    if r.get('look'):
        print(f'  look checkpoint: {r["look"]}')
    return 0


def node(s):
    return re.sub(r'[^A-Za-z0-9]', '_', s)


def cmd_graph(plan, args):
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
        for n in e.get('own_calls', []) or []:
            edges.append({'from': f'OC-{n}', 'to': sid, 'type': 'own_call'})
        for g in e.get('may_change', []) or []:
            edges.append({'from': sid, 'to': 'file:' + g, 'type': 'changes'})
        for t in e.get('tests', []) or []:
            edges.append({'from': 'test:' + t, 'to': sid, 'type': 'tests'})
    for did, d in plan.decisions.items():
        nodes.append({'id': did, 'type': 'decision', 'value': d.get('value'), 'status': d.get('status'),
                      'meaning': d.get('meaning')})
    for n in plan.own_calls:
        nodes.append({'id': f'OC-{n}', 'type': 'own_call', 'title': plan.own_calls[n].split('\n')[0][3:].strip()})
    json.dump({'nodes': nodes, 'edges': edges}, open(os.path.join(out, 'graph.json'), 'w', encoding='utf-8'),
              ensure_ascii=False, indent=1)
    md = ['# Plan graph (generated by tools/plan.py graph; do not edit)', '']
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
    md.append('## Own calls → steps')
    for n in sorted(plan.own_calls):
        users = [s for s, e in plan.steps.items() if n in e.get('own_calls', [])]
        if users:
            md.append(f'- OC-{n}: {", ".join(sorted(users))}')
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
    open(os.path.join(out, 'graph.md'), 'w', encoding='utf-8').write('\n'.join(md) + '\n')
    print(f'wrote {out}/graph.json ({len(nodes)} nodes, {len(edges)} edges) and graph.md')
    return 0


def cmd_snapshot(plan, args):
    stamp = datetime.datetime.now().strftime('%Y%m%d-%H%M%S')
    dst = plan.path('.history', f'{stamp}-{re.sub(r"[^A-Za-z0-9_.-]", "_", args.label)}')
    shutil.copytree(plan.root, dst, ignore=shutil.ignore_patterns('.history', 'graph', 'archive'))
    print(dst)
    return 0


def cmd_notes(plan, args):
    lines = open(args.old, encoding='utf-8').read().splitlines()
    start = 0
    if args.from_heading:
        for i, l in enumerate(lines):
            if l.startswith(args.from_heading):
                start = i
                break
        else:
            print(f'heading {args.from_heading!r} not found', file=sys.stderr)
            return 1
    owner, stage, count, out = '(top)', 'global', {}, []
    i = 0  # owners and stages are tracked from the top; notes are collected from `start` on
    while i < len(lines):
        l = lines[i]
        m = re.match(r'^- \*\*(C-\d+[a-z]?)\b', l)
        if m:
            owner = m.group(1)
        elif re.match(r'^- \*\*(Stage K\d review|Run \d+ review)', l):
            owner = re.match(r'^- \*\*(Stage K\d review|Run \d+ review)', l).group(1)
        elif re.match(r'^#{2,4} ', l):
            owner = l.lstrip('#').strip()
            sm = re.match(r'^### Stage (K\d)', l)
            if sm:
                stage = sm.group(1)
            elif l.startswith('## '):
                stage = 'global'
        nm = NOTE_RE.match(l) if i >= start else None
        if nm:
            indent = len(nm.group(1))
            body = [l]
            j = i + 1
            while j < len(lines):
                nxt = lines[j]
                if not nxt.strip():
                    break
                lead = len(nxt) - len(nxt.lstrip())
                if lead <= indent:
                    break
                body.append(nxt)
                j += 1
            count[owner] = count.get(owner, 0) + 1
            out.append({'id': f'{owner.split(" ")[0] if owner.startswith("C-") else owner}#{count[owner]}',
                        'owner': owner, 'stage': stage, 'line': i + 1, 'source': 'From ' + nm.group(2).strip(),
                        'text': '\n'.join(body)})
            i = j
            continue
        i += 1
    dst = args.out or plan.path('notes.json')
    json.dump(out, open(dst, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    print(f'{len(out)} notes from line {start + 1} -> {dst}')
    for n in out:
        print(f'  {n["id"]:28} {n["stage"]:6} line {n["line"]:5} {n["source"]}')
    return 0


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--plan', default=DEFAULT_PLAN, help='plan folder (default: %(default)s)')
    sub = ap.add_subparsers(dest='cmd', required=True)
    p = sub.add_parser('check')
    p.add_argument('--stage', action='append', help='only check the steps (and notes) of this stage; repeatable')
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
    p = sub.add_parser('notes')
    p.add_argument('old')
    p.add_argument('--from-heading', default='#### Run 7')
    p.add_argument('--out')
    args = ap.parse_args()
    plan = Plan(args.plan)
    fn = {'check': cmd_check, 'ready': cmd_ready, 'brief': cmd_brief, 'done': cmd_done, 'who': cmd_who,
          'affects': cmd_affects, 'deps': cmd_deps, 'run': cmd_run, 'graph': cmd_graph, 'snapshot': cmd_snapshot,
          'notes': cmd_notes}[args.cmd]
    sys.exit(fn(plan, args))


if __name__ == '__main__':
    main()
