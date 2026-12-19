#!/usr/bin/env python3
"""convert/notes.py: the one-time conversion helper for add-on notes, moved out of plan.py with its behaviour.

An old single-file plan may carry add-on notes: list items such as '- From <somewhere>: <text>' appended under the
part they amend. When such a plan is split into step files, every note is either worked into a step's text (the step
lists the note's id in its merged_notes field) or dropped with a reason in a dropped*.md file of the plan folder
('- <note id>: <reason>', one file per writer). plan.py itself knows nothing of notes.

  notes OLD.md [--from-heading TEXT] [--out FILE]   list the old plan's notes into <plan folder>/notes.json
  check [--stage S ...]                              every note merged or dropped, none both; exit 1 on errors

A note belongs to the last owner above it: a step line ('- **<step id> ...', --step-id), another owner line
(--owner-line, group 1), or else the last heading of level 2 to 4; --stage-heading (group 1) sets the stage, a level-2
heading sets it back to 'global'. Notes are collected from the first line that starts with --from-heading (default:
the top); owners and stages are tracked from the top. A note's id is '<owner>#<n>' (a heading owner that starts with
a step id: that id).
Options: --plan DIR (default: the working directory). Python 3.11+, standard library only. A file that is not valid
UTF-8, JSON (notes.json) or TOML (a step's front matter) stops the command with one line '<file>:<line>:<col>:
<message>' on stderr and exit 2; a file that cannot be read exits 2 too.
"""
import sys

if sys.version_info < (3, 11):
    sys.stderr.write('notes.py needs Python 3.11+, found %d.%d.%d\n' % tuple(sys.version_info[:3]))
    sys.exit(4)

import argparse  # noqa: E402  (after the version gate on purpose)
import json  # noqa: E402
import os  # noqa: E402
import re  # noqa: E402
import stat  # noqa: E402
import tomllib  # noqa: E402

NOTE_RE = re.compile(r'^(\s*)- (?:\*\*)?From\s+([^:]{1,80}?)(?:\*\*)?:')
FM_RE = re.compile(r'\A\ufeff?\+\+\+[ \t]*\n(.*?)\n\+\+\+[ \t]*\n?(.*)\Z', re.S)   # read_text gives '\n' line ends
DROPPED_RE = re.compile(r'^- (.+?#\d+):\s*(.+)$')
STEP_ID = r'[A-Z][A-Za-z]*-\d+[a-z]?'
OWNER_LINE = r'^- \*\*((?:Stage|Run) \S+ review)'
STAGE_HEADING = r'^### Stage (\S+)'


TOML_PLACE = re.compile(r'(.*) \(at (?:line (\d+), column (\d+)|end of document)\)', re.S)


class Malformed(Exception):
    """A file that cannot be read, or is not valid UTF-8, JSON or TOML: main() prints line on stderr, exit 2."""

    def __init__(self, line):
        super().__init__(line)
        self.line = line


def read_text(path, rel):
    """A file's text (UTF-8), with its line ends read as Python's text files read them ('\\r\\n' and '\\r' become
    '\\n', as plan.py reads them); Malformed with the place of the first byte that is not UTF-8."""
    try:
        with open(path, 'rb') as f:
            data = f.read()
    except OSError as e:
        raise Malformed(f'notes.py: {rel}: cannot read it ({e.strerror})') from None
    try:
        return data.decode('utf-8').replace('\r\n', '\n').replace('\r', '\n')
    except UnicodeDecodeError as e:
        start = data.rfind(b'\n', 0, e.start) + 1
        line, col = data.count(b'\n', 0, e.start) + 1, len(data[start:e.start].decode()) + 1
        raise Malformed(f'{rel}:{line}:{col}: not valid UTF-8 (byte 0x{data[e.start]:02x})') from None


def parse_json(text, rel):
    try:
        return json.loads(text)
    except json.JSONDecodeError as e:
        raise Malformed(f'{rel}:{e.lineno}:{e.colno}: not valid JSON: {e.msg}') from None


def parse_toml(text, rel, first_line=1):
    """tomllib.loads(text), or Malformed with the line and column of the error (plan.py's parse_toml)."""
    try:
        return tomllib.loads(text)
    except tomllib.TOMLDecodeError as e:
        msg, line, col = getattr(e, 'msg', None), getattr(e, 'lineno', None), getattr(e, 'colno', None)   # 3.14+
        m = TOML_PLACE.fullmatch(str(e))
        if m and line is None:
            if m.group(2):
                line, col = int(m.group(2)), int(m.group(3))
            else:
                src = text.replace('\r\n', '\n')
                line, col = src.count('\n') + 1, len(src) - src.rfind('\n')
        if not isinstance(msg, str):
            msg = m.group(1) if m else str(e)
        raise Malformed(f'{rel}:{(line or 1) + first_line - 1}:{col or 1}: not valid TOML: {msg}') from None


def write_text_atomic(path, text):
    """Write text (UTF-8) to path through a temporary file in the same folder: written, flushed and fsynced, then
    os.replace (plan.py's write_text_atomic). The new file keeps the old one's permissions."""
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


def cmd_notes(args):
    lines = read_text(args.old, args.old).splitlines()
    start = 0
    if args.from_heading:
        for i, line in enumerate(lines):
            if line.startswith(args.from_heading):
                start = i
                break
        else:
            print(f'heading {args.from_heading!r} not found', file=sys.stderr)
            return 1
    step_line = re.compile(r'^- \*\*(' + args.step_id + r')\b')
    owner_line, stage_heading = re.compile(args.owner_line), re.compile(args.stage_heading)
    step_id = re.compile(args.step_id)
    owner, stage, count, out = '(top)', 'global', {}, []
    i = 0  # owners and stages are tracked from the top; notes are collected from `start` on
    while i < len(lines):
        line = lines[i]
        m = step_line.match(line)
        om = owner_line.match(line)
        if m:
            owner = m.group(1)
        elif om:
            owner = om.group(1)
        elif re.match(r'^#{2,4} ', line):
            owner = line.lstrip('#').strip()
            sm = stage_heading.match(line)
            if sm:
                stage = sm.group(1)
            elif line.startswith('## '):
                stage = 'global'
        nm = NOTE_RE.match(line) if i >= start else None
        if nm:
            indent = len(nm.group(1))
            body = [line]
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
            out.append({'id': f'{owner.split(" ")[0] if step_id.match(owner) else owner}#{count[owner]}',
                        'owner': owner, 'stage': stage, 'line': i + 1, 'source': 'From ' + nm.group(2).strip(),
                        'text': '\n'.join(body)})
            i = j
            continue
        i += 1
    dst = args.out or os.path.join(args.plan, 'notes.json')
    write_text_atomic(dst, json.dumps(out, ensure_ascii=False, indent=1))
    print(f'{len(out)} notes from line {start + 1} -> {dst}')
    for n in out:
        print(f'  {n["id"]:28} {n["stage"]:6} line {n["line"]:5} {n["source"]}')
    return 0


def load(plan):
    """(notes, dropped, steps, errors) of a plan folder: notes.json, the dropped*.md files and the step files.
    Malformed for the first file that is not valid UTF-8, JSON or TOML, and for a notes.json that is not an array of
    notes (objects with an id, a source and a line)."""
    errors, notes, dropped, steps = [], [], {}, {}
    nj = os.path.join(plan, 'notes.json')
    if os.path.exists(nj):
        notes = parse_json(read_text(nj, 'notes.json'), 'notes.json')
        if not isinstance(notes, list) or not all(isinstance(n, dict) and isinstance(n.get('id'), str)
                                                  and 'source' in n and 'line' in n for n in notes):
            raise Malformed('notes.json:1:1: not an array of notes (objects with an id, a source and a line)')
    st = os.path.join(plan, 'steps')
    for fn in sorted(os.listdir(st)) if os.path.isdir(st) else []:
        if not fn.endswith('.md'):
            continue
        m = FM_RE.match(read_text(os.path.join(st, fn), f'steps/{fn}'))
        if not m:
            errors.append(f'steps/{fn}: no +++ front matter at the top')
            continue
        fm = parse_toml(m.group(1), f'steps/{fn}', 2)
        steps[fm.get('id')] = dict(fm, _file=fn)
    for fn in sorted(os.listdir(plan)) if os.path.isdir(plan) else []:
        if not (fn.startswith('dropped') and fn.endswith('.md')):
            continue
        for line in read_text(os.path.join(plan, fn), fn).splitlines():
            m = DROPPED_RE.match(line.strip())
            if m:
                if m.group(1) in dropped:
                    errors.append(f'{fn}: note {m.group(1)} dropped twice')
                dropped[m.group(1)] = m.group(2)
    return notes, dropped, steps, errors


def cmd_check(args):
    notes, dropped, steps, errors = load(args.plan)
    only = set(args.stage or [])
    field = args.field
    note_ids = {n['id'] for n in notes}
    for sid, e in steps.items():
        if only and e.get('stage') not in only:
            continue
        for n in e.get(field, []):
            if notes and n not in note_ids:
                errors.append(f'steps/{e["_file"]}: merged note {n} is not in notes.json')
    if notes:
        merged = {}
        for sid, e in steps.items():
            for n in e.get(field, []):
                merged.setdefault(n, []).append(sid)
        for n in notes:
            if only and n.get('stage') not in only:
                continue
            if n['id'] not in merged and n['id'] not in dropped:
                errors.append(f'note {n["id"]} ({n["source"]}, old line {n["line"]}): neither merged nor in a '
                              f'dropped*.md')
            if n['id'] in merged and n['id'] in dropped:
                errors.append(f'note {n["id"]}: merged into {merged[n["id"]]} and dropped')
    for e in errors:
        print('ERROR:', e)
    print(f'{len(notes)} notes; {len(errors)} errors')
    return 1 if errors else 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--plan', default='.', help='the plan folder (default: the working directory)')
    sub = ap.add_subparsers(dest='cmd', required=True)
    p = sub.add_parser('notes', help="list an old plan's add-on notes into notes.json")
    p.add_argument('old')
    p.add_argument('--from-heading', default='', help='collect notes from the first line that starts with this')
    p.add_argument('--out', help='write here instead of <plan folder>/notes.json')
    p.add_argument('--step-id', default=STEP_ID, help='a step id in the old plan (default: %(default)s)')
    p.add_argument('--owner-line', default=OWNER_LINE, help='other owner lines; group 1 is the owner '
                                                            '(default: %(default)s)')
    p.add_argument('--stage-heading', default=STAGE_HEADING, help='stage headings; group 1 is the stage '
                                                                  '(default: %(default)s)')
    p = sub.add_parser('check', help='every note merged into a step or dropped with a reason, none both')
    p.add_argument('--stage', action='append', help="only this stage's steps and notes; repeatable")
    p.add_argument('--field', default='merged_notes', help='the step field that lists merged notes '
                                                           '(default: %(default)s)')
    args = ap.parse_args(argv)
    try:
        return cmd_notes(args) if args.cmd == 'notes' else cmd_check(args)
    except Malformed as e:
        print(e.line, file=sys.stderr)
        return 2


if __name__ == '__main__':
    sys.exit(main())
