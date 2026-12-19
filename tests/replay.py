"""Replay a commit log into a scratch git repository, for the tests of plan.py's git link (not a test module itself).

The log is the '@@commit' record format of tests/local/real-commits.txt, as `git log --reverse -M --name-status` with
this format gives it (oldest first; '#' lines before the first record are a header):

    @@commit <sha>
    @@parents <sha> ...                  (none for a root commit, two or more for a merge)
    @@author-date <ISO 8601 with offset>
    @@commit-date <ISO 8601 with offset>
    @@subject <subject>
    @@body
    <the raw body lines (git's %b), as many as there are>
    @@end-body

    A<tab>path, M<tab>path, D<tab>path, R<score><tab>old<tab>new    (git's --name-status lines)

replay(records, repo) writes the whole history in one `git fast-import` process (one `git commit` per commit would
cost about 20 ms each): the same parents, paths and change kinds (A, M, D, R), the original subjects, bodies and
dates (author and committer; the author is the fixed test author of plantest.clean_env, since the log holds none). The
contents are invented: each write of a path is a line naming the path and a counter, so no two files are alike, a
modified file differs from before, and a rename keeps its content, so `git diff-tree -M` finds every rename again (as
R100; the log's similarity score is not kept). A path the log changes, deletes or renames before adding it comes from
a base commit made first, which stands for the parents of the first record that the log does not hold. A merge record
gets its first parent's tree with its own changes (git log lists none for a merge) and every parent. Returns
{original sha: replayed sha}, the base's parents included; the repository's branch ends at the last record, and its
work tree is checked out only with checkout=True.

tests/test_git.py replays an invented log; tests/local/test_real_git.py replays real-commits.txt.
"""
import datetime
import os
import re
import subprocess
import tempfile
from pathlib import Path
from typing import NamedTuple

from plantest import TIMEOUT, clean_env, git

AUTHOR = 'Plan Test <plan-test@example.invalid>'
CHANGE = re.compile(r'([AMDR])(\d*)\t([^\t]+)(?:\t([^\t]+))?')


class Record(NamedTuple):
    sha: str
    parents: tuple
    author_date: str
    commit_date: str
    subject: str
    body: tuple             # the body's lines
    changes: tuple          # (kind, path, old): kind A, M, D or R; old is a rename's old path, else ''

    def message(self):
        """The commit message: the subject, then a blank line and the body when there is one."""
        return self.subject + '\n' + ('\n' + '\n'.join(self.body) + '\n' if self.body else '')


def parse_log(text):
    """The records of a log in the '@@commit' format, oldest first. ValueError on a line it does not read."""
    records, cur, in_body = [], None, False

    def finish():
        if cur is not None:
            records.append(Record(cur['sha'], tuple(cur['parents']), cur['author_date'], cur['commit_date'],
                                  cur['subject'], tuple(cur['body']), tuple(cur['changes'])))

    for n, line in enumerate(text.split('\n'), 1):
        if in_body:
            if line == '@@end-body':
                in_body = False
            else:
                cur['body'].append(line)
            continue
        if line.startswith('@@commit '):
            finish()
            cur = {'sha': line.split()[1], 'parents': [], 'author_date': '', 'commit_date': '', 'subject': '',
                   'body': [], 'changes': []}
        elif cur is None:
            if line and not line.startswith('#'):
                raise ValueError(f'line {n}: text before the first @@commit record: {line!r}')
        elif line.startswith('@@parents'):
            cur['parents'] = line.split()[1:]
        elif line.startswith('@@author-date '):
            cur['author_date'] = line.split(' ', 1)[1]
        elif line.startswith('@@commit-date '):
            cur['commit_date'] = line.split(' ', 1)[1]
        elif line.startswith('@@subject '):
            cur['subject'] = line[len('@@subject '):]
        elif line == '@@body':
            in_body = True
        elif line:
            m = CHANGE.fullmatch(line)
            if not m or (m.group(1) == 'R') != bool(m.group(4)):
                raise ValueError(f'line {n}: not a change line (A, M, D or R<score>): {line!r}')
            kind, a, b = m.group(1), m.group(3), m.group(4)
            cur['changes'].append((kind, b, a) if kind == 'R' else (kind, a, ''))
    finish()
    return records


def read_log(path):
    return parse_log(Path(path).read_text(encoding='utf-8'))


def raw_date(iso):
    """An ISO 8601 date with offset as fast-import's raw date: '<seconds since 1970> <+hhmm>'."""
    d = datetime.datetime.fromisoformat(iso)
    off = int(d.utcoffset().total_seconds()) // 60
    return f'{int(d.timestamp())} {"+" if off >= 0 else "-"}{abs(off) // 60:02d}{abs(off) % 60:02d}'


def quoted(path):
    """A path as fast-import reads it in every file command: a C-style quoted string."""
    return '"' + path.replace('\\', '\\\\').replace('"', '\\"').replace('\n', '\\n') + '"'


def data(text):
    b = text.encode('utf-8')
    return b'data %d\n' % len(b) + b + b'\n'


def stream(records, branch='main'):
    """The fast-import stream of the records (marks 1..n in log order, the base commit, if any, is mark n+1)."""
    in_log = {r.sha for r in records}
    outside = list(dict.fromkeys(p for r in records for p in r.parents if p not in in_log))
    base, counter = set(), [0]
    trees = {}                      # sha -> {path: content} after that commit

    def content(path):
        counter[0] += 1
        return f'{path}\nwrite {counter[0]}\n'

    # which paths must exist before the log starts (changed, deleted or renamed before they are added)
    for r in records:
        tree = dict(trees[r.parents[0]]) if r.parents and r.parents[0] in trees else {}
        for kind, path, old in r.changes:
            src = old if kind == 'R' else path
            if kind != 'A' and src not in tree:
                base.add(src)
                tree[src] = ''
            if kind == 'R':
                tree[path] = tree.pop(old)
            elif kind == 'D':
                tree.pop(path)
            else:
                tree[path] = ''
        trees[r.sha] = tree
    out, marks = [], {r.sha: i for i, r in enumerate(records, 1)}
    base_mark = len(records) + 1
    base_tree = {}
    if outside or base:
        out.append(b'reset refs/heads/%s\n' % branch.encode())
        out.append(b'commit refs/heads/%s\nmark :%d\n' % (branch.encode(), base_mark))
        when = raw_date(records[0].author_date).encode() if records else b'0 +0000'
        out.append(b'author %s %s\ncommitter %s %s\n' % (AUTHOR.encode(), when, AUTHOR.encode(), when))
        out.append(data('The base of the replayed log'))
        for path in sorted(base):
            base_tree[path] = content(path)
            out.append(b'M 100644 inline %s\n' % quoted(path).encode() + data(base_tree[path]))
        out.append(b'\n')
    trees = {}
    for r in records:
        first = r.parents[0] if r.parents else None
        tree = dict(trees[first]) if first in trees else dict(base_tree) if first else {}
        if not r.parents:
            out.append(b'reset refs/heads/%s\n' % branch.encode())
        out.append(b'commit refs/heads/%s\nmark :%d\n' % (branch.encode(), marks[r.sha]))
        out.append(b'author %s %s\n' % (AUTHOR.encode(), raw_date(r.author_date).encode()))
        out.append(b'committer %s %s\n' % (AUTHOR.encode(), raw_date(r.commit_date).encode()))
        out.append(data(r.message()))
        for i, p in enumerate(r.parents):
            ref = b':%d' % (marks[p] if p in marks else base_mark)
            out.append((b'from %s\n' if i == 0 else b'merge %s\n') % ref)
        for kind, path, old in r.changes:
            if kind == 'R':
                out.append(b'R %s %s\n' % (quoted(old).encode(), quoted(path).encode()))
                tree[path] = tree.pop(old)
            elif kind == 'D':
                out.append(b'D %s\n' % quoted(path).encode())
                tree.pop(path, None)
            else:
                tree[path] = content(path)
                out.append(b'M 100644 inline %s\n' % quoted(path).encode() + data(tree[path]))
        out.append(b'\n')
        trees[r.sha] = tree
    out.append(b'done\n')
    return b''.join(out), base_mark, outside


def replay(records, repo, branch='main', checkout=False):
    """Write the records into a new repository at repo (git init on branch) with one git fast-import; returns
    {original sha: replayed sha} (the parents outside the log map to the base commit)."""
    repo = Path(repo)
    repo.mkdir(parents=True, exist_ok=True)
    git(repo, 'init', '-q', '-b', branch)
    text, base_mark, outside = stream(records, branch)
    fd, marks_file = tempfile.mkstemp(prefix='replay-marks-', suffix='.txt')
    os.close(fd)
    try:
        p = subprocess.run(['git', 'fast-import', '--quiet', '--done', '--date-format=raw',
                            f'--export-marks={marks_file}'], input=text, cwd=repo, env=clean_env(),
                           capture_output=True, timeout=TIMEOUT)
        if p.returncode:
            raise AssertionError(f'git fast-import failed ({p.returncode}):\n{p.stderr.decode("utf-8", "replace")}')
        got = dict(line.split() for line in Path(marks_file).read_text(encoding='utf-8').split('\n') if line)
    finally:
        os.unlink(marks_file)
    out = {r.sha: got[f':{i}'] for i, r in enumerate(records, 1)}
    for p in outside:
        out[p] = got[f':{base_mark}']
    if checkout:
        git(repo, 'reset', '-q', '--hard')
    return out


RECORDED = re.compile(r'^([ \t]*commit[ \t]*=[ \t]*)(["\'])([0-9a-f]{7,64})\2', re.M)


def remap_recorded(plan_dir, shas):
    """In a plan folder (a temporary copy), the recorded commits of done.toml and of the step files that abbreviate
    an original sha of shas ({original: replayed}) become the replayed sha in full; returns how many changed."""
    n = 0

    def swap(m):
        nonlocal n
        hits = [new for old, new in shas.items() if old.startswith(m.group(3))]
        if len(hits) != 1:
            return m.group(0)
        n += 1
        return f'{m.group(1)}{m.group(2)}{hits[0]}{m.group(2)}'

    plan_dir = Path(plan_dir)
    for p in [plan_dir / 'done.toml', *sorted((plan_dir / 'steps').glob('*.md'))]:
        if p.is_file():
            text = p.read_text(encoding='utf-8')
            new = RECORDED.sub(swap, text)
            if new != text:
                p.write_text(new, encoding='utf-8', newline='')
    return n
