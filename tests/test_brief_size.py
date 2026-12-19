"""Brief size (PT-18): brief reports the bytes and the estimated tokens (bytes / 4, rounded) of its text and of the
files every agent also reads ([brief] also_read; by default the plan's rules.md when the plan folder holds one): as
the last line of the text and as "size" in --json, with the warning W-BRIEF-SIZE above [brief] max_tokens (0: no
limit, the default). Synthetic sizes on copies of the two-step fixture, which has no rules.md of its own."""
import json

from plantest import PLAN_PY, PlanTestCase, load_module
from test_output import envelope

PLAN = load_module(PLAN_PY)
RULES = '# Rule\n' + 'é' * 1995 + 'ab\n'      # 4000 bytes in UTF-8 (é is two), 1000 tokens; 3999 characters
RULES_BYTES, RULES_TOKENS = 4000, 1000


class BriefSize(PlanTestCase):
    def setUp(self):
        self.p = self.fixture('two-step')

    def config(self, text):
        with open(self.p / 'plan.toml', 'a', encoding='utf-8') as f:
            f.write('\n' + text + '\n')

    def write(self, name, text, newline='\n'):
        with open(self.p / name, 'w', encoding='utf-8', newline=newline) as f:
            f.write(text)

    def brief(self, *args):
        """(the text brief prints, its size line, the size in --json, the --json warnings, stderr in text)."""
        res = self.plan(self.p, 'brief', 'T-2', *args)
        self.assertEqual(res.code, 0, res.text)
        quiet = self.plan(self.p, '--quiet', 'brief', 'T-2', *args)
        self.assertEqual((quiet.code, quiet.err), (0, res.err))
        self.assertEqual(res.out[:len(quiet.out)], quiet.out)
        line = res.out[len(quiet.out):]
        self.assertTrue(line.startswith('\nBrief size: ') and line.endswith('\n') and line.count('\n') == 2, line)
        doc = envelope(self.plan(self.p, 'brief', 'T-2', '--json', *args), 'brief')
        self.assertEqual(doc['ok'], True)
        return quiet.out, line.strip(), doc['data']['size'], doc['warnings'], res.err

    def test_the_tokens_are_the_bytes_over_four_rounded(self):
        for n, tokens in ((0, 0), (1, 0), (2, 1), (3, 1), (4, 1), (6, 2), (10, 3), (64000, 16000), (64002, 16001)):
            self.assertEqual(PLAN.est_tokens(n), tokens, n)

    def test_without_a_rules_file_the_brief_alone(self):
        text, line, size, warnings, err = self.brief()
        n = len(text.encode('utf-8'))
        self.assertEqual(size, {'brief': {'bytes': n, 'tokens': PLAN.est_tokens(n)}, 'also_read': [],
                                'total': {'bytes': n, 'tokens': PLAN.est_tokens(n)}, 'max_tokens': None})
        self.assertEqual(line, f'Brief size: {n} bytes (≈ {PLAN.est_tokens(n)} tokens)')
        self.assertEqual((warnings, err), ([], ''))

    def test_the_rules_file_counts_by_default_in_utf8_bytes_with_lf_line_ends(self):
        self.write('rules.md', RULES, newline='\r\n')            # 4002 bytes on disk, read as 4000
        step = self.p / 'steps' / 'T-2.md'
        step.write_text(step.read_text(encoding='utf-8') + 'Größe: ü counts two bytes.\n', encoding='utf-8')
        text, line, size, warnings, err = self.brief()
        n = len(text.encode('utf-8'))
        self.assertGreater(n, len(text))
        self.assertEqual(size['brief'], {'bytes': n, 'tokens': PLAN.est_tokens(n)})
        self.assertEqual(size['also_read'], [{'file': 'rules.md', 'bytes': RULES_BYTES, 'tokens': RULES_TOKENS}])
        total = n + RULES_BYTES
        self.assertEqual(size['total'], {'bytes': total, 'tokens': PLAN.est_tokens(total)})
        self.assertEqual(line, f'Brief size: {n} bytes (≈ {PLAN.est_tokens(n)} tokens); also read: rules.md '
                               f'{RULES_BYTES} bytes (≈ {RULES_TOKENS} tokens); total {total} bytes '
                               f'(≈ {PLAN.est_tokens(total)} tokens)')
        self.assertEqual((warnings, err), ([], ''))

    def test_raw_counts_the_text_as_written(self):
        """A decision reference shows as the decision in the brief and as written with --raw: each size is that of
        the text it goes with."""
        step = self.p / 'steps' / 'T-2.md'
        step.write_text(step.read_text(encoding='utf-8') + 'Keeps {Q1}.\n', encoding='utf-8')
        shown, _, size, _, _ = self.brief()
        raw, _, raw_size, _, _ = self.brief('--raw')
        self.assertIn('Keeps Q1 = a (binding, 2026-01-05).', shown)
        self.assertIn('Keeps {Q1}.', raw)
        self.assertEqual((size['brief']['bytes'], raw_size['brief']['bytes']),
                         (len(shown.encode('utf-8')), len(raw.encode('utf-8'))))
        self.assertGreater(size['brief']['bytes'], raw_size['brief']['bytes'])

    def test_also_read_lists_the_files_in_its_order_and_warns_about_a_missing_one(self):
        """Paths are relative to the plan folder and may leave it; the default rules.md counts only when listed."""
        self.write('rules.md', RULES)
        self.write('guide.md', 'g' * 99 + '\n')
        (self.p.parent / 'AGENTS.md').write_text('a' * 39 + '\n', encoding='utf-8')
        self.config('[brief]\nalso_read = ["guide.md", "missing.md", "../AGENTS.md"]')
        text, line, size, warnings, err = self.brief()
        n = len(text.encode('utf-8'))
        self.assertEqual(size['also_read'], [{'file': 'guide.md', 'bytes': 100, 'tokens': 25},
                                             {'file': '../AGENTS.md', 'bytes': 40, 'tokens': 10}])
        self.assertEqual(size['total']['bytes'], n + 140)
        self.assertIn('; also read: guide.md 100 bytes (≈ 25 tokens), ../AGENTS.md 40 bytes (≈ 10 tokens); total ',
                      line)
        msg = ('[brief] also_read names missing.md, which is not a file (the paths are relative to the plan folder): '
               'its size is left out')
        self.assertEqual(warnings, [{'code': 'W-BRIEF-READ', 'where': 'plan.toml', 'step': '', 'msg': msg}])
        self.assertEqual(err, f'warning: plan.toml: {msg}\n')

    def test_an_empty_list_reads_no_file(self):
        self.write('rules.md', RULES)
        self.config('[brief]\nalso_read = []')
        _, line, size, warnings, _ = self.brief()
        self.assertEqual((size['also_read'], size['total'], warnings), ([], size['brief'], []))
        self.assertNotIn('also read', line)

    def test_a_warning_above_max_tokens_and_none_at_it(self):
        self.write('rules.md', RULES)
        _, _, size, _, _ = self.brief()
        tokens = size['total']['tokens']
        self.config(f'[brief]\nmax_tokens = {tokens}')
        _, line, size, warnings, err = self.brief()
        self.assertEqual((size['max_tokens'], warnings, err), (tokens, [], ''))
        self.assertTrue(line.endswith(f'; limit {tokens} tokens'), line)
        (self.p / 'plan.toml').write_text(f'[ids]\nstep = [\'T-\\d+\']\n[brief]\nmax_tokens = {tokens - 1}\n',
                                          encoding='utf-8')
        _, line, size, warnings, err = self.brief()
        msg = (f'the brief of T-2 and rules.md come to ≈ {tokens} tokens ({size["total"]["bytes"]} bytes), above '
               f'[brief] max_tokens = {tokens - 1}: every agent on this step reads all of it')
        self.assertEqual(warnings, [{'code': 'W-BRIEF-SIZE', 'where': 'steps/T-2.md', 'step': 'T-2', 'msg': msg}])
        self.assertEqual(err, f'warning: steps/T-2.md: {msg}\n')
        self.assertTrue(line.endswith(f'; limit {tokens - 1} tokens'), line)

    def test_check_computes_no_brief(self):
        """The limit is brief's warning: check, even with --strict, reports nothing about sizes."""
        self.write('rules.md', RULES)
        self.config('[brief]\nmax_tokens = 1')
        self.assertEqual(self.brief()[3][0]['code'], 'W-BRIEF-SIZE')
        res = self.plan(self.p, 'check', '--strict')
        self.assertEqual(res.code, 0, res.text)
        self.assertNotIn('BRIEF', res.text)

    def test_bad_values_are_configuration_errors(self):
        for text, err in (('max_tokens = -1', '[brief] max_tokens must be 0 (no limit) or a number of tokens'),
                          ('max_tokens = "many"', '[brief] max_tokens must be an integer'),
                          ('max_tokens = 1.5', '[brief] max_tokens must be an integer'),
                          ('also_read = "rules.md"', '[brief] also_read must be a list of strings'),
                          ('also_read = [""]', '[brief] also_read must name files relative to the plan folder')):
            with self.subTest(text=text):
                (self.p / 'plan.toml').write_text(f'[ids]\nstep = [\'T-\\d+\']\n[brief]\n{text}\n', encoding='utf-8')
                res = self.plan(self.p, 'brief', 'T-2')
                self.assertEqual((res.code, res.out), (2, ''), res.text)
                self.assertIn(err, res.err)


class SizeInJson(PlanTestCase):
    def test_size_is_the_last_key_of_brief(self):
        doc = json.loads(self.plan(self.fixture('two-step'), 'brief', 'T-2', '--json').out)
        self.assertEqual(list(doc['data'])[-2:], ['dependents', 'size'])
