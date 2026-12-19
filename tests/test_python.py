"""plan.py and the Python versions (PT-3): the version gate is the first code and runs under Python 3.9, no API newer
than 3.11 without a feature check, and no project words in the tool."""
import ast
import json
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
NEWER_KEYWORDS = {'onexc', 'delete_on_close', 'suggest_on_error', 'color', 'walk_up', 'case_sensitive',
                  'recurse_symlinks', 'deprecated', 'follow_symlinks'}    # call keywords added after 3.11
OLD_KEYWORDS = {'follow_symlinks': ('os.', 'shutil.')}        # ... which these functions have had for long
# What the tools may use that Python 3.9 lacks, all of 3.10 or 3.11 (the tools need 3.11): (module, name).
NEWER_THAN_39 = {('tomllib', 'loads'), ('tomllib', 'TOMLDecodeError')}
# Run by Python 3.9: which (dotted module path, name) pairs of argv[1] it lacks.
LACKS_39 = """
import importlib, json, sys
lacking = []
for dotted, name in json.loads(sys.argv[1]):
    parts = dotted.split('.')
    try:
        obj = importlib.import_module(parts[0])
        for i, part in enumerate(parts[1:], 1):
            obj = getattr(obj, part) if hasattr(obj, part) else importlib.import_module('.'.join(parts[:i + 1]))
        if not hasattr(obj, name):
            lacking.append([dotted, name])
    except ImportError:
        lacking.append([dotted, name])
print(json.dumps(lacking))
"""
# Words of a project's own plan that belong in its plan.toml, never in plan.py.
PROJECT_WORDS = re.compile(r'Unity|[Ss]cenes?\b|[Pp]lay[Mm]ode|playmode|own.calls?|OC-|merged_notes|'
                           r'notes\.json|dropped\*?\.md|data\.md|mockups\.md|checklists|[Ll]ook checkpoint\b(?! *:)|'
                           r'\bC-\\?d|\bC-\d|[Kk]ombo|[Cc]ombos')
# rules.md is a file of every plan since PT-15 (init writes a stub; PT-18 makes it the default of [brief]), so it left
# PROJECT_WORDS; plan.py names it in exactly one line, the constant RULES_FILE.
RULES_LINE = "RULES_FILE = 'rules.md'"


def dotted(node):
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        base = dotted(node.value)
        return base + '.' + node.attr if base else None
    return None


def module_uses(tree):
    """{(module path, name)} of a tool: each 'module.name' whose first part is a module the tool imports ('os.path.join'
    gives ('os.path', 'join') and ('os', 'path')), and each 'from module import name'."""
    modules = {a.asname or a.name.split('.')[0] for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
    out = {(n.module, a.name) for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.module for a in n.names}
    for n in ast.walk(tree):
        if isinstance(n, ast.Attribute):
            base = dotted(n.value)
            if base and base.split('.')[0] in modules:
                out.add((base, n.attr))
    return out


def guarded_uses(tree):
    """The (module, name) pairs that a feature check guards, and the nodes it guards: the body of an if (or of a
    conditional expression) whose test calls hasattr or getattr with the module and the name."""
    out = {}
    for n in ast.walk(tree):
        if isinstance(n, (ast.If, ast.IfExp)):
            checks = {(dotted(c.args[0]), c.args[1].value) for c in ast.walk(n.test)
                      if isinstance(c, ast.Call) and dotted(c.func) in ('hasattr', 'getattr') and len(c.args) >= 2
                      and isinstance(c.args[1], ast.Constant)}
            body = n.body if isinstance(n.body, list) else [n.body]
            for api in checks:
                out.setdefault(api, set()).update(id(x) for b in body for x in ast.walk(b))
    return out


def old_python():
    """The version of the Command Line Tools' Python ('3.9.6'), or a reason to skip: it is missing, or it is 3.11 or
    newer (then no Python below 3.11 is at hand here, and the gate cannot be tried)."""
    if not PY39.exists():
        return None, f'{PY39} is missing'
    version = subprocess.run([str(PY39), '-I', '-c', 'import sys; print("%d.%d.%d" % sys.version_info[:3])'],
                             capture_output=True, text=True, env=clean_env(), timeout=60).stdout.strip()
    if not re.fullmatch(r'3\.(?:[0-9]|10)\.\d+', version):
        return None, f'{PY39} is Python {version or "of an unknown version"}: no Python below 3.11 here'
    return version, ''


class VersionGate(PlanTestCase):
    def test_python_3_9_gets_exit_4_and_the_message(self):
        version, why = old_python()
        if version is None:
            self.skipTest(why)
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
        """A use of a listed newer API (module.name, or from module import name) counts as checked only inside the if
        (or conditional expression) whose test asks hasattr or getattr for it; a listed newer call keyword never
        passes."""
        for tool in TOOLS:
            tree = ast.parse(tool.read_text(encoding='utf-8'))
            guarded = guarded_uses(tree)
            for n in ast.walk(tree):
                with self.subTest(tool=tool.name, line=getattr(n, 'lineno', 0)):
                    if isinstance(n, ast.Attribute):
                        api = (dotted(n.value), n.attr)
                        self.assertFalse(api in NEWER_APIS and id(n) not in guarded.get(api, ()),
                                         f'{api} needs a feature check around it')
                    if isinstance(n, ast.ImportFrom):
                        for a in n.names:
                            self.assertNotIn((n.module, a.name), NEWER_APIS, f'from {n.module} import {a.name}: '
                                                                             f'use it as {n.module}.{a.name} behind a '
                                                                             f'feature check')
                    if isinstance(n, ast.Call):
                        func = dotted(n.func) or ''
                        new = {k.arg for k in n.keywords} & NEWER_KEYWORDS
                        new -= {k for k in new if func.startswith(OLD_KEYWORDS.get(k, ('\0',)))}
                        self.assertFalse(new, ast.unparse(n))

    def test_python_3_9_has_every_module_name_the_tools_use(self):
        """Each module.name and from-import of the tools, looked up by the Command Line Tools' Python: what it lacks
        must be on the short list of 3.10 and 3.11 APIs (NEWER_THAN_39), or a newer API that the test above finds
        behind its feature check (NEWER_APIS), so an API nobody listed shows up too."""
        version, why = old_python()
        if version is None:
            self.skipTest(why)
        for tool in TOOLS:
            uses = sorted(module_uses(ast.parse(tool.read_text(encoding='utf-8'))))
            p = subprocess.run([str(PY39), '-I', '-c', LACKS_39, json.dumps(uses)], capture_output=True, text=True,
                               env=clean_env(), timeout=60)
            with self.subTest(tool=tool.name):
                self.assertEqual(p.returncode, 0, p.stderr)
                self.assertTrue(len(uses) > 20, uses)
                self.assertEqual({tuple(x) for x in json.loads(p.stdout)} - NEWER_THAN_39 - NEWER_APIS, set())


class NoProjectWords(PlanTestCase):
    def test_plan_py_holds_no_project_words(self):
        """Project words (step id styles, field names, file names of one plan) live in its plan.toml; the name of
        the rules file every plan has stands in one line, RULES_FILE's."""
        lines = PLAN_PY.read_text(encoding='utf-8').splitlines()
        hits = [f'{i}: {line.strip()}' for i, line in enumerate(lines, 1) if PROJECT_WORDS.search(line)]
        self.assertEqual(hits, [])
        rules = [line.strip() for line in lines if re.search(r'rules\.md', line)]
        self.assertEqual(len(rules), 1, rules)
        self.assertTrue(rules[0].startswith(RULES_LINE), rules)
