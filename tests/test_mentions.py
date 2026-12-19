"""Decision mentions, aliases and step mentions: defects 2 and 3 and the minor ones (fixtures d2, d3, minor-ids,
minor-look), and the decision register and mention grammar of PT-4 (supersession chains, who decided, ignore
directives and their count, value-like tokens that do not read, every text field scanned)."""
import random
import re
import time

from plantest import PLAN_PY, PlanTestCase, counts, findings, load_module, naming

PLAN = load_module(PLAN_PY)

D2_DECISIONS = '''\
[[decision]]
id = "D8"
value = "b+c"
status = "binding"
meaning = "The lamp blinks blue (b) and cyan (c), never amber (a)."
date = "2026-01-05"
aliases = ["W8"]

[[decision]]
id = "LC2"
value = "Q1 a, Q2 a"
status = "binding"
meaning = "Keep the size (Q1 a) and the colour (Q2 a)."
date = "2026-01-05"

[[decision]]
id = "X1"
value = "one table for the tides"
status = "orchestrator"
meaning = "A text value: never compared."
date = "2026-01-06"
'''

STATUS = ('status = { binding = "in_force", orchestrator = "in_force", open = "open", superseded = "replaced", '
          'info = "not_ours" }')


def step(sid, body='', decisions=(), **fields):
    """A step file of the d2 fixture's shape (v0's fields), with fields added or replaced."""
    fm = {'id': sid, 'title': f'Step {sid}', 'stage': 'S1', 'run': 1, 'kind': 'build', 'status': 'open',
          'commit': '', 'hours': [1.0, 2.0], 'depends_on': [], 'needs': [], 'decisions': list(decisions),
          'own_calls': [], 'merged_notes': [], 'scenes': 'none', 'may_change': ['src/**'], 'tests': [],
          'playmode': False, 'stop_rules': []}
    fm.update(fields)
    lines = []
    for k, v in fm.items():
        if isinstance(v, bool):
            v = 'true' if v else 'false'
        elif isinstance(v, str):
            v = '"' + v.replace('\\', '\\\\').replace('"', '\\"') + '"'
        elif isinstance(v, list):
            v = '[' + ', '.join(('"' + x.replace('"', '\\"') + '"') if isinstance(x, str) else repr(x)
                                for x in v) + ']'
        lines.append(f'{k} = {v}')
    return '+++\n' + '\n'.join(lines) + '\n+++\n' + body + '\n'


class GrammarCase(PlanTestCase):
    """A copy of d2 whose steps are replaced: write(T-n=body, ...) gives a plan with those steps in run 1."""

    def write(self, decisions=D2_DECISIONS, config=(STATUS,), toml_extra='', **bodies):
        """config: lines for plan.toml's [decisions] table; toml_extra: text appended to plan.toml."""
        plan = self.fixture('d2')
        for f in (plan / 'steps').iterdir():
            f.unlink()
        (plan / 'decisions.toml').write_text(decisions, encoding='utf-8')
        names = sorted(bodies, key=lambda s: int(s.split('_')[1]))
        for name in names:
            sid = name.replace('_', '-')
            body = bodies[name]
            text = body if body.startswith('+++') else step(sid, body, decisions=['D8', 'LC2', 'X1'])
            (plan / 'steps' / f'{sid}.md').write_text(text, encoding='utf-8')
        ids = ', '.join('"' + n.replace('_', '-') + '"' for n in names)
        (plan / 'stages' / 'S1.toml').write_text(
            f'[[stage]]\nid = "S1"\ntitle = "Stage one"\n\n[[run]]\nid = 1\nstage = "S1"\ntitle = "Mentions"\n'
            f'steps = [{ids}]\n', encoding='utf-8')
        toml = (plan / 'plan.toml').read_text(encoding='utf-8')
        self.assertIn('\n[decisions]\n', toml)
        toml = toml.replace('\n[decisions]\n', '\n[decisions]\n' + ''.join(line + '\n' for line in config), 1)
        (plan / 'plan.toml').write_text(toml + toml_extra, encoding='utf-8')
        return plan

    def check(self, plan):
        res = self.plan(plan, 'check')
        self.assertNoTraceback(res)
        errors, warnings = findings(res.out)
        return errors, warnings, res


class MentionForms(PlanTestCase):
    """d2: D8 = b+c and LC2 = "Q1 a, Q2 a". T-1 to T-5 each say a wrong value after one separator form, T-6 says
    "D8 a short clip", T-7 says "LC2 Q1 b"; T-8 says every form with a right value and holds an ignore line."""
    FORMS = {'T-1': 'D8 = a', 'T-2': 'D8: a', 'T-3': 'D8 (a)', 'T-4': 'D8 „a“', 'T-5': 'D8 → a'}

    def errors(self):
        res = self.plan(self.fixture('d2'), 'check')
        self.assertEqual(res.code, 1, res.text)
        return findings(res.out)[0], res

    def test_every_separator_form_with_a_wrong_value_is_an_error(self):
        """Fixed in PT-4 (defect 2): '=', ':', '( )', '„ “' and '→' between the id and a wrong value are errors."""
        errors, res = self.errors()
        for step_id, form in self.FORMS.items():
            with self.subTest(form=form):
                self.assertTrue(naming(errors, step_id, 'D8'), f'{form} in {step_id} not reported:\n{res.text}')

    def test_a_letter_followed_by_a_word_is_an_error(self):
        """Already so on v0 and kept: "D8 a short clip" is a wrong answer (a true article needs an ignore line)."""
        errors, res = self.errors()
        self.assertTrue(naming(errors, 'T-6', 'D8'), res.text)

    def test_a_wrong_labelled_sub_answer_is_an_error(self):
        """Fixed in PT-4 (defect 2): "LC2 Q1 b" against LC2 = "Q1 a, Q2 a" is an error."""
        errors, res = self.errors()
        self.assertTrue(naming(errors, 'T-7', 'LC2'), res.text)

    def test_right_values_and_ignore_lines_are_no_error(self):
        """Every form with a right value, right sub-answers, and a line with "plan-check: ignore D8: <reason>"."""
        errors, res = self.errors()
        self.assertEqual(naming(errors, 'T-8'), [], res.text)

    def test_the_d2_check_output_is_pinned(self):
        """The messages quote each mention as written; the summary counts the mentions compared and the ignore
        directives (PT-4)."""
        res = self.plan(self.fixture('d2'), 'check')
        self.assertEqual(res.code, 1, res.text)
        self.assertGolden('d2/check.txt', res.out)


class Grammar(GrammarCase):
    """The grammar beyond d2: every configured separator, labelled sub-answers, text values, and the value-like
    tokens that do not read (a warning, never silence)."""

    def test_every_configured_separator_and_a_pair_of_them(self):
        """'D8->a' too: a separator that starts with '-' may follow the id without a space (the run 1 review's
        BEH-6: the id's boundary did not let it, so the mention went unchecked)."""
        wrong = ['D8 = a', 'D8: a', 'D8 (a)', 'D8 „a“', 'D8 "a"', 'D8 → a', 'D8 -> a', 'D8: „a“', 'D8=a',
                 'W8 = a', 'D8 b and a', 'D8 (b/a)', 'D8->a', 'D8-> a', 'W8->a']
        right = ['D8 = b', 'D8: c', 'D8 (b+c)', 'D8 „b and c“', 'D8 "c"', 'D8 → b', 'D8 -> c', 'D8: „b“', 'D8=c',
                 'W8 = b', 'D8 b and c', 'D8 (c/b)', 'D8->b', 'D8->c']
        bodies = {f'T_{i}': f'The lamp: {form} here.' for i, form in enumerate(wrong + right, 1)}
        errors, warnings, res = self.check(self.write(**bodies))
        self.assertEqual(warnings, [], res.text)
        for i, form in enumerate(wrong + right, 1):
            with self.subTest(form=form):
                hits = naming(errors, f'T-{i}')
                self.assertEqual(len(hits), 1 if form in wrong else 0, res.text)
                if form in wrong:
                    self.assertIn(f'mentions „{form}“ but D8 = b+c (binding)', hits[0])
        self.assertEqual(counts(res.out), (len(wrong), 0))
        self.assertIn(f'; {len(wrong) + len(right)} mentions checked, 0 suppressions', res.out)

    def test_labelled_sub_answers_are_checked_per_label(self):
        cases = {'LC2 Q1 a': 0, 'LC2: Q2 a': 0, 'LC2 Q1 a, Q2 a': 0, 'LC2 (Q1 a and Q2 a)': 0, 'LC2 Q2 = a': 0,
                 'LC2 Q1 b': 1, 'LC2 Q1 a, Q2 b': 1, 'LC2 Q3 a': 1, 'LC2 = Q2 c': 1}
        bodies = {f'T_{i}': f'The harbor follows {form}.' for i, form in enumerate(cases, 1)}
        errors, warnings, res = self.check(self.write(**bodies))
        self.assertEqual(warnings, [], res.text)
        for i, (form, n) in enumerate(cases.items(), 1):
            with self.subTest(form=form):
                self.assertEqual(len(naming(errors, f'T-{i}', 'LC2')), n, res.text)
        self.assertIn(f'; {len(cases)} mentions checked, ', res.out)

    def test_a_label_that_is_also_a_decision_id_is_read_once(self):
        decisions = D2_DECISIONS + '\n[[decision]]\nid = "Q1"\nvalue = "b"\nstatus = "binding"\nmeaning = "m"\n' \
                                   'date = "2026-01-05"\n'
        errors, warnings, res = self.check(self.write(decisions, T_1=step('T-1', 'LC2 Q1 a. Q1 b alone.',
                                                                          decisions=['LC2', 'Q1'])))
        self.assertEqual((errors, warnings), ([], []), res.text)
        self.assertIn('; 2 mentions checked, ', res.out)

    def test_a_text_value_is_not_compared(self):
        errors, warnings, res = self.check(self.write(T_1='X1: a short note. X1 b. X1 = c.'))
        self.assertEqual((errors, warnings), ([], []), res.text)
        self.assertIn('; 0 mentions checked, ', res.out)

    def test_a_value_like_token_that_does_not_read_is_a_warning(self):
        cases = {'D8 = f': 'f is no answer letter', 'D8: x.': 'x is no answer letter',
                 'LC2 a': 'answered per label', 'LC2 = z': 'z is no answer letter',
                 'LC2 Q1 f': 'f is no answer letter', 'D8 Q1 b': 'D8 has no labelled sub-answers'}
        bodies = {f'T_{i}': f'The lamp follows {form} here.' for i, form in enumerate(cases, 1)}
        errors, warnings, res = self.check(self.write(**bodies))
        self.assertEqual(errors, [], res.text)
        self.assertEqual(res.code, 0, res.text)
        for i, (form, why) in enumerate(cases.items(), 1):
            with self.subTest(form=form):
                hits = naming(warnings, f'T-{i}')
                self.assertEqual(len(hits), 1, res.text)
                self.assertIn(why, hits[0])

    def test_words_and_ids_without_an_answer_are_no_mention(self):
        body = ('D8: about half. D8 (stunned). D8, then LC2. D8s and D8-like. D8\'s look. LC2: the grip. '
                'X1 (a listed one). D8 f here. D8-a and D8-b-c. D8->.')
        errors, warnings, res = self.check(self.write(T_1=body))
        self.assertEqual((errors, warnings), ([], []), res.text)
        self.assertIn('; 0 mentions checked, ', res.out)


class NameScan(PlanTestCase):
    """Grammar.names finds decision ids and aliases as whole words through a tree of their characters (word_trie),
    so that the cost per place in a text barely grows with the number of names (the run 1 review's SAF-3: one
    alternative per name made check grow with text times names)."""
    SEED = 20261219

    def grammar(self, separators=('=', '->')):
        return PLAN.Config({'ids': {'step': ['T-\\d+']}, 'decisions': {'separators': list(separators)}}).grammar

    def test_the_tree_finds_what_the_plain_alternation_finds(self):
        """Seeded: random names that share prefixes, random texts made of them; the longest name that fits wins."""
        rng = random.Random(self.SEED)
        g = self.grammar()
        for n in range(200):
            names = sorted({''.join(rng.choice('DLCX1') for _ in range(rng.randint(1, 4))) for _ in range(12)})
            plain = re.compile(r'(?<![\w/.-])(' + PLAN.alternation(names) + r')' + g.boundary)
            text = ' '.join(rng.choice(names + ['D', '1', 'x', '->', '-', '/', '.', 'and']) +
                            rng.choice(['', ' ', '->', '-', '.', '=b']) for _ in range(30))
            with self.subTest(seed=self.SEED, case=n, names=names, text=text):
                self.assertEqual([(m.start(1), m.group(1)) for m in g.names(names).finditer(text)],
                                 [(m.start(1), m.group(1)) for m in plain.finditer(text)])

    def test_ten_thousand_names_cost_about_what_a_hundred_cost(self):
        """Best of five: a 10 KB text scanned with 10,000 mixed-prefix names takes less than three times what it
        takes with 100 (one alternative per name took about 75 times as long; the tree about 1.1 times)."""
        rng = random.Random(self.SEED)
        g = self.grammar()
        prefixes = ['A', 'B', 'C', 'D', 'F', 'G', 'H', 'K', 'LC', 'X']
        many = [f'{rng.choice(prefixes)}{n}' for n in range(10000)]
        text = ' '.join(rng.choice(['the', 'lamp', 'D12 b', 'LC7 Q1 a', 'K40:', 'X9 (c)', 'and', 'pier']) for _ in
                        range(1900))
        self.assertGreater(len(text), 10000)
        times = []
        for names in (many[:100], many):
            rx = g.names(names)
            best = float('inf')
            for _ in range(5):
                t = time.perf_counter()
                rx.findall(text)
                best = min(best, time.perf_counter() - t)
            times.append(best)
        self.assertLess(times[1], 3 * times[0], times)


class IgnoreDirectives(GrammarCase):
    """[decisions] ignore (default "plan-check: ignore"): "<marker> <id>: <reason>" skips that id's mentions on its
    line; v0's form ("<marker>", "<marker>: <reason>") skips the whole line. Each directive is counted."""
    ARTICLE = 'The intro uses D8 a short clip at dusk, as D8 b says.'

    def test_the_article_is_an_error_until_an_ignore_directive_names_it(self):
        cases = {
            '': 1,
            ' plan-check: ignore D8: an English article, not an answer': 0,
            ' plan-check: ignore W8: an English article, named by its alias': 0,
            ' plan-check: ignore LC2: names another decision': 1,
            ' plan-check: ignore: the whole line (v0)': 0,
            ' (plan-check: ignore)': 0,
        }
        bodies = {f'T_{i}': self.ARTICLE + tail for i, tail in enumerate(cases, 1)}
        errors, warnings, res = self.check(self.write(**bodies))
        self.assertEqual(warnings, [], res.text)
        for i, (tail, n) in enumerate(cases.items(), 1):
            with self.subTest(directive=tail):
                self.assertEqual(len(naming(errors, f'T-{i}', 'D8')), n, res.text)
        self.assertEqual(counts(res.out), (2, 0), res.text)
        self.assertTrue(res.out.rstrip().endswith(f', {len(cases) - 1} suppressions'), res.out)

    def test_a_directive_skips_only_the_ids_it_names(self):
        body = ('D8 a short clip, as LC2 Q1 b says, after T-9. plan-check: ignore D8: an article\n'
                'D8 a short clip, after T-9. plan-check: ignore D8, T-9: an article and a removed step\n'
                'D8 a short clip, after T-9. plan-check: ignore: v0 skips everything')
        errors, warnings, res = self.check(self.write(T_1=body))
        self.assertEqual([e.split(': ')[0] for e in errors], ['steps/T-1.md:1'], res.text)
        self.assertIn('LC2 Q1 b', errors[0])
        self.assertEqual([w.split(': ')[0] for w in warnings], ['steps/T-1.md:1'], res.text)
        self.assertIn('T-9', warnings[0])
        self.assertIn('; 1 mentions checked, 3 suppressions', res.out)

    def test_the_reason_is_not_read_and_forbidden_lines_stay_checked(self):
        toml = '\n[[forbid]]\npattern = \'^TODO\\b\'\nmessage = "an open TODO"\n'
        body = 'TODO keep D8 b. plan-check: ignore D8: the quote D8 a and LC2 Q1 b'
        errors, warnings, res = self.check(self.write(toml_extra=toml, T_1=body))
        self.assertEqual(errors, ['steps/T-1.md:1: an open TODO'], res.text)
        self.assertIn('; 0 mentions checked, 1 suppressions', res.out)

    def test_an_unknown_id_makes_it_v0s_line_wide_form_and_warns(self):
        """The directive still skips the whole line (v0's form), but no longer silently: a typo in its id list would
        hide every check on the line, so check warns (W-MENTION-IGNORE; the run 1 review's BEH-8)."""
        errors, warnings, res = self.check(self.write(T_1='D8 a and LC2 Q1 b. plan-check: ignore D9, W8: a typo'))
        self.assertEqual((errors, warnings), ([], [
            'steps/T-1.md:1: the ignore directive names D9, which is no decision, alias or step id, so it skips the '
            'whole line: fix the id, or write „plan-check: ignore: <reason>“ to skip the line']), res.text)
        self.assertIn('; 0 mentions checked, 1 suppressions', res.out)
        errors, warnings, res = self.check(self.write(T_1='D8 b here. plan-check: ignore: a quote with a colon: x'))
        self.assertEqual((errors, warnings), ([], []), res.text)       # v0's own form draws no warning

    def test_the_marker_comes_from_the_config(self):
        plan = self.write(config=(STATUS, 'ignore = "skip-check"'), T_1=self.ARTICLE + ' skip-check D8: an article',
                          T_2=self.ARTICLE + ' plan-check: ignore D8: the default marker, not this plan\'s')
        errors, warnings, res = self.check(plan)
        self.assertEqual(naming(errors, 'T-1'), [], res.text)
        self.assertEqual(len(naming(errors, 'T-2', 'D8')), 1, res.text)


class TextFields(PlanTestCase):
    """minor-look: D2 = b. T-1's look, T-2's scenes and T-3's stop_rules each say "D2 a"."""

    def errors(self, plan=None):
        res = self.plan(plan or self.fixture('minor-look'), 'check')
        return findings(res.out)[0], res

    def test_a_wrong_value_inside_look_is_an_error(self):
        """Fixed in PT-4 (minor: look not scanned): every text field is scanned."""
        errors, res = self.errors()
        self.assertTrue(naming(errors, 'T-1', 'D2'), res.text)

    def test_a_wrong_value_inside_scenes_is_an_error(self):
        """Fixed in PT-4 (minor: every field the schema marks as text is scanned, scenes included)."""
        errors, res = self.errors()
        self.assertTrue(naming(errors, 'T-2', 'D2'), res.text)

    def test_a_wrong_value_inside_stop_rules_is_an_error(self):
        """Already so on v0 and kept."""
        errors, res = self.errors()
        self.assertTrue(naming(errors, 'T-3', 'D2'), res.text)

    def test_the_text_flag_decides_and_the_place_names_the_field(self):
        """Only fields with text = true (and the core stop_rules) are scanned; each item of a list is a text."""
        plan = self.fixture('minor-look')
        toml = (plan / 'plan.toml').read_text(encoding='utf-8')
        toml = toml.replace('look = { type = "str", text = true,', 'look = { type = "str",')
        toml += 'cues = { type = "list[str]", text = true }\n'
        (plan / 'plan.toml').write_text(toml, encoding='utf-8')
        t1 = plan / 'steps' / 'T-1.md'
        t1.write_text(t1.read_text(encoding='utf-8').replace('look = ', 'cues = ["fine", "low as in D2 a"]\nlook = '),
                      encoding='utf-8')
        errors, res = self.errors(plan)
        places = sorted(e.split(': ')[0] for e in errors)
        self.assertEqual(places, ['steps/T-1.md (cues):1', 'steps/T-2.md (scenes):1',
                                  'steps/T-3.md (stop_rules):1'], res.text)


class AliasCollisions(PlanTestCase):
    """d3: D2's alias is D1, which is also a decision id; D3 and D4 both claim the alias W3. T-1 names D1, T-2
    names W3."""

    def test_an_alias_equal_to_another_id_is_an_error(self):
        """Fixed in PT-4 (defect 3): check reports the alias D1."""
        res = self.plan(self.fixture('d3'), 'check')
        errors = findings(res.out)[0]
        self.assertTrue([e for e in naming(errors, 'D1') if 'alias' in e.lower()], res.text)
        self.assertEqual(res.code, 1, res.text)

    def test_an_alias_used_twice_is_an_error(self):
        """Fixed in PT-4 (defect 3): check reports the alias W3."""
        res = self.plan(self.fixture('d3'), 'check')
        errors = findings(res.out)[0]
        self.assertTrue([e for e in naming(errors, 'W3') if 'alias' in e.lower()], res.text)
        self.assertEqual(res.code, 1, res.text)

    def test_brief_of_a_step_naming_the_colliding_alias_exits_1(self):
        """Fixed in PT-4 (defect 3): v0 prints D2's value for D1; v1's brief stops with exit 1 and the message."""
        res = self.plan(self.fixture('d3'), 'brief', 'T-1')
        self.assertEqual(res.code, 1, res.text)
        self.assertIn('alias', res.text.lower())

    def test_brief_of_a_step_naming_the_twice_used_alias_exits_1(self):
        """Fixed in PT-4 (defect 3): W3 means D3 or D4; brief stops with exit 1 and the message."""
        res = self.plan(self.fixture('d3'), 'brief', 'T-2')
        self.assertEqual(res.code, 1, res.text)
        self.assertIn('alias', res.text.lower())

    def test_the_errors_name_the_decisions_and_the_steps(self):
        res = self.plan(self.fixture('d3'), 'check')
        errors = findings(res.out)[0]
        self.assertEqual(errors, [
            'decisions.toml: alias D1 of D2 is also a decision id',
            'decisions.toml: alias W3 is used by D3 and D4',
            'steps/T-1.md: decisions: D1 is ambiguous (alias D1 of D2 is also a decision id)',
            'steps/T-2.md: decisions: W3 is ambiguous (alias W3 is used by D3 and D4)'], res.text)

    def test_brief_prints_nothing_on_stdout_and_a_clean_step_still_gets_its_brief(self):
        plan = self.fixture('d3')
        res = self.plan(plan, 'brief', 'T-1')
        self.assertEqual(res.out, '', res.text)
        self.assertEqual(res.err.splitlines(), ['ERROR: decisions.toml: alias D1 of D2 is also a decision id',
                                                'plan.py: brief T-1: the step names D1; fix decisions.toml first'])
        t1 = plan / 'steps' / 'T-1.md'
        t1.write_text(t1.read_text(encoding='utf-8').replace('decisions = ["D1"]', 'decisions = ["D3"]'),
                      encoding='utf-8')
        res = self.plan(plan, 'brief', 'T-1')
        self.assertEqual(res.code, 0, res.text)
        self.assertIn('- D3 = c (binding, 2026-01-05)', res.out)
        t1.write_text(t1.read_text(encoding='utf-8') + 'As W3 says.\n', encoding='utf-8')
        res = self.plan(plan, 'brief', 'T-1')
        self.assertEqual((res.code, res.out), (1, ''), res.text)

    def test_affects_of_an_ambiguous_name_exits_1(self):
        res = self.plan(self.fixture('d3'), 'affects', 'W3')
        self.assertEqual((res.code, res.out), (1, ''), res.text)
        self.assertIn('alias W3 is used by D3 and D4', res.err)


class Register(GrammarCase):
    """decisions.toml: status names through [decisions] status, supersession chains, who decided."""
    BASE = ('[[decision]]\nid = "D8"\nvalue = "b+c"\nstatus = "binding"\nmeaning = "m"\ndate = "2026-01-05"\n\n'
            '[[decision]]\nid = "LC2"\nvalue = "Q1 a, Q2 a"\nstatus = "binding"\nmeaning = "m"\ndate = "2026-01-05"\n'
            '\n[[decision]]\nid = "X1"\nvalue = "a text"\nstatus = "orchestrator"\nmeaning = "m"\n'
            'date = "2026-01-05"\n')

    @staticmethod
    def decision(did, value='a', status='binding', **more):
        extra = ''.join(f'{k} = "{v}"\n' for k, v in more.items())
        return (f'\n[[decision]]\nid = "{did}"\nvalue = "{value}"\nstatus = "{status}"\nmeaning = "m"\n'
                f'date = "2026-01-05"\n{extra}')

    def test_a_chain_of_two_ends_in_force_and_mentions_name_its_end(self):
        decisions = (self.BASE + self.decision('D3', status='superseded', superseded_by='D4') +
                     self.decision('D4', status='superseded', superseded_by='D5') + self.decision('D5', 'b'))
        plan = self.write(decisions, T_1='The gulls as D3 a said.', T_2=step('T-2', 'Fine.', decisions=['D4']))
        errors, warnings, res = self.check(plan)
        self.assertEqual(errors, ['steps/T-1.md:1: mentions „D3 a“ but D3 is superseded (by D4, now D5)',
                                  'steps/T-2.md: uses superseded decision D4 (by D5)'], res.text)

    def test_a_loop_and_a_chain_that_ends_in_an_open_question_are_errors(self):
        decisions = (self.BASE + self.decision('D3', status='superseded', superseded_by='D4') +
                     self.decision('D4', status='superseded', superseded_by='D3') +
                     self.decision('D6', status='superseded', superseded_by='D7') +
                     self.decision('D7', 'not answered yet', 'open') +
                     self.decision('D9', status='superseded', superseded_by='D99') +
                     self.decision('D10', status='superseded'))
        errors, warnings, res = self.check(self.write(decisions, T_1='Nothing here.'))
        self.assertEqual(errors, [
            'decisions.toml: D3: the supersession chain loops: D3 → D4 → D3',
            'decisions.toml: D6: the supersession chain D6 → D7 ends in D7, which is open, not in force',
            "decisions.toml: D9: superseded_by 'D99' is not a decision",
            'decisions.toml: D10: superseded_by is missing'], res.text)      # not "superseded_by None"

    def test_who_decided_is_derived_from_the_status_and_checked(self):
        decisions = (self.BASE + self.decision('D3', decided_by='orchestrator') +
                     self.decision('D4', decided_by='boss') +
                     self.decision('D5', status='orchestrator', decided_by='developer'))
        plan = self.write(decisions, config=(STATUS, 'decided_by = { orchestrator = "orchestrator" }'),
                          T_1='Nothing here.')
        errors, warnings, res = self.check(plan)
        self.assertEqual(errors, [
            "decisions.toml: D4: decided_by 'boss' not in ['developer', 'orchestrator']",
            "decisions.toml: D5: decided_by 'developer', but the status 'orchestrator' says 'orchestrator'"],
            res.text)
        tool = load_module(PLAN_PY)
        loaded = tool.Plan(str(plan), tool.load_config(str(plan / 'plan.toml'), str(plan)))
        self.assertEqual({d: loaded.decided_by(d) for d in ('D8', 'X1', 'D3', 'D5')},
                         {'D8': 'developer', 'X1': 'orchestrator', 'D3': 'orchestrator', 'D5': 'developer'})
        plan = self.write(decisions[:len(self.BASE)], config=(STATUS, 'deciders = ["team", "lead"]'),
                          T_1='Nothing here.')
        loaded = tool.Plan(str(plan), tool.load_config(str(plan / 'plan.toml'), str(plan)))
        self.assertEqual({loaded.decided_by(d) for d in loaded.decisions}, {'team'})

    def test_status_names_come_from_the_config(self):
        decisions = self.decision('D1', 'b', 'agreed') + self.decision('D2', status='gone', superseded_by='D1')
        plan = self.write(decisions, config=('status = { agreed = "in_force", gone = "replaced" }',),
                          T_1=step('T-1', 'D1 a and D2 b.', decisions=['D1']))
        errors, warnings, res = self.check(plan)
        self.assertEqual(errors, ['steps/T-1.md:1: mentions „D1 a“ but D1 = b (agreed)',
                                  'steps/T-1.md:1: mentions „D2 b“ but D2 is gone (by D1)'], res.text)


class StepIds(PlanTestCase):
    """minor-ids: step ids T-<n> (configured in plan.toml); T-2's text mentions T-1 and the missing T-7."""

    def test_a_mention_of_a_missing_step_is_reported(self):
        """Fixed in PT-3 (minor: v0 knew only C-<n> step ids; v1 takes them from [ids] step): the mention of T-7 is
        reported."""
        res = self.plan(self.fixture('minor-ids'), 'check')
        errors, warnings = findings(res.out)
        self.assertTrue(naming(errors + warnings, 'T-7'), res.text)

    def test_a_mention_of_an_existing_step_is_not_reported(self):
        res = self.plan(self.fixture('minor-ids'), 'check')
        errors, warnings = findings(res.out)
        self.assertEqual(naming(errors + warnings, 'T-1'), [], res.text)

    def test_an_ignore_directive_may_name_a_step_id(self):
        plan = self.fixture('minor-ids')
        t2 = plan / 'steps' / 'T-2.md'
        t2.write_text(re.sub(r'(which does not exist\.)', r'\1 plan-check: ignore T-7: a removed step',
                             t2.read_text(encoding='utf-8')), encoding='utf-8')
        res = self.plan(plan, 'check')
        self.assertEqual(findings(res.out), ([], []), res.text)
        self.assertIn('; 1 mentions checked, 1 suppressions', res.out)


class Affects(GrammarCase):
    """affects <decision> lists the steps that name it in their front matter or mention it in any text field."""

    def test_affects_reads_every_text_field_and_every_form(self):
        plan = self.write(T_1=step('T-1', 'Nothing.', decisions=[], stop_rules=['Stop if D8: a is asked.']),
                          T_2=step('T-2', 'D8 b here. plan-check: ignore D8: a quote', decisions=[]),
                          T_3=step('T-3', 'Nothing.', decisions=['W8']),
                          T_4=step('T-4', 'LC2 (Q1 a) only.', decisions=[]))
        res = self.plan(plan, 'affects', 'D8')
        self.assertEqual(res.code, 0, res.text)
        self.assertEqual([line.split()[0] for line in res.out.splitlines()[1:]], ['T-1', 'T-3'], res.text)
        errors, warnings, res = self.check(plan)
        self.assertEqual(naming(warnings, 'T-1', 'D8'), ['steps/T-1.md: the text names D8; add to front matter '
                                                         'decisions'], res.text)
