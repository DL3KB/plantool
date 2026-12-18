"""plan.py and the Python versions (PT-3): the version gate is the first code and runs under Python 3.9, no API newer
than 3.11 without a feature check, and no project words in the tool."""
import ast
import re
import subprocess
import unittest
from pathlib import Path

from plantest import CONVERT_NOTES, PLAN_PY, PlanTestCase, clean_env

# The Command Line Tools' Python, called by its full path: /usr/bin/python3 may open an install dialog instead.
PY39 = Path('/Library/Developer/CommandLineTools/usr/bin/python3')
TOOLS = (PLAN_PY, CONVERT_NOTES)
# APIs newer than Python 3.11 (module, attribute); a use needs a feature check such as hasattr(glob, 'translate').
NEWER_APIS = {
    ('glob', 'translate'), ('itertools', 'batched'), ('os.path', 'splitroot'), ('os.path', 'isreserved'),
    ('os', 'process_cpu_count'), ('typing', 'override'), ('typing', 'TypeAliasType'), ('warnings', 'deprecated'),
    ('copy', 'replace'), ('math', 'sumprod'), ('math', 'fma'), ('re', 'PatternError'), ('sys', 'monitoring'),
    ('random', 'binomialvariate'), ('statistics', 'kde'), ('queue', 'ShutDown'), ('base64', 'z85encode'),
    ('calendar', 'Month'), ('calendar', 'Day'), ('shutil', 'onexc'),
}
NEWER_KEYWORDS = {'onexc', 'delete_on_close', 'suggest_on_error', 'color'}      # call keywords added after 3.11
# Words of a project's own plan that belong in its plan.toml, never in plan.py.
PROJECT_WORDS = re.compile(r'Unity|[Ss]cenes?\b|[Pp]lay[Mm]ode|playmode|rules\.md|own.calls?|OC-|merged_notes|'
                           r'notes\.json|dropped\*?\.md|data\.md|mockups\.md|checklists|[Ll]ook checkpoint\b(?! *:)|'
                           r'\bC-\\?d|\bC-\d|[Kk]ombo|[Cc]ombos')


def dotted(node):
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        base = dotted(node.value)
        return base + '.' + node.attr if base else None
    return None


class VersionGate(PlanTestCase):
    @unittest.skipUnless(PY39.exists(), f'{PY39} is missing')
    def test_python_3_9_gets_exit_4_and_the_message(self):
        version = subprocess.run([str(PY39), '-I', '-c', 'import sys; print("%d.%d.%d" % sys.version_info[:3])'],
                                 capture_output=True, text=True, env=clean_env(), timeout=60).stdout.strip()
        self.assertRegex(version, r'^3\.(?:[0-9]|10)\.\d+$')
        for tool in TOOLS:
            with self.subTest(tool=tool.name):
                p = subprocess.run([str(PY39), '-I', str(tool), 'check'], cwd=self.tempdir(), capture_output=True,
                                   text=True, env=clean_env(), timeout=60)
                self.assertEqual((p.returncode, p.stdout), (4, ''), p.stderr)
                self.assertEqual(p.stderr, f'{tool.name} needs Python 3.11+, found {version}\n')

    def test_the_gate_is_the_first_code_and_tomllib_comes_after_it(self):
        for tool in TOOLS:
            with self.subTest(tool=tool.name):
                body = ast.parse(tool.read_text(encoding='utf-8')).body
                self.assertIsInstance(body[0], ast.Expr)                     # the docstring
                self.assertEqual(ast.unparse(body[1]), 'import sys')
                self.assertIsInstance(body[2], ast.If)
                self.assertEqual(ast.unparse(body[2].test), 'sys.version_info < (3, 11)')
                self.assertIn('sys.exit(4)', ast.unparse(body[2]))
                imports = [n for n in body[3:] if isinstance(n, (ast.Import, ast.ImportFrom))]
                self.assertIn('tomllib', [a.name for n in imports if isinstance(n, ast.Import) for a in n.names])

    def test_the_syntax_is_python_3_9(self):
        """A cheap check besides the real 3.9 run: the parser in 3.9 mode (it misses some newer f-strings)."""
        for tool in TOOLS:
            with self.subTest(tool=tool.name):
                ast.parse(tool.read_text(encoding='utf-8'), feature_version=(3, 9))

    def test_no_api_newer_than_3_11_without_a_feature_check(self):
        for tool in TOOLS:
            src = tool.read_text(encoding='utf-8')
            tree = ast.parse(src)
            guarded = {(dotted(n.args[0]), n.args[1].value) for n in ast.walk(tree)
                       if isinstance(n, ast.Call) and dotted(n.func) in ('hasattr', 'getattr') and len(n.args) >= 2
                       and isinstance(n.args[1], ast.Constant)}
            for n in ast.walk(tree):
                with self.subTest(tool=tool.name, line=getattr(n, 'lineno', 0)):
                    if isinstance(n, ast.Attribute):
                        api = (dotted(n.value), n.attr)
                        self.assertFalse(api in NEWER_APIS and api not in guarded, f'{api} needs a feature check')
                    if isinstance(n, ast.Call):
                        self.assertFalse({k.arg for k in n.keywords} & NEWER_KEYWORDS, ast.unparse(n))


class NoProjectWords(PlanTestCase):
    def test_plan_py_holds_no_project_words(self):
        """Project words (step id styles, field names, file names of one plan) live in its plan.toml."""
        hits = [f'{i}: {line.strip()}' for i, line in enumerate(PLAN_PY.read_text(encoding='utf-8').splitlines(), 1)
                if PROJECT_WORDS.search(line)]
        self.assertEqual(hits, [])
