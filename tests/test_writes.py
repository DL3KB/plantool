"""Safe writes and malformed files (PT-7): defect 9 (snapshot names), the single-quote defect D10 and a malformed
notes.json (fixtures d9, d10, minor-notes); write_text_atomic and a crash between write and replace; read commands
that write nothing; done's idempotency; verified front-matter edits; the TOML-safe string encoder; a malformed file
gives one line '<file>:<line>:<col>: <message>' and exit 2; and property tests: every write leaves the plan
parseable."""
import datetime
import json
import os
import random
import re
import subprocess
import sys
import tomllib
import unittest
from pathlib import Path
from unittest import mock

from plantest import (CONVERT_NOTES, PLAN_PY, HistoryCase, PlanTestCase, call_plan, clean_env, counts, link_plan,
                      load_module, make_repo, read_front_matter, requires_git, run_plan, scratch_history, tree_bytes)

PLAN = load_module(PLAN_PY)
SEED = 20261219
# Run plan.py's main() in a process that dies (os._exit, no clean-up) when it calls os.<argv[1]>: a crash at that
# moment. argv: <function> <plan.py> <plan.py's arguments ...>.
CRASH = '''
import importlib.util, os, sys
spec = importlib.util.spec_from_file_location('plan_under_test', sys.argv[2])
plan = importlib.util.module_from_spec(spec)
spec.loader.exec_module(plan)
setattr(plan.os, sys.argv[1], lambda *a, **k: os._exit(70))
sys.exit(plan.main(sys.argv[3:]))
'''


def today_set():
    """The dates a change-log line written around now may carry (a run may cross midnight)."""
    now = datetime.date.today()
    return {now.isoformat(), (now - datetime.timedelta(days=1)).isoformat()}


def crash_run(fn, plan, *args):
    return subprocess.run([sys.executable, '-I', '-B', '-c', CRASH, fn, str(PLAN_PY), '--plan', str(plan),
                           *map(str, args)], cwd=Path(plan).parent, env=clean_env(), capture_output=True, text=True,
                          timeout=60)


def fm_file(fm, body='Body.\n'):
    return '+++\n' + fm + '\n+++\n' + body


class Snapshots(PlanTestCase):
    """d9: a plan whose plan.toml keeps snapshots as folder copies (history vcs = "none")."""

    def test_two_snapshots_in_one_second_both_succeed(self):
        """Fixed in PT-7 (defect 9): snapshot names are unique. To make the clash certain, the names a
        second-resolution stamp gives for the next half minute exist already (empty folders), so both calls fall
        into a taken second; both must still succeed, each with a new snapshot, the taken folders untouched."""
        plan = self.fixture('d9')
        history = plan / '.history'
        now = datetime.datetime.now()
        taken = set()
        for k in range(-2, 31):
            name = (now + datetime.timedelta(seconds=k)).strftime('%Y%m%d-%H%M%S') + '-probe'
            (history / name).mkdir(parents=True)
            taken.add(name)
        first = self.plan(plan, 'snapshot', 'probe')
        second = self.plan(plan, 'snapshot', 'probe')
        self.assertEqual((first.code, second.code), (0, 0), first.text + '\n' + second.text)
        new = sorted(set(os.listdir(history)) - taken)
        self.assertEqual(len(new), 2, new)
        for name in taken:
            self.assertEqual(os.listdir(history / name), [], name)

    def test_a_snapshot_is_a_whole_copy_under_a_name_of_its_own(self):
        plan = self.fixture('d9')
        before = tree_bytes(plan)
        names = []
        for _ in range(3):
            res = self.plan(plan, 'snapshot', 'before edits')
            self.assertEqual((res.code, res.err), (0, ''), res.text)
            dst = Path(res.out.strip())
            self.assertEqual(dst.parent, plan / '.history')
            self.assertEqual(tree_bytes(dst), before)          # the plan, without .history
            names.append(dst.name)
        stamp = names[0][:15]
        self.assertRegex(stamp, r'^\d{8}-\d{6}$')
        same_second = [n for n in names if n.startswith(stamp)]
        self.assertEqual(same_second, [f'{stamp}-before_edits'] + [f'{stamp}-before_edits-{k}'
                                                                   for k in range(2, len(same_second) + 1)])
        self.assertEqual(sorted(os.listdir(plan / '.history')), sorted(names))   # no temporary folder left over

    @unittest.skipIf(os.geteuid() == 0, 'root reads every file')
    def test_a_file_that_cannot_be_read_gives_one_line_and_no_snapshot(self):
        """Exit 4 with one line naming the first file and its error (the run 1 review's BEH-10: the raw list of every
        failure), and no half copy left in .history."""
        plan = self.fixture('d9')
        locked = plan / 'sketches' / 'pier.md'          # a file of the folder that no command reads
        locked.parent.mkdir()
        locked.write_text('the pier\n', encoding='utf-8')
        locked.chmod(0)
        self.addCleanup(locked.chmod, 0o644)
        res = self.plan(plan, 'snapshot', 'probe')
        self.assertEqual((res.code, res.out), (4, ''), res.text)
        self.assertRegex(res.err, r'\Aplan\.py: snapshot probe: 1 files could not be copied; the first: \S+pier\.md '
                                  r'\(\[Errno 13\] Permission denied: [^\n]+\); nothing was kept\n\Z')
        self.assertEqual(os.listdir(plan / '.history'), [])

    def test_a_crash_before_the_rename_leaves_no_snapshot(self):
        plan = self.fixture('d9')
        res = crash_run('rename', plan, 'snapshot', 'probe')
        self.assertEqual(res.returncode, 70, res.stdout + res.stderr)
        left = os.listdir(plan / '.history')
        self.assertEqual(len(left), 1, left)
        self.assertRegex(left[0], r'^\.snapshot-.*\.tmp$')     # hidden, and no snapshot's name
        res = self.plan(plan, 'snapshot', 'probe')
        self.assertEqual(res.code, 0, res.text)
        self.assertEqual(len(os.listdir(plan / '.history')), 2)


@requires_git
class SingleQuotedFrontMatter(HistoryCase):
    """d10: T-1's front matter writes its strings in single quotes (status = 'open', commit = '')."""

    @requires_git
    def test_done_leaves_a_parseable_step_with_the_new_values(self):
        """Fixed in PT-7 (D10): v0 appends a second status key and reports success; the file no longer parses.
        The plan sits in a scratch repository whose commit carries the trailer, so the git checks of a later
        done pass too."""
        repo = self.tempdir() / 'repo'
        sha = make_repo(repo, {'src/lamp.txt': 'lamp\n'}, 'Add the lamp body\n\nPlan-Step: T-1\n')
        plan = self.fixture('d10', parent=repo, dest_name='plan')
        res = self.plan(plan, 'done', 'T-1', sha)
        self.assertEqual(res.code, 0, res.text)
        try:
            fm = read_front_matter(plan / 'steps' / 'T-1.md')
        except ValueError as e:
            self.fail(f'{e}\n{res.text}')
        self.assertEqual((fm['status'], fm['commit']), ('done', sha))

    def test_done_changes_the_two_values_where_they_stand_and_adds_the_change_log(self):
        """Every other byte stays, the single quotes too. (PT-10: done verifies the commit first, so the plan points
        at a scratch history whose c1 carries T-1's trailer; its short sha replaces the invented abc1234.)"""
        plan, one = self.linked('d10', self.history), self.history.one[:7]
        path = plan / 'steps' / 'T-1.md'
        before = path.read_text(encoding='utf-8')
        res = self.plan(plan, 'done', 'T-1', one, '--note', 'first pass')
        self.assertEqual((res.code, res.out), (0, f'T-1: done at {one}\n'), res.text)
        head = before.replace("status = 'open'", "status = 'done'").replace("commit = ''", f"commit = '{one}'")
        self.assertIn(path.read_text(encoding='utf-8'),
                      {head.rstrip('\n') + f'\n\n## Change log\n- {day}: done at {one} (first pass)\n'
                       for day in today_set()})


@requires_git
class Done(HistoryCase):
    """done on two-step's T-2 (open): the same commit again changes nothing; another commit, or a dropped step, is
    refused (exit 3, nothing written) unless --force REASON; usage errors exit 2. PT-10: done verifies the commit
    first, so the plan points at the class's scratch history (T-1 records its c1); self.a and self.b, the short shas
    of T-2's commits c2 and c3, stand where the invented abc1234 and def5678 stood."""

    def setUp(self):
        self.plan_dir = self.linked('two-step', self.history)
        self.step = self.plan_dir / 'steps' / 'T-2.md'

    def done(self, *args):
        return self.plan(self.plan_dir, 'done', 'T-2', *args)

    def last_line(self):
        return self.step.read_text(encoding='utf-8').splitlines()[-1]

    def test_the_same_commit_again_changes_nothing(self):
        res = self.done(self.a)
        self.assertEqual((res.code, res.out), (0, f'T-2: done at {self.a}\n'), res.text)
        after = tree_bytes(self.plan_dir)
        for sha in (self.a, self.history.two):          # the same, and the full sha it abbreviates
            res = self.done(sha, '--note', 'again')
            self.assertEqual((res.code, res.out, res.err), (0, f'T-2: done at {self.a} already; nothing changed\n', ''))
            self.assertEqual(tree_bytes(self.plan_dir), after)

    def test_another_commit_is_refused_unless_forced(self):
        self.assertEqual(self.done(self.a).code, 0)
        after = tree_bytes(self.plan_dir)
        res = self.done(self.b)
        self.assertEqual((res.code, res.out), (3, ''), res.text)
        self.assertEqual(res.err, f'ERROR: steps/T-2.md: T-2 is done at {self.a} already; {self.b} is another commit\n'
                                  'plan.py: done T-2: refused, nothing was written (--force REASON records it '
                                  'anyway)\n')
        self.assertEqual(tree_bytes(self.plan_dir), after)
        res = self.done(self.b, '--force', 'the first sha was a typo')
        self.assertEqual((res.code, res.out), (0, f'T-2: done at {self.b}\n'), res.text)
        fm = read_front_matter(self.step)
        self.assertEqual((fm['status'], fm['commit']), ('done', self.b))
        self.assertRegex(self.last_line(), rf'^- \d{{4}}-\d\d-\d\d: done at {self.b} \[forced: the first sha was a '
                                           rf'typo; E-DONE-CONFLICT T-2 is done at {self.a} already; {self.b} is '
                                           r'another commit\]$')
        self.assertEqual(self.done('none').code, 3)            # none is another commit too

    def test_a_dropped_step_is_refused_unless_forced(self):
        text = self.step.read_text(encoding='utf-8')
        self.step.write_text(text.replace('status = "open"', 'status = "dropped"'), encoding='utf-8')
        before = tree_bytes(self.plan_dir)
        res = self.done(self.a)
        self.assertEqual(res.code, 3, res.text)
        self.assertIn('ERROR: steps/T-2.md: T-2 is dropped\n', res.err)
        self.assertEqual(tree_bytes(self.plan_dir), before)
        res = self.done(self.a, '--force', 'built after all')
        self.assertEqual(res.code, 0, res.text)
        self.assertEqual(read_front_matter(self.step)['status'], 'done')
        self.assertIn('[forced: built after all; E-DONE-DROPPED T-2 is dropped]', self.last_line())

    def test_usage_errors_exit_2_and_write_nothing(self):
        before = tree_bytes(self.plan_dir)
        for args, msg in ((('T-9', self.a), 'no step file for T-9'),
                          (('T-1', self.a), 'no step file for T-1'),        # T-1 is a done-file entry
                          (('T-2', 'abc12'), 'is neither a commit sha'),
                          (('T-2', 'ABC1234'), 'is neither a commit sha'),
                          (('T-2', self.a, '--force', ' \n '), '--force needs a reason')):
            with self.subTest(args=args):
                res = self.plan(self.plan_dir, 'done', *args)
                self.assertEqual((res.code, res.out), (2, ''), res.text)
                self.assertTrue(res.err.startswith(f'plan.py: done {args[0]}: '), res.err)
                self.assertIn(msg, res.err)
        self.assertEqual(tree_bytes(self.plan_dir), before)

    def test_a_note_with_quotes_and_del_round_trips(self):
        """A note goes into the change-log line as it is, on one line (line breaks become spaces)."""
        note = 'He said "go", \'left\' \\ at once\x7f\nand ran'
        res = self.done(self.a, '--note', note)
        self.assertEqual(res.code, 0, res.text)
        self.assertIn(self.last_line(), {f'- {day}: done at {self.a} (He said "go", \'left\' \\ at once\x7f and ran)'
                                         for day in today_set()})
        self.assertEqual(read_front_matter(self.step)['status'], 'done')
        self.assertEqual(self.plan(self.plan_dir, 'check').code, 0)


@requires_git
class LineEnds(HistoryCase):
    """A plan whose files end their lines with '\\r\\n' (a Windows checkout, git's core.autocrlf) is the same plan
    (the run 1 review's BEH-1: v1 read no step of such a plan, where v0 read them all), and done keeps a file's line
    ends; a byte order mark at the start of a file (U+FEFF) is fine too."""

    def crlf_copy(self, name, history=None):
        """A copy whose files end their lines with '\\r\\n'; with history, pointed at it first (link_plan)."""
        plan = self.fixture(name, parent=self.tempdir())
        if history is not None:
            link_plan(plan, history.repo, {'a1b2c3d': history.one})
        for p in plan.rglob('*'):
            if p.is_file():
                p.write_bytes(p.read_bytes().replace(b'\n', b'\r\n'))
        return plan

    def test_every_read_command_reads_it_as_the_plan_with_lf(self):
        lf, crlf = self.fixture('rich-sample', parent=self.tempdir()), self.crlf_copy('rich-sample')
        self.assertIn(b'\r\n', (crlf / 'steps' / 'T-3.md').read_bytes())
        calls = [('check',), ('check', '--json'), ('ready', '--all'), ('ready', '--all', '--json'), ('run', '1'),
                 ('run', '2', '--json'), ('who', 'Assets/Scenes/Harbor.unity'), ('deps', 'T-3'), ('affects', 'D4'),
                 ('affects', 'OC-1'), ('graph', '--json'), ('graph', '--mermaid')]
        calls += [(cmd, p.stem) + extra for p in sorted((lf / 'steps').iterdir()) for cmd, extra in
                  (('brief', ()), ('brief', ('--json',)))]
        for args in calls:
            with self.subTest(args=args):
                want = self.plan(lf, *args)
                self.assertEqual((want.code, want.err), (0, ''), want.text)
                self.assertEqual(self.plan(crlf, *args), want)

    def test_done_keeps_the_line_ends(self):
        """(PT-10: done verifies the commit, so the plan points at the class's scratch history; self.a, a commit of
        T-2, stands where the invented abc1234 stood.)"""
        plan, a = self.crlf_copy('two-step', self.history), self.a
        step = plan / 'steps' / 'T-2.md'
        before = step.read_bytes()
        res = self.plan(plan, 'done', 'T-2', a, '--note', 'on a Windows checkout')
        self.assertEqual((res.code, res.out), (0, f'T-2: done at {a}\n'), res.text)
        head = before.replace(b'status = "open"', b'status = "done"').replace(b'commit = ""',
                                                                             f'commit = "{a}"'.encode())
        self.assertIn(step.read_bytes(), {head.rstrip(b'\r\n') + f'\r\n\r\n## Change log\r\n- {day}: done at {a} '
                                          f'(on a Windows checkout)\r\n'.encode() for day in today_set()})
        self.assertEqual(self.plan(plan, 'check').code, 0)
        res = self.plan(plan, 'done', 'T-2', a)
        self.assertEqual((res.code, res.out), (0, f'T-2: done at {a} already; nothing changed\n'), res.text)

    def test_an_added_key_ends_its_line_as_the_file_does(self):
        text = '+++\r\nid = "T-1"\r\nstatus = "open"\r\n+++\r\nBody.\r\n'
        self.assertEqual(PLAN.edit_front_matter(text, {'status': 'done', 'commit': 'abc1234'}, 'steps/T-1.md'),
                         '+++\r\nid = "T-1"\r\nstatus = "done"\r\ncommit = "abc1234"\r\n+++\r\nBody.\r\n')

    def test_a_byte_order_mark_is_read_and_kept(self):
        plan = self.linked('two-step', self.history)
        step = plan / 'steps' / 'T-2.md'
        for p in (step, plan / 'plan.toml', plan / 'decisions.toml'):
            p.write_bytes(b'\xef\xbb\xbf' + p.read_bytes())
        res = self.plan(plan, 'check')
        self.assertEqual((res.code, counts(res.out)), (0, (0, 0)), res.text)
        self.assertEqual(self.plan(plan, 'brief', 'T-2').code, 0)
        self.assertEqual(self.plan(plan, 'done', 'T-2', self.a).code, 0)
        self.assertTrue(step.read_bytes().startswith(b'\xef\xbb\xbf+++\nid = "T-2"\n'))
        self.assertEqual(self.plan(plan, 'check').code, 0)


@requires_git
class ChangeLog(HistoryCase):
    """done's line goes to the end of the '## Change log' section, before the next heading of level 1 or 2 (the run 1
    review's BEH-9: it went to the end of the file, under whatever section came last)."""

    def test_the_line_ends_the_section(self):
        cases = [
            ('## Change log\n- one\n\n## Notes\nlast\n', '## Change log\n- one\n- new\n\n## Notes\nlast\n'),
            ('## Change log\n## Notes\n', '## Change log\n- new\n## Notes\n'),
            ('## Change log\n- one\n### Detail\n- two  \n\n\n# Appendix\n',
             '## Change log\n- one\n### Detail\n- two  \n- new\n\n\n# Appendix\n'),
            ('Text.\n\n## Change log\n- one\n', 'Text.\n\n## Change log\n- one\n- new\n'),
            ('Text.\n\n## Change log\n- one\n\n\n', 'Text.\n\n## Change log\n- one\n- new\n'),      # v0: the end
            ('Text.\n## Change logs\n- one', 'Text.\n## Change logs\n- one\n- new\n'),
            ('Text.\n', 'Text.\n\n## Change log\n- new\n'),                                      # v0: added
        ]
        for body, want in cases:
            with self.subTest(body=body):
                text = fm_file('id = "T-1"\n## Change log: a TOML comment in the front matter', body)
                self.assertEqual(PLAN.append_change_log(text, '- new', PLAN.FM_RE.match(text).start(2)),
                                 fm_file('id = "T-1"\n## Change log: a TOML comment in the front matter', want))

    def test_done_on_a_step_whose_change_log_is_not_last(self):
        plan = self.linked('two-step', self.history)
        step = plan / 'steps' / 'T-2.md'
        step.write_text(step.read_text(encoding='utf-8') + '\n## Change log\n- 2026-01-01: started\n\n## Notes\nlast\n',
                        encoding='utf-8')
        self.assertEqual(self.plan(plan, 'done', 'T-2', self.a).code, 0)
        lines = step.read_text(encoding='utf-8').splitlines()
        i = lines.index('## Change log')
        self.assertIn(lines[i + 1:], [['- 2026-01-01: started', f'- {day}: done at {self.a}', '', '## Notes', 'last']
                                      for day in today_set()])


class FrontMatterEdits(PlanTestCase):
    """edit_front_matter (in this process): the value of a key is replaced where it stands, in any form; a missing key
    goes to the end of the top level; the result is parsed again and must differ in exactly the intended keys."""

    def edit(self, fm, changes):
        return PLAN.edit_front_matter(fm_file(fm), changes, 'steps/T-1.md')

    def assertRefused(self, fm, changes, words):
        with self.assertRaises(PLAN.Fatal) as cm:
            self.edit(fm, changes)
        self.assertEqual(cm.exception.code, PLAN.EXIT_REFUSED, cm.exception.msg)
        self.assertIn(words, cm.exception.msg)

    def test_every_string_form_is_replaced_where_it_stands(self):
        cases = [('status = "open"', 'status = "done"'),
                 ("status = 'open'", "status = 'done'"),
                 ('status = """open"""', 'status = "done"'),
                 ("status = '''open'''", 'status = "done"'),
                 ('status = """\nopen"""', 'status = "done"'),
                 ("status = '''\nopen\n'''", 'status = "done"'),
                 ('status = "op\\u0065n"', 'status = "done"'),
                 ('status = "a \\"quoted\\" word"', 'status = "done"'),
                 ('status = """two ""quotes"" inside"""', 'status = "done"'),
                 ('status = """ends in two quotes"""""', 'status = "done"'),
                 ("status = '''ends in one quote''''", 'status = "done"'),
                 ('status = """a \\""" inside"""', 'status = "done"'),
                 ('"status" = "open"', '"status" = "done"'),
                 ("'status'='open'  # was open", "'status'='done'  # was open"),
                 ('status\t=\t"open"\t# tabs', 'status\t=\t"done"\t# tabs'),
                 ('status = ["open", # a comment\n  "x",\n]', 'status = "done"'),
                 ('status = { a = "}", b = [1, 2] }', 'status = "done"'),
                 ('status = 1979-05-27 07:32:00-08:00', 'status = "done"')]
        for old, new in cases:
            with self.subTest(old=old):
                fm = 'id = "T-1"\n' + old + '\ncommit = ""'
                self.assertEqual(self.edit(fm, {'status': 'done'}), fm_file('id = "T-1"\n' + new + '\ncommit = ""'))

    def test_a_lookalike_line_inside_a_multi_line_string_stays(self):
        fm = 'id = "T-1"\ntitle = """\nstatus = "open"\ncommit = ""\n"""\nstatus = "open"\ncommit = \'\''
        self.assertEqual(self.edit(fm, {'status': 'done', 'commit': 'abc1234'}),
                         fm_file(fm[:-len('status = "open"\ncommit = \'\'')] + 'status = "done"\ncommit = \'abc1234\''))

    def test_a_missing_key_goes_at_the_end_of_the_top_level(self):
        self.assertEqual(self.edit('id = "T-1"\nstatus = "open"', {'commit': 'abc1234', 'title': 'Lamp'}),
                         fm_file('id = "T-1"\nstatus = "open"\ncommit = "abc1234"\ntitle = "Lamp"'))
        fm = 'id = "T-1"\nstatus = "open"\n[wait]\non = "Q1"\ncommit = "inside the table"'
        self.assertEqual(self.edit(fm, {'commit': 'abc1234'}),
                         fm_file('id = "T-1"\nstatus = "open"\ncommit = "abc1234"\n[wait]\non = "Q1"\n'
                                 'commit = "inside the table"'))

    def test_free_text_values_round_trip(self):
        """Quotes, backslashes and control characters, U+007F among them, through toml_string."""
        text = 'He said "go" \\ \'now\'\x7f\x00\t\n\r\x1b „ok“ \U0001F600'
        new = self.edit('id = "T-1"\ntitle = "old"', {'title': text, 'wait': {'on': 'Q1', 'note': text}})
        fm = tomllib.loads(new.split('+++\n')[1])
        self.assertEqual((fm['title'], fm['wait']), (text, {'on': 'Q1', 'note': text}))

    def test_a_key_that_is_a_table_or_a_dotted_key_is_refused(self):
        self.assertRefused('id = "T-1"\nstatus.kind = "open"', {'status': 'done'}, 'cannot be edited safely')
        self.assertRefused('id = "T-1"\n[status]\nkind = "open"', {'status': 'done'}, 'cannot be edited safely')
        with self.assertRaises(PLAN.Malformed):        # a front matter that does not parse: exit 2
            self.edit('id = "T-1"\ncommit = """never ends', {'status': 'done'})

    def test_an_edit_that_would_change_another_key_is_refused(self):
        """The safety net: should the reader of the top level ever be wrong (here it is made to point at id's
        value), the compare after the edit refuses instead of writing."""
        fm = 'id = "T-1"\nstatus = "open"'
        wrong = {'status': (fm.index('"T-1"'), fm.index('"T-1"') + 5)}
        with mock.patch.object(PLAN, 'toml_top_level', return_value=(wrong, len(fm))):
            self.assertRefused(fm, {'status': 'done'}, 'would change id, status instead of exactly status')

    def test_no_front_matter_is_refused(self):
        with self.assertRaises(PLAN.Fatal) as cm:
            PLAN.edit_front_matter('no front matter\n', {'status': 'done'}, 'steps/T-1.md')
        self.assertEqual(cm.exception.code, PLAN.EXIT_REFUSED)

    def test_a_removed_key_loses_its_lines(self):
        """remove (PT-14's resume): the key's line, or lines (an array or a string over several lines), with its
        comment and its line end go; the last line takes the line end before it; a key that is absent changes
        nothing; a table or a dotted key is refused."""
        cases = [('id = "T-1"\nwait = { on = "Q1", note = "a } # b" }\ncommit = ""', 'id = "T-1"\ncommit = ""'),
                 ('id = "T-1"\ncommit = ""\nwait = { on = "Q1" }  # a comment', 'id = "T-1"\ncommit = ""'),
                 ('id = "T-1"\nwait = [\n  "a",  # x\n  "b",\n]\ncommit = ""', 'id = "T-1"\ncommit = ""'),
                 ("wait = '''\nmore\n'''\nid = \"T-1\"", 'id = "T-1"'),
                 ('id = "T-1"\n  wait = 1\n[extra]\nwait = 2', 'id = "T-1"\n[extra]\nwait = 2'),
                 ('id = "T-1"\n# the wait:\n"wait" = 1', 'id = "T-1"\n# the wait:'),
                 ('id = "T-1"\ncommit = ""', 'id = "T-1"\ncommit = ""')]
        for fm, want in cases:
            with self.subTest(fm=fm):
                self.assertEqual(PLAN.edit_front_matter(fm_file(fm), {}, 'steps/T-1.md', remove=('wait',)),
                                 fm_file(want))
        text = '+++\r\nid = "T-1"\r\nstatus = "waits"\r\nwait = { on = "Q1" }\r\n+++\r\nBody.\r\n'
        self.assertEqual(PLAN.edit_front_matter(text, {'status': 'open'}, 'steps/T-1.md', remove=('wait',)),
                         '+++\r\nid = "T-1"\r\nstatus = "open"\r\n+++\r\nBody.\r\n')
        for fm in ('id = "T-1"\nwait.on = "Q1"', 'id = "T-1"\n[wait]\non = "Q1"'):
            with self.subTest(fm=fm):
                with self.assertRaises(PLAN.Fatal) as cm:
                    PLAN.edit_front_matter(fm_file(fm), {'status': 'open'}, 'steps/T-1.md', remove=('wait',))
                self.assertEqual(cm.exception.code, PLAN.EXIT_REFUSED)
                self.assertIn('would change wait instead of exactly status, wait', cm.exception.msg)


class TomlStrings(PlanTestCase):
    """toml_string and toml_value: what they write, tomllib reads back unchanged."""

    def test_json_dumps_is_not_toml_safe(self):
        """Why the encoder exists: json.dumps(..., ensure_ascii=False), as the baseline wrote values, leaves U+007F
        raw, which TOML rejects."""
        with self.assertRaises(tomllib.TOMLDecodeError):
            tomllib.loads('v = ' + json.dumps('\x7f', ensure_ascii=False))
        self.assertEqual(PLAN.toml_string('\x7f'), '"\\u007F"')

    def test_every_string_round_trips(self):
        singles = [chr(c) for c in range(0x100)] + ['\u2028', '\u2029', '\ufeff', '\U0001F600', '„', '“']
        rng = random.Random(SEED)
        pool = singles + ['"""', "'''", '\\u0041', '\\', '+++', '# x', ' = ', '\r\n']
        texts = singles + [''.join(rng.choice(pool) for _ in range(rng.randint(0, 12))) for _ in range(2000)]
        for s in texts:
            enc = PLAN.toml_string(s)
            self.assertEqual(tomllib.loads('v = ' + enc)['v'], s, f'seed {SEED}: {s!r}')
            self.assertNotRegex(enc, '[\x00-\x1f\x7f]', f'seed {SEED}')    # one line, every control character escaped

    def test_a_lone_surrogate_is_refused(self):
        with self.assertRaises(ValueError):
            PLAN.toml_string('bytes \udcff that were not UTF-8')

    def test_other_values_round_trip(self):
        for v in (True, False, 0, -7, 2 ** 40, 1.5, -0.25, 1e16, [], ['a', 'b"'], [1, [2.0, 'x']], {},
                  {'on': 'Q1', 'note': 'x\x7f'}, {'a key': 1, 'x': {'y': False}}):
            with self.subTest(v=v):
                self.assertEqual(tomllib.loads('v = ' + PLAN.toml_value(v))['v'], v)


class AtomicWrites(PlanTestCase):
    def test_a_write_replaces_the_whole_file_and_keeps_its_mode(self):
        d = self.tempdir()
        p = d / 'T-1.md'
        p.write_text('old\n', encoding='utf-8')
        os.chmod(p, 0o640)
        PLAN.write_text_atomic(str(p), 'new „text“\n')
        self.assertEqual(p.read_bytes(), 'new „text“\n'.encode('utf-8'))
        self.assertEqual(p.stat().st_mode & 0o777, 0o640)
        umask = os.umask(0o022)
        os.umask(umask)
        PLAN.write_text_atomic(str(d / 'new.md'), 'x')
        self.assertEqual((d / 'new.md').stat().st_mode & 0o777, 0o666 & ~umask)
        self.assertEqual(sorted(os.listdir(d)), ['T-1.md', 'new.md'])

    def test_an_error_before_the_replace_leaves_the_old_file_and_no_temporary_one(self):
        d = self.tempdir()
        p = d / 'T-1.md'
        p.write_text('old\n', encoding='utf-8')
        with mock.patch.object(PLAN.os, 'fsync', side_effect=OSError(5, 'input/output error')):
            with self.assertRaises(OSError):
                PLAN.write_text_atomic(str(p), 'new\n')
        with self.assertRaises(UnicodeEncodeError):
            PLAN.write_text_atomic(str(p), 'bytes \udcff')
        self.assertEqual((p.read_text(encoding='utf-8'), os.listdir(d)), ('old\n', ['T-1.md']))

    @requires_git
    def test_a_crash_between_write_and_replace_leaves_the_old_file(self):
        """The process dies right before os.replace (no clean-up runs): the step file is as it was; the hidden
        temporary file holds the whole new text, and nothing reads it: check gives what it gave before, and the next
        done works. (PT-10: done verifies the commit, so the plan points at a scratch history; its c2, a commit of
        T-2, stands where the invented abc1234 stood.)"""
        history = scratch_history(self.tempdir())
        plan, a = link_plan(self.fixture('two-step'), history.repo, {'a1b2c3d': history.one}), history.two[:7]
        step = plan / 'steps' / 'T-2.md'
        before, checked = step.read_bytes(), self.plan(plan, 'check')
        res = crash_run('replace', plan, 'done', 'T-2', a)
        self.assertEqual(res.returncode, 70, res.stdout + res.stderr)
        self.assertEqual(step.read_bytes(), before)
        left = sorted(set(os.listdir(plan / 'steps')) - {'T-2.md'})
        self.assertEqual(len(left), 1, left)
        self.assertRegex(left[0], r'^\.T-2\.md\.[0-9a-f]{12}\.tmp$')
        self.assertEqual(read_front_matter(plan / 'steps' / left[0])['status'], 'done')
        self.assertEqual(self.plan(plan, 'check'), checked)
        res = self.plan(plan, 'done', 'T-2', a)
        self.assertEqual(res.code, 0, res.text)
        self.assertEqual(read_front_matter(step)['commit'], a)


class ReadCommandsNeverWrite(PlanTestCase):
    def test_no_read_command_changes_a_byte(self):
        """rich-sample: every read command, and graph with --out pointing elsewhere; the folder that holds the plan
        (the working folder of the calls) stays byte-identical."""
        root = self.tempdir()
        plan = self.fixture('rich-sample', parent=root)
        outside = self.tempdir()
        script = outside / 'script.js'
        script.write_text('// D4 b\n', encoding='utf-8')
        before = tree_bytes(root)
        calls = [('check',), ('check', '--scan', script), ('ready',), ('ready', '--all'), ('run', '1'), ('run', '2'),
                 ('who', 'Assets/Beacon/Gulls/Gull.cs'), ('affects', 'D4'), ('affects', 'OC-1'), ('affects', 'T-3'),
                 ('deps', 'T-4'), ('graph', '--out', outside / 'graph'), ('times', '--source', 'events'),
                 ('times', '--source', 'events', '--by-kind', '--remaining', '--json'),
                 ('status', '--source', 'events'), ('status', '--source', 'events', '--run', '2', '--json'),
                 ('decisions',), ('decisions', '--open', '--json'),
                 ('tests-for', 'Assets/Scenes/Harbor.unity', 'Assets/Beacon/Fog.meta', 'Docs/x.md'),
                 ('tests-for', 'Assets/Scenes/Harbor.unity', '--json'), ('doctor',), ('doctor', '--json'),
                 ('agents-md',), ('agents-md', '--json')]
        calls += [('brief', p.stem) for p in sorted((plan / 'steps').iterdir())]
        for args in calls:
            with self.subTest(args=args):
                res = self.plan(plan, *args)
                self.assertNoTraceback(res)
                self.assertIn(res.code, (0, 1), res.text)
        self.assertEqual(tree_bytes(root), before)
        self.assertEqual(sorted(os.listdir(outside / 'graph')), ['graph.json', 'graph.md'])


class MalformedFiles(PlanTestCase):
    """A file that is not valid TOML (a TOML file or a step's front matter), JSON or UTF-8: every command that reads
    it stops with one line '<file>:<line>:<col>: <message>' on stderr, nothing on stdout, exit 2, nothing written."""
    COMMANDS = [('check',), ('ready', '--all'), ('brief', 'T-3'), ('run', '2'), ('who', 'Assets/x.cs'),
                ('affects', 'D4'), ('deps', 'T-4'), ('done', 'T-3', 'abc1234'), ('snapshot', 'x'), ('graph', '--out')]

    def broken(self, rel, change):
        """A rich-sample copy whose file rel is changed: change(bytes) gives the new bytes and the expected place."""
        plan = self.fixture('rich-sample')
        p = plan / rel
        data, place = change(p.read_bytes() if p.exists() else b'')
        p.write_bytes(data)
        return plan, place

    def cases(self):
        def toml_line(data):
            data = data if not data or data.endswith(b'\n') else data + b'\n'
            return data + b'broken = = 1\n', f'{data.count(10) + 1}:10'

        def front_matter(data):
            text = data.decode()
            line = text.splitlines().index('run = 2') + 1
            return text.replace('run = 2', 'run = = 2', 1).encode(), f'{line}:7'

        def bad_byte(data):
            return data + b'ok \xff\n', f'{data.count(10) + 1}:4'

        return [('plan.toml', toml_line, 'not valid TOML: '), ('decisions.toml', toml_line, 'not valid TOML: '),
                ('externals.toml', toml_line, 'not valid TOML: '), ('done.toml', toml_line, 'not valid TOML: '),
                ('stages/A.toml', toml_line, 'not valid TOML: '), ('steps/T-3.md', front_matter, 'not valid TOML: '),
                ('steps/T-1.md', bad_byte, 'not valid UTF-8 (byte 0xff)'),
                ('own-calls.md', bad_byte, 'not valid UTF-8 (byte 0xff)')]

    def test_every_command_stops_with_one_line_naming_the_place(self):
        for rel, change, msg in self.cases():
            plan, place = self.broken(rel, change)
            before = tree_bytes(plan.parent)
            for args in self.COMMANDS:
                args += (plan.parent / 'graph-out',) if args[-1] == '--out' else ()
                with self.subTest(file=rel, args=args):
                    res = call_plan(plan, *args)
                    self.assertEqual((res.code, res.out), (2, ''), res.text)
                    self.assertEqual(res.err.splitlines(), [res.err.splitlines()[0]], res.err)
                    self.assertTrue(res.err.startswith(f'{rel}:{place}: {msg}'), res.err)
            self.assertEqual(tree_bytes(plan.parent), before)

    def test_as_a_separate_process_too(self):
        plan, place = self.broken('decisions.toml', lambda d: (d + b'x = = 1\n', f'{d.count(10) + 1}:5'))
        res = self.cli(plan, 'ready')
        self.assertNoTraceback(res)
        self.assertEqual((res.code, res.out), (2, ''), res.text)
        self.assertEqual(res.err, f'decisions.toml:{place}: not valid TOML: Invalid value\n')

    def test_each_malformed_file_gives_its_line(self):
        plan = self.fixture('rich-sample')
        for rel in ('decisions.toml', 'steps/T-2.md', 'steps/T-4.md'):
            p = plan / rel
            p.write_bytes(p.read_bytes().replace(b'\nid = "', b'\nid = = "', 1))
        res = self.plan(plan, 'check')
        self.assertEqual((res.code, res.out), (2, ''), res.text)
        self.assertEqual([line.split(':')[0] for line in res.err.splitlines()],
                         ['decisions.toml', 'steps/T-2.md', 'steps/T-4.md'], res.err)

    def test_a_scanned_file_stops_check_only(self):
        plan = self.fixture('rich-sample')
        (plan / 'rules.md').write_bytes(b'# Rules\n\xfe\n')
        res = self.plan(plan, 'check')
        self.assertEqual((res.code, res.out, res.err), (2, '', 'rules.md:2:1: not valid UTF-8 (byte 0xfe)\n'))
        self.assertEqual(self.plan(plan, 'ready').code, 0)
        (plan / 'rules.md').write_bytes(b'# Rules\n')
        res = self.plan(plan, 'check', '--scan', plan / 'nowhere.js')
        self.assertEqual((res.code, res.out), (2, ''), res.text)
        self.assertRegex(res.err, r'^plan\.py: \S*nowhere\.js: cannot read it \(No such file or directory\)\n$')

    def test_a_file_of_the_wrong_shape_is_a_finding_not_a_crash(self):
        """Valid TOML whose tables have the wrong shape: an error finding (exit 1), never a traceback."""
        cases = {'decisions.toml': ('decision = 5\n', 'E-DECISION-FIELD'),
                 'done.toml': ('step = "T-0"\n', 'E-DONE-FIELD'),
                 'stages/A.toml': ('stage = "A"\nrun = 1\n', 'E-STAGE-FIELD'),
                 'stages/order.toml': ('order = "A"\n', 'E-STAGE-FIELD')}
        for rel, (text, code) in cases.items():
            with self.subTest(file=rel):
                plan = self.fixture('rich-sample')
                (plan / rel).write_text(text, encoding='utf-8')
                res = self.plan(plan, 'check')
                self.assertNoTraceback(res)
                self.assertEqual(res.code, 1, res.text)
                self.assertIn(f'ERROR: {rel}: ', res.out)
                self.assertNoTraceback(self.plan(plan, 'ready', '--all'))
        plan = self.fixture('rich-sample')
        p = plan / 'steps' / 'T-4.md'
        p.write_text(p.read_text(encoding='utf-8').replace('id = "T-4"\n', ''), encoding='utf-8')
        res = self.plan(plan, 'check')
        self.assertNoTraceback(res)
        self.assertIn("ERROR: steps/T-4.md: id None does not match the file name\n", res.out)

    def test_json_and_json_lines_name_the_place(self):
        with self.assertRaises(PLAN.Malformed) as cm:
            PLAN.parse_json('{"a": 1,\n "b": }', 'x.json')
        self.assertEqual(cm.exception.msg, 'x.json:2:7: not valid JSON: Expecting value')
        self.assertEqual(PLAN.parse_json('{"a": 1}\n\n[2]\n', 'e.jsonl', lines=True), [{'a': 1}, [2]])
        with self.assertRaises(PLAN.Malformed) as cm:
            PLAN.parse_json('{"a": 1}\n{"b": 2\n', 'e.jsonl', lines=True)
        self.assertEqual(cm.exception.msg, "e.jsonl:2:8: not valid JSON: Expecting ',' delimiter")


class MalformedNotes(PlanTestCase):
    """minor-notes: a valid plan whose notes.json is cut short. From PT-3 on only convert/notes.py reads notes.json
    (plan.py's core knows no notes), so the test runs its check."""

    def test_the_fixture_is_malformed(self):
        with self.assertRaises(json.JSONDecodeError):
            json.loads((self.fixture('minor-notes') / 'notes.json').read_text(encoding='utf-8'))

    def test_plan_py_no_longer_reads_notes_json(self):
        """PT-3: the core knows no notes, so the malformed notes.json does not stop plan.py check."""
        res = self.plan(self.fixture('minor-notes'), 'check')
        self.assertNoTraceback(res)
        self.assertEqual(res.code, 0, res.text)

    def test_a_malformed_notes_json_gives_one_line_with_file_line_and_column(self):
        """Fixed in PT-7 (malformed files give one line with file, line and column, and exit 2; v0 crashed with a
        traceback in every command). PT-3 moved the reading of notes.json, unchanged, to convert/notes.py; the
        assertions are the same as before."""
        plan = self.fixture('minor-notes')
        try:
            json.loads((plan / 'notes.json').read_text(encoding='utf-8'))
            line = col = 0                   # test_the_fixture_is_malformed reports this case
        except json.JSONDecodeError as e:
            line, col = e.lineno, e.colno
        res = run_plan(plan, 'check', tool=CONVERT_NOTES)
        self.assertNoTraceback(res)
        self.assertEqual(res.code, 2, res.text)
        rx = re.compile(r'notes\.json\D.*\b%d\b.*\b%d\b' % (line, col))
        self.assertEqual(len([s for s in res.text.splitlines() if rx.search(s)]), 1, res.text)

    def test_the_other_files_notes_py_reads(self):
        plan = self.fixture('minor-notes')
        (plan / 'notes.json').write_text('{"id": "T-1#1"}', encoding='utf-8')
        res = run_plan(plan, 'check', tool=CONVERT_NOTES)
        self.assertEqual((res.code, res.out), (2, ''), res.text)
        self.assertEqual(res.err, 'notes.json:1:1: not an array of notes (objects with an id, a source and a line)\n')
        (plan / 'notes.json').write_text('[]', encoding='utf-8')
        p = plan / 'steps' / 'T-1.md'
        p.write_text(p.read_text(encoding='utf-8').replace('run = 1', 'run = = 1'), encoding='utf-8')
        res = run_plan(plan, 'check', tool=CONVERT_NOTES)
        self.assertEqual((res.code, res.out), (2, ''), res.text)
        self.assertRegex(res.err, r'^steps/T-1\.md:5:7: not valid TOML: \S[^\n]*\n$')
        (plan / 'dropped-a.md').write_bytes(b'- T-1#1: \xff\n')
        p.write_text(p.read_text(encoding='utf-8').replace('run = = 1', 'run = 1'), encoding='utf-8')
        res = run_plan(plan, 'check', tool=CONVERT_NOTES)
        self.assertEqual((res.code, res.err), (2, 'dropped-a.md:1:10: not valid UTF-8 (byte 0xff)\n'), res.text)


# ---------------------------------------------------------------- every write leaves the plan parseable

STRING_FORMS = (lambda v: '"' + v + '"', lambda v: "'" + v + "'", lambda v: '"""' + v + '"""',
                lambda v: "'''" + v + "'''", lambda v: '"""\n' + v + '"""', lambda v: "'''\n" + v + "'''")
KEY_FORMS = (lambda k: k, lambda k: f'"{k}"', lambda k: f"'{k}'")
EQUALS = (' = ', '=', '   =\t')
TAILS = ('', '  # a comment', ' #', '\t# „quoted“ = "x"')
OTHERS = ('hours = [1.0, 2.0]', 'depends_on = [\n  "T-0",  # the first\n  \'T-x\',\n]', 'may_change = ["src/**"]',
          'tests = []', 'needs = []', 'decisions = []', 'stop_rules = ["Stop at \\"x = 1\\"", \'a # b\']',
          'wait = { on = "Q1", note = "a, b ] } # not a comment" }', 'started = 2026-01-02T03:04:05Z',
          'seen = 1979-05-27 07:32:00-08:00', 'count = +1_000', 'ratio = -0.5e3', 'limit = inf', '# a comment line',
          '', 'notes = """\nstatus = "open"\ncommit = "fff0000"\n"""', "kind = 'build'", 'stage = "S1"', 'run = 1')
TABLES = ('[extra]\nstatus = "open"\ncommit = "fff0000"', '[[more]]\nx = 1\n[[more]]\nx = 2')


def random_front_matter(rng, sid):
    """(front matter text, the chunks with the status and commit chunks as (head, token, tail) or absent).
    Every top-level line form the editor must handle; a table or two at the end."""
    def pair(key, value):
        return (rng.choice(KEY_FORMS)(key) + rng.choice(EQUALS), rng.choice(STRING_FORMS)(value), rng.choice(TAILS))

    chunks = ['id = ' + rng.choice(STRING_FORMS[:4])(sid), 'title = ' + json.dumps(f'Step {sid}')]
    chunks += rng.sample(OTHERS, rng.randint(0, len(OTHERS)))
    for key, value in (('status', rng.choice(['open', 'in_progress', 'waits', 'dropped'])),
                       ('commit', rng.choice(['', 'abc1234']))):
        if rng.random() < 0.85:
            chunks.append(pair(key, value))
    rng.shuffle(chunks)
    tables = rng.sample(TABLES, rng.randint(0, 2))
    return chunks, tables


def join(chunks, tables):
    return '\n'.join([''.join(c) if isinstance(c, tuple) else c for c in chunks] + tables)


def expected_edit(chunks, tables, changes):
    """The front matter edit_front_matter must give: each value replaced where it stands (a single-line 'literal'
    stays one), each missing key on a line of its own at the end of the top level."""
    out, have = [], set()
    for c in chunks:
        if isinstance(c, tuple):
            key = re.match(r'["\']?(\w+)', c[0]).group(1)
            if key in changes:
                have.add(key)
                literal = c[1][:1] == "'" and c[1][:3] != "'''"
                c = (c[0], ("'%s'" if literal else '"%s"') % changes[key], c[2])
        out.append(c)
    added = [f'{k} = "{v}"' for k, v in changes.items() if k not in have]
    if tables:
        return join(out, [('\n'.join(added) + '\n' if added else '') + tables[0]] + tables[1:])
    text = join(out, [])
    return text + ('\n' if added and text and not text.endswith('\n') else '') + '\n'.join(added)


class EveryWriteLeavesThePlanParseable(HistoryCase):
    """Property tests (seeded): the front-matter edit on random files gives exactly the expected bytes, and random
    sequences of done and snapshot on random plans keep every file parseable and follow done's rules."""

    def test_the_edit_on_random_front_matter(self):
        rng = random.Random(SEED)
        for n in range(400):
            chunks, tables = random_front_matter(rng, f'T-{n}')
            fm = join(chunks, tables)
            changes = {'status': 'done', 'commit': rng.choice(['abc1234', 'def5678', 'none'])}
            with self.subTest(seed=SEED, n=n, fm=fm):
                old = tomllib.loads(fm)
                body = rng.choice(['', 'Body.\n', '+++\nstatus = "open"\n+++\n'])
                new = PLAN.edit_front_matter(fm_file(fm, body), changes, 'steps/T.md')
                self.assertEqual(new, fm_file(expected_edit(chunks, tables, changes), body))
                self.assertEqual(tomllib.loads(new[4:new.index('\n+++\n', 3)]), dict(old, **changes))

    def test_removing_the_wait_table_on_random_front_matter(self):
        """resume's edit (status set, the wait table taken out) on random front matter gives exactly the text
        without the wait line, with the status replaced where it stands (or added at the end of the top level)."""
        rng = random.Random(SEED + 2)
        wait = next(x for x in OTHERS if x.startswith('wait = '))
        for n in range(300):
            chunks, tables = random_front_matter(rng, f'T-{n}')
            if wait not in chunks:
                chunks.insert(rng.randint(0, len(chunks)), wait)
            changes = {'status': rng.choice(['open', 'in_progress'])}
            with self.subTest(seed=SEED + 2, n=n):
                fm = join(chunks, tables)
                new = PLAN.edit_front_matter(fm_file(fm), changes, 'steps/T.md', remove=('wait',))
                rest = [c for c in chunks if c != wait]
                self.assertEqual(new, fm_file(expected_edit(rest, tables, changes)))
                want = {k: v for k, v in dict(tomllib.loads(fm), **changes).items() if k != 'wait'}
                self.assertEqual(tomllib.loads(new[4:new.index('\n+++\n', 3)]), want)

    @requires_git
    def test_random_done_and_snapshot_sequences(self):
        """In this process (call_plan: main() with a fresh load per call), for speed. After every call each step
        file parses and check does not stop (exit 0 or 1); a refused done (exit 3) changes nothing; done follows the
        model: the same commit is a no-op, another commit or a dropped step is refused unless --force. PT-10: done
        verifies the commit first, so the plans point at the class's scratch history, whose commits stand where the
        invented ones stood (c2 short and in full, c3); and done also refuses, unless --force, none for a kind that
        may not close without a commit (here: every kind) and a step whose dependencies are not done (the random
        depends_on names T-0 and T-x, which the plan does not have)."""
        rng = random.Random(SEED + 1)
        shas = [self.a, self.history.two, self.b, 'none']
        notes = ['', 'He said "go"\x7f', "it's \\ done\nreally", '„ok“ # = [x]']
        for n in range(8):             # 12 plans until the run 2 review: the suite's time (each done runs git)
            plan = self.linked('two-step', self.history)
            (plan / 'steps' / 'T-2.md').unlink()
            ids = [f'T-{k}' for k in range(2, 2 + rng.randint(1, 4))]
            (plan / 'stages' / 'S1.toml').write_text(
                '[[stage]]\nid = "S1"\ntitle = "One"\n\n[[run]]\nid = 1\nstage = "S1"\ntitle = "All"\nsteps = '
                + json.dumps(['T-1'] + ids) + '\n', encoding='utf-8')
            model, deps = {}, {}
            for sid in ids:
                chunks, tables = random_front_matter(rng, sid)
                (plan / 'steps' / f'{sid}.md').write_text(fm_file(join(chunks, tables), f'Text of {sid}.\n'),
                                                          encoding='utf-8')
                fm = read_front_matter(plan / 'steps' / f'{sid}.md')
                model[sid] = (fm.get('status'), fm.get('commit'))
                deps[sid] = bool(fm.get('depends_on'))
            for k in range(6):
                sid = rng.choice(ids)
                if rng.random() < 0.15:
                    args = ('snapshot', rng.choice(['a', 'b c', '../x']))
                else:
                    args = ('done', sid, rng.choice(shas), '--note', rng.choice(notes))
                    if rng.random() < 0.3:
                        args += ('--force', 'a reason')
                before = tree_bytes(plan)
                with self.subTest(seed=SEED + 1, plan=n, call=k, args=args):
                    res = call_plan(plan, *args)
                    if args[0] == 'done':
                        status, commit = model[sid]
                        same = status == 'done' and isinstance(commit, str) and commit and \
                            PLAN.same_commit(commit, args[2])
                        refused = not same and (status == 'dropped' or (status == 'done' and isinstance(commit, str)
                                                                        and commit != '')
                                                or args[2] == 'none' or deps[sid])
                        if same or (refused and '--force' not in args):
                            self.assertEqual(res.code, 0 if same else 3, res.text)
                            self.assertEqual(tree_bytes(plan), before)
                        else:
                            self.assertEqual(res.code, 0, res.text)
                            model[sid] = ('done', args[2])
                    else:
                        self.assertEqual(res.code, 0, res.text)
                    for s in ids:
                        fm = read_front_matter(plan / 'steps' / f'{s}.md')
                        self.assertEqual((fm.get('status'), fm.get('commit')), model[s])
                    self.assertIn(call_plan(plan, 'check').code, (0, 1))


if __name__ == '__main__':
    unittest.main()
