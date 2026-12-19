"""may_change entries follow git's :(glob) rules (PT-6): defect 7 (fixture d7); the reading against git itself and
against glob.translate; companions; check's lint of the entries and who (fixture globs).

The reading is git's (wildmatch with WM_PATHNAME on the path's bytes), including two forms check reports: an entry is
split at its first wildcard, so 'Name**' (a glued '**' that is the entry's first wildcard) reads as '**' and a glued
'**' anywhere else as '*'; and an entry without a wildcard also covers everything below it. One deliberate difference
from git: a trailing '/' means '/**'."""
import glob
import random
import re
import subprocess
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from plantest import (PLAN_PY, PlanTestCase, clean_env, counts, findings, load_module, make_repo, requires_git,
                      who_steps)

PLAN = load_module(PLAN_PY)
GIT_SEED, TRANSLATE_SEED = 20261218, 61218
TRANSLATE_CASES = 40000

# (entry, path, matches): each pair is also checked against git (AgainstGit puts every path and entry in its sample)
CASES = [
    # '*' and '?' stay inside one path segment; a leading dot is nothing special
    ('src/*.cs', 'src/Lamp.cs', True), ('src/*.cs', 'src/a/Lamp.cs', False), ('src/*', 'src/.hidden', True),
    ('src/L?mp.cs', 'src/Lamp.cs', True), ('src/L?mp.cs', 'src/L/mp.cs', False),
    # '**' as a whole segment
    ('**', 'a/b/c.txt', True),
    ('**/Bar.cs', 'Bar.cs', True), ('**/Bar.cs', 'a/b/Bar.cs', True), ('**/Bar.cs', 'a/FooBar.cs', False),
    ('Assets/**/Foo.cs', 'Assets/Foo.cs', True), ('Assets/**/Foo.cs', 'Assets/a/b/Foo.cs', True),
    ('Assets/**/Foo.cs', 'Assets/BarFoo.cs', False),
    ('src/**', 'src/a', True), ('src/**', 'src/a/b/c', True), ('src/**', 'src', False), ('src/**', 'srcx/a', False),
    # an entry without a wildcard covers the path itself and everything below it (git reads it as a folder too)
    ('docs/Guide.md', 'docs/Guide.md', True), ('docs/Guide.md', 'docs/Guide.md.bak', False),
    ('Assets/Widget', 'Assets/Widget/Part.cs', True), ('Assets/Widget', 'Assets/WidgetX', False),
    # a trailing '/' means '/**'
    ('Assets/Widget/', 'Assets/Widget/a/b.cs', True), ('Assets/Wid*/', 'Assets/Widget/a/b.cs', True),
    ('Assets/Wid*/', 'Assets/Widget', False),
    # git's reading of the forms check reports as E-GLOB-SEGMENT
    ('Assets/Widget**', 'Assets/Widget/Part.cs', True), ('Assets/Widget**', 'Assets/Widget.meta', True),
    ('Assets/Wid?et**', 'Assets/Widget/Part.cs', False), ('Assets/Wid?et**', 'Assets/Widget.meta', True),
    ('Assets/**Widget', 'Assets/MyWidget', True), ('Assets/**Widget', 'Assets/a/Widget', False),
    ('src/***', 'src/a/b', True),
    # case counts, and '?' is one byte, as in git
    ('src/A.cs', 'src/a.cs', False), ('docs/?.md', 'docs/é.md', False), ('docs/??.md', 'docs/é.md', True),
]
# more entries for the git sample: forms near the edges of the reading
EDGE_ENTRIES = ['*', '**/**', '**/*', 'a**', 'a**/b', '**a/b', 'a/**b/**', 'a*/**', '*/**/b', 'a/**/', 'a/*/',
                '**/', '?**', 'a?**', 'a/***/b', 'a/****', 'é*', '*é', 'b/**/**/c', 'a/b', 'a/b/']


def normal(g):
    return g + '**' if g.endswith('/') else g


def random_name(rng, chars):
    name = '.'
    while name in ('.', '..') or name.lower() == '.git':
        name = ''.join(rng.choice(chars) for _ in range(rng.randint(1, 3)))
    return name


def random_entry(rng, paths):
    """An entry in any form the reading takes (well-formed or not): half built on a path of the sample."""
    if rng.random() < 0.5:
        out = []
        for s in rng.choice(paths).split('/'):
            r = rng.random()
            out.append('**' if r < 0.15 else '*' if r < 0.3 else s[:1] + '*' if r < 0.4 else s + '**' if r < 0.45
                       else '?' + s[1:] if r < 0.5 else s)
        g = '/'.join(out[:rng.randint(1, len(out))] if rng.random() < 0.2 else out)
    else:
        pieces = ['*', '**', '***', '?', 'a*', '*a', 'a**', '**a', 'a?', 'a*b', '*.a', 'a.*', 'é?']
        g = '/'.join(rng.choice(pieces) if rng.random() < 0.5 else random_name(rng, 'abA.-_ é')
                     for _ in range(rng.randint(1, 4)))
    return g + '/' if rng.random() < 0.08 else g


class GlobSemantics(PlanTestCase):
    """d7: T-1 may change Assets/**/Foo.cs, T-2 may change **/Bar.cs."""

    def who(self, path):
        res = self.plan(self.fixture('d7'), 'who', path)
        self.assertEqual(res.code, 0, res.text)
        return who_steps(res.out), res

    def test_double_star_does_not_reach_into_a_file_name(self):
        """Fixed in PT-6 (defect 7): Assets/**/Foo.cs does not cover Assets/BarFoo.cs."""
        steps, res = self.who('Assets/BarFoo.cs')
        self.assertNotIn('T-1', steps, res.text)

    def test_leading_double_star_does_not_reach_into_a_file_name(self):
        """Fixed in PT-6 (defect 7): **/Bar.cs does not cover Lib/FooBar.cs."""
        steps, res = self.who('Lib/FooBar.cs')
        self.assertNotIn('T-2', steps, res.text)

    def test_double_star_matches_zero_or_more_folders(self):
        for path in ('Assets/Foo.cs', 'Assets/A/Foo.cs', 'Assets/A/B/Foo.cs'):
            with self.subTest(path=path):
                steps, res = self.who(path)
                self.assertIn('T-1', steps, res.text)

    def test_leading_double_star_matches_at_any_depth(self):
        for path in ('Bar.cs', 'Lib/Bar.cs', 'Lib/A/Bar.cs'):
            with self.subTest(path=path):
                steps, res = self.who(path)
                self.assertIn('T-2', steps, res.text)

    def test_a_path_no_glob_covers_is_listed_by_no_step(self):
        steps, res = self.who('Docs/Readme.md')
        self.assertEqual(steps, [], res.text)


class Reading(PlanTestCase):
    def test_the_table(self):
        for g, path, expected in CASES:
            with self.subTest(entry=g, path=path):
                self.assertEqual(PLAN.glob_match(g, path), expected)

    def test_an_empty_entry_matches_nothing(self):
        """git would read an empty ':(glob)' pattern as every path; check reports it (E-GLOB-SYNTAX)."""
        for path in ('', 'a', '/a', 'a/b'):
            with self.subTest(path=path):
                self.assertFalse(PLAN.glob_match('', path))
        self.assertIsNone(PLAN.glob_rx('').folder.match(b'a/'))

    def test_the_folder_an_entry_covers_as_a_whole(self):
        """GlobRx.folder: everything in the folder matches (the reading the {dir} companions use)."""
        cases = [('src/**', 'src', True), ('src/**', 'src/a', True), ('src/**', 'srcx', False), ('**', 'a', True),
                 ('Assets/**/Gear/**', 'Assets/a/Gear', True), ('Assets/**/Gear/**', 'Assets/a/Gearx', False),
                 ('Assets/Widget', 'Assets/Widget', True), ('Assets/Widget**', 'Assets/Widget', True),
                 ('src/*.cs', 'src', False), ('src/*/**', 'src/a', True), ('src/*/**', 'src', False),
                 ('src/a.cs', 'src', False), ('Assets/Bell/', 'Assets/Bell', True)]
        for g, folder, expected in cases:
            with self.subTest(entry=g, folder=folder):
                self.assertEqual(PLAN.glob_rx(g).folder.match(folder.encode() + b'/') is not None, expected)
                if expected:        # then every path in it matches
                    for rest in ('x', 'x/y.cs', '.z'):
                        self.assertTrue(PLAN.glob_match(g, f'{folder}/{rest}'), rest)


@requires_git
class AgainstGit(PlanTestCase):
    """PT-6's stop rule: no mismatch with git. A scratch repository's index holds a seeded sample of paths (spaces,
    a non-ASCII letter, a few literal '*' and '?' in names); for each entry, git ls-files ':(glob)<entry>' lists the
    same paths as the reading (a trailing '/' passed to git as '/**'). The 150 git calls only read the index, so
    they run side by side in a few threads."""

    def test_the_reading_agrees_with_git_ls_files(self):
        rng = random.Random(GIT_SEED)
        names = 'abcA.-_ é'
        paths = {'/'.join(random_name(rng, names) + ('*' if rng.random() < 0.03 else '?' if rng.random() < 0.03
                                                       else '') for _ in range(rng.randint(1, 4))) for _ in range(160)}
        paths |= {p for _, p, _ in CASES}
        paths = sorted(p for p in paths if not any(q.startswith(p + '/') for q in paths))   # a file or a folder
        entries = [g for g, _, _ in CASES] + EDGE_ENTRIES
        while len(entries) < 150:
            entries.append(random_entry(rng, paths))
        repo = self.tempdir() / 'repo'
        repo.mkdir()
        env = clean_env()

        def git(*args, data=None):
            p = subprocess.run(['git', *args], cwd=repo, env=env, input=data, capture_output=True, timeout=60)
            self.assertEqual(p.returncode, 0, p.stderr.decode('utf-8', 'replace'))
            return p.stdout

        git('init', '-q', '-b', 'main')
        git('config', 'core.ignorecase', 'false')
        git('config', 'core.precomposeunicode', 'false')
        blob = git('hash-object', '-w', '--stdin', data=b'').decode().strip()
        git('update-index', '--add', '--index-info', data=''.join(f'100644 {blob}\t{p}\n' for p in paths).encode())
        self.assertEqual(sorted(git('ls-files', '-z').decode().split('\0')[:-1]), paths)
        with ThreadPoolExecutor(8) as pool:
            listings = list(pool.map(lambda g: git('ls-files', '-z', '--', ':(glob)' + normal(g)), entries))
        mismatches = []
        for g, listing in zip(entries, listings):
            listed = set(listing.decode().split('\0')[:-1])
            ours = {p for p in paths if PLAN.glob_match(g, p)}
            if listed != ours:
                mismatches.append((g, sorted(listed - ours)[:3], sorted(ours - listed)[:3]))
        self.assertEqual(mismatches, [], f'seed {GIT_SEED}')
        self.assertEqual(len(entries), 150)


@unittest.skipUnless(hasattr(glob, 'translate'), 'glob.translate is new in Python 3.13')
class AgainstTranslate(PlanTestCase):
    """40,000 seeded cases of well-formed entries ('**' only as a whole segment, no '***') against Python's
    glob.translate(recursive=True, include_hidden=True), plus git's rule that an entry without a wildcard covers
    everything below it (glob.translate matches only the path itself)."""

    def test_40000_seeded_cases(self):
        rng = random.Random(TRANSLATE_SEED)
        chars = 'abA.-_'
        pieces = ['*', '**', '?', 'a*', '*a', 'a?', '?a', 'a*b', '*.a', 'a.*', '*-*', '??']

        def name():
            return ''.join(rng.choice(chars) for _ in range(rng.randint(1, 3)))

        cases, hits, mismatches = 0, 0, []
        while cases < TRANSLATE_CASES:
            g = '/'.join(rng.choice(pieces) if rng.random() < 0.55 else name() for _ in range(rng.randint(1, 4)))
            if rng.random() < 0.05:
                g += '/'
            n = normal(g)
            oracle = re.compile(glob.translate(n, recursive=True, include_hidden=True, seps='/'))
            for _ in range(20):
                if rng.random() < 0.5:          # a path built to match: the wildcards filled in
                    segs = []
                    for s in n.split('/'):
                        if s == '**':
                            segs += [name() for _ in range(rng.randint(0, 2))]
                        else:
                            segs.append(''.join(''.join(rng.choice(chars) for _ in range(rng.randint(0, 2)))
                                                if c == '*' else 'a' if c == '?' else c for c in s) or 'a')
                    path = '/'.join(segs) or 'a'
                else:
                    path = '/'.join(name() for _ in range(rng.randint(1, 5)))
                expected = bool(oracle.match(path)) or path == n or path.startswith(n + '/')
                hits += expected
                cases += 1
                if PLAN.glob_match(g, path) != expected:
                    mismatches.append((g, path, expected))
        self.assertEqual(mismatches[:5], [], f'seed {TRANSLATE_SEED}')
        self.assertEqual(cases, TRANSLATE_CASES)
        self.assertGreater(hits, TRANSLATE_CASES // 4)          # the sample matches often enough to mean something


class Companions(PlanTestCase):
    """[git] companions: '{path}<text>' covers a file that goes with a file an entry matches; '{dir}<text>' one that
    goes with a folder an entry covers as a whole ('Name/**'). One level only; a direct match comes first."""

    def config(self, *templates):
        return PLAN.Config({'ids': {'step': ['T-\\d+']}, 'git': {'companions': list(templates)}})

    def test_files_and_folders(self):
        companions = self.config('{path}.meta', '{dir}.meta').companions
        cases = [
            (['Assets/Widget/Part.cs'], 'Assets/Widget/Part.cs.meta', ('Assets/Widget/Part.cs', '{path}.meta')),
            (['Assets/Widget/**'], 'Assets/Widget.meta', ('Assets/Widget/**', '{dir}.meta')),
            (['Assets/**/Gear/**'], 'Assets/a/Gear.meta', ('Assets/**/Gear/**', '{dir}.meta')),
            (['Assets/Widget'], 'Assets/Widget.meta', ('Assets/Widget', '{path}.meta')),   # it matches the path itself
            (['Assets/Widget/Part.cs'], 'Assets/Widget.meta', None),        # one file does not cover its folder
            (['Assets/Widget/Part.cs'], 'Assets/Widget/Part.cs.meta.meta', None),     # one level only
            (['Assets/Widget/*.cs'], 'Assets/Widget.meta', None),
            (['Assets/**', 'Assets/x.cs'], 'Assets/x.cs.meta', ('Assets/**', '')),    # a direct match comes first
            (['Docs/**'], 'Assets/Widget.meta', None),
        ]
        for globs, path, expected in cases:
            with self.subTest(globs=globs, path=path):
                self.assertEqual(PLAN.scope_glob(globs, path, companions), expected)
                if expected and expected[1]:
                    self.assertIsNone(PLAN.scope_glob(globs, path))     # without companions: not covered

    def test_text_before_the_placeholder(self):
        companions = self.config('cache/{path}').companions
        self.assertEqual(PLAN.scope_glob(['src/**'], 'cache/src/a.c', companions), ('src/**', 'cache/{path}'))
        self.assertIsNone(PLAN.scope_glob(['src/**'], 'cache/lib/a.c', companions))

    def test_a_bad_template_exits_2(self):
        for template in ('{path}', '{file}.meta', 'x.meta', '{path}.meta{dir}', '{path}*.bak', '{dir}.[m]'):
            with self.subTest(template=template):
                plan = self.fixture('two-step')
                with open(plan / 'plan.toml', 'a', encoding='utf-8') as f:
                    f.write(f"[git]\ncompanions = ['{template}']\n")
                res = self.plan(plan, 'check')
                self.assertEqual((res.code, res.out), (2, ''), res.text)
                self.assertIn('[git] companions', res.err)


class Lint(PlanTestCase):
    """globs: T-1 'Assets/Widget**'; T-2 (done) a bare folder shown by its own entry below it, two glued '**' and a
    '***'; T-3 seven forms git reads otherwise or refuses; T-4 six forms check accepts."""

    def test_check_reports_each_form(self):
        res = self.plan(self.fixture('globs'), 'check')
        self.assertEqual(res.code, 1, res.text)
        self.assertEqual(counts(res.out), (12, 0), res.text)
        self.assertGolden('globs/check.txt', res.out)
        errors, _ = findings(res.out)
        by_step = {}
        for e in errors:
            by_step.setdefault(e.split(':')[0], []).append(e)
        self.assertEqual({s: len(v) for s, v in by_step.items()},
                         {'steps/T-1.md': 1, 'steps/T-2.md': 4, 'steps/T-3.md': 7})

    def test_codes(self):
        codes = {g: [c for c, _ in PLAN.glob_problems(g)] for g in
                 ('Assets/Widget**', 'Assets/Wid?et**', 'Assets/**Spring', 'Assets/Bench/***', 'a**b', '/a', '!a',
                  'a[b]', 'a\\b', 'a//b', './a', 'a/../b', '', '**', '**/x', 'a/**', 'a/**/b', 'a/', 'a/b.cs', '*')}
        self.assertEqual(codes, {
            'Assets/Widget**': ['E-GLOB-SEGMENT'], 'Assets/Wid?et**': ['E-GLOB-SEGMENT'],
            'Assets/**Spring': ['E-GLOB-SEGMENT'], 'Assets/Bench/***': ['E-GLOB-SEGMENT'], 'a**b': ['E-GLOB-SEGMENT'],
            '/a': ['E-GLOB-SYNTAX'], '!a': ['E-GLOB-SYNTAX'], 'a[b]': ['E-GLOB-SYNTAX'], 'a\\b': ['E-GLOB-SYNTAX'],
            'a//b': ['E-GLOB-SYNTAX'], './a': ['E-GLOB-SYNTAX'], 'a/../b': ['E-GLOB-SYNTAX'], '': ['E-GLOB-SYNTAX'],
            '**': [], '**/x': [], 'a/**': [], 'a/**/b': [], 'a/': [], 'a/b.cs': [], '*': []})

    def test_the_message_says_how_git_reads_a_glued_double_star(self):
        msg = dict(PLAN.glob_problems('Assets/Widget**'))['E-GLOB-SEGMENT']
        self.assertIn('„**“, across folders', msg)
        self.assertIn('„Assets/Widget/**“ for the folder', msg)
        msg = dict(PLAN.glob_problems('Assets/Wid?et**'))['E-GLOB-SEGMENT']
        self.assertIn('„*“, within one name', msg)

    @requires_git
    def test_a_bare_folder_in_the_repository(self):
        """E-GLOB-BAREDIR also when only the repository's work tree shows the folder ([project] repo, a .git there);
        without a repository there, nothing is read from the disk."""
        for with_git in (True, False):
            with self.subTest(with_git=with_git):
                root = self.tempdir() / 'repo'
                files = {'Assets/Lantern/Glass.cs': 'glass\n', 'Assets/Lamp.cs': 'lamp\n'}
                if with_git:
                    make_repo(root, files, 'the lantern')
                else:
                    for rel, text in files.items():
                        (root / rel).parent.mkdir(parents=True, exist_ok=True)
                        (root / rel).write_text(text, encoding='utf-8')
                plan = self.fixture('globs', parent=root, dest_name='plan')
                with open(plan / 'plan.toml', 'a', encoding='utf-8') as f:
                    f.write('\n[project]\nrepo = ".."\n')
                step = plan / 'steps' / 'T-4.md'
                step.write_text(step.read_text(encoding='utf-8').replace(
                    '"Assets/*.asset"', '"Assets/*.asset", "Assets/Lantern", "Assets/Lamp.cs"'), encoding='utf-8')
                res = self.plan(plan, 'check')
                bare = [e for e in findings(res.out)[0] if e.startswith('steps/T-4.md')]
                self.assertEqual(bare, ['steps/T-4.md: may_change „Assets/Lantern“ names a folder, which git reads as '
                                        'the folder and everything in it: write „Assets/Lantern/**“'] if with_git
                                 else [], res.text)


class Who(PlanTestCase):
    """who lists the steps whose entries match a path as git reads them; companions do not count there."""

    def who(self, path):
        res = self.plan(self.fixture('globs'), 'who', path)
        self.assertEqual((res.code, res.err), (0, ''), res.text)
        return res.out

    def test_git_reading(self):
        cases = {
            'Assets/Widget/Arm/Bolt.cs': 'T-1          open     run 1  via Assets/Widget**\n',
            'Assets/Gear/Teeth/Cog.cs': 'T-2          done     run 1  via Assets/Gear\n',
            'Assets/Bell/Rope/Knot.txt': 'T-4          open     run 2  via Assets/Bell/\n',
            'Assets/Gadget.meta': 'no step lists it\n',
            'Assets/Gadget': 'no step lists it\n',     # v0 also listed entries that merely hold the path as text
        }
        for path, out in cases.items():
            with self.subTest(path=path):
                self.assertEqual(self.who(path), out)

    def test_an_absolute_path_under_the_repository(self):
        root = self.tempdir()
        plan = self.fixture('globs', parent=root, dest_name='plan')
        with open(plan / 'plan.toml', 'a', encoding='utf-8') as f:
            f.write('\n[project]\nrepo = ".."\n')
        res = self.plan(plan, 'who', str(Path(root) / 'Assets' / 'Widget' / 'Bolt.cs'))
        self.assertEqual(res.out, 'T-1          open     run 1  via Assets/Widget**\n', res.text)


if __name__ == '__main__':
    unittest.main()
