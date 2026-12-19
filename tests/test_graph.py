"""The graph on demand, with typed nodes: defect 8 (fixture d8); graph's text, --json, --mermaid and --out (PT-8).

PT-8 adapted the reader of the d8 tests to v1's interface: graph.json is the JSON envelope of `graph --json`, so the
nodes and edges are in its data; the reader takes the older layout too (nodes and edges at the top), so that the two
tests of defect 8 fail on the baseline for the defect itself, not for the envelope. What the tests assert is
unchanged."""
import json
import os
import shutil
import tempfile
from pathlib import Path

from plantest import FIXTURES, PlanTestCase, call_plan, run_plan, tree_bytes

D8_NODES = ['step:T-1', 'step:T-2', 'decision:Q1', 'external:parts-delivery', 'glob:src/lamp/**', 'glob:src/stand/**',
            'test:LampTests', 'test:StandTests']
D8_EDGES = [('step:T-1', 'decision:Q1', 'decisions'), ('step:T-1', 'decision:Q1', 'mentions'),
            ('step:T-1', 'glob:src/lamp/**', 'may_change'), ('step:T-1', 'test:LampTests', 'tests'),
            ('step:T-2', 'step:T-1', 'depends_on'), ('step:T-2', 'external:parts-delivery', 'needs'),
            ('step:T-2', 'glob:src/stand/**', 'may_change'), ('step:T-2', 'test:StandTests', 'tests')]


def edge_triples(g):
    return [(e['from'], e['to'], e['type']) for e in g['edges']]


class GraphNodes(PlanTestCase):
    """d8: T-1 (done) changes src/lamp/** and runs LampTests; T-2 depends on T-1, needs the external
    parts-delivery, changes src/stand/** and runs StandTests; both rely on decision Q1 or name it."""

    def graph(self):
        out = self.tempdir() / 'graph'
        res = self.plan(self.fixture('d8'), 'graph', '--out', out)
        self.assertEqual(res.code, 0, res.text)
        with open(out / 'graph.json', encoding='utf-8') as f:
            doc = json.load(f)
        return doc['data'] if 'schema' in doc else doc

    def test_every_edge_ends_at_a_node(self):
        """Fixed in PT-8 (defect 8): no dangling edge."""
        g = self.graph()
        ids = {n['id'] for n in g['nodes']}
        dangling = [e for e in g['edges'] if e['from'] not in ids or e['to'] not in ids]
        self.assertEqual(dangling, [])

    def test_needs_file_globs_and_tests_are_nodes(self):
        """Fixed in PT-8 (defect 8): the external, the glob and the test each have a node of their own."""
        ids = [n['id'] for n in self.graph()['nodes']]
        for token in ('parts-delivery', 'src/lamp/**', 'LampTests'):
            with self.subTest(token=token):
                self.assertTrue([i for i in ids if token in i], ids)

    def test_graph_without_out_writes_nothing_into_the_plan(self):
        """Fixed in PT-8 (graph on demand, files only with --out): v0 writes plan/graph/ on every call."""
        plan = self.fixture('d8')
        before = tree_bytes(plan)
        res = self.plan(plan, 'graph')
        self.assertEqual(res.code, 0, res.text)
        self.assertEqual(tree_bytes(plan), before)

    def test_the_typed_nodes_and_edges_are_pinned(self):
        g = self.graph()
        self.assertEqual([n['id'] for n in g['nodes']], D8_NODES)
        self.assertEqual([n['type'] for n in g['nodes']],
                         ['step', 'step', 'decision', 'external', 'glob', 'glob', 'test', 'test'])
        self.assertEqual(edge_triples(g), D8_EDGES)


class GraphOnDemand(PlanTestCase):
    def test_out_writes_exactly_what_json_and_mermaid_print(self):
        root = self.tempdir()
        plan = self.fixture('gates', parent=root)
        before = tree_bytes(root)
        out = self.tempdir() / 'deep' / 'graph'
        res = self.plan(plan, 'graph', '--out', out)
        self.assertEqual((res.code, res.err), (0, ''), res.text)
        self.assertEqual(res.out, f'wrote {out / "graph.json"} (16 nodes, 30 edges) and {out / "graph.md"}\n')
        self.assertEqual(sorted(os.listdir(out)), ['graph.json', 'graph.md'])
        self.assertEqual((out / 'graph.json').read_text(encoding='utf-8'), self.plan(plan, 'graph', '--json').out)
        self.assertEqual((out / 'graph.md').read_text(encoding='utf-8'), self.plan(plan, 'graph', '--mermaid').out)
        self.assertEqual(tree_bytes(root), before)
        quiet = self.plan(plan, 'graph', '--out', out, '--quiet')
        self.assertEqual((quiet.code, quiet.out, quiet.err), (0, '', ''))

    def test_a_relative_out_lands_next_to_the_plan_in_process_and_as_a_process(self):
        """call_plan runs in the plan folder's parent, as a separate process does (the run 1 review's TST-7: it ran
        in the working folder of the test run, the checkout, and a relative path landed there)."""
        for call in (call_plan, run_plan):
            with self.subTest(call=call.__name__):
                root = self.tempdir()
                plan = self.fixture('gates', parent=root)
                here = sorted(os.listdir(os.getcwd()))
                res = call(plan, 'graph', '--out', 'graph-out', '--quiet')
                self.assertEqual((res.code, res.out, res.err), (0, '', ''))
                self.assertEqual(sorted(os.listdir(root / 'graph-out')), ['graph.json', 'graph.md'])
                self.assertEqual(sorted(os.listdir(os.getcwd())), here)

    def test_mermaid_draws_one_flowchart_per_stage_with_what_still_blocks_or_waits(self):
        """gates: stage S1 (T-1 and T-4 done, T-3 waits, T-2 behind the open gate model-blue) and stage S2 (PACK
        behind two open gates). Met externals and closed steps without open dependents are left out."""
        res = self.plan(self.fixture('gates'), 'graph', '--mermaid')
        self.assertEqual(res.code, 0, res.text)
        text = res.out
        self.assertEqual([line for line in text.splitlines() if line.startswith('## ')],
                         ['## S1: Lanterns', '## S2: The package'])
        self.assertEqual(text.count('```mermaid\nflowchart LR\n'), 2)
        self.assertIn('  external_model_blue{{"model-blue (open)"}}:::gate\n', text)
        self.assertIn('  external_model_blue -. gate .-> step_T_2\n', text)
        self.assertIn('  external_checklist_signed -. gate .-> step_PACK\n', text)
        self.assertIn('  step_T_3["T-3 Blue lantern glass"]:::wait\n', text)
        self.assertIn('  step_T_3 --> step_T_5\n', text)
        for met in ('model_red', 'model_green', 'workshop_ready'):
            self.assertNotIn(met, text)

    def test_a_stage_without_open_steps_has_no_flowchart(self):
        plan = self.fixture('rich-sample')
        for sid in ('T-3', 'T-4'):
            p = plan / 'steps' / f'{sid}.md'
            p.write_text(p.read_text(encoding='utf-8').replace('status = "open"', 'status = "done"')
                         .replace('commit = ""', 'commit = "abc1234"'), encoding='utf-8')
        res = self.plan(plan, 'graph', '--mermaid')
        self.assertEqual((res.code, res.out), (0, '# Plan graph: rich-sample\n\nOrder: A\n\n'), res.text)

    def test_a_reference_to_nothing_gives_no_edge(self):
        """An unknown dependency and decision, a free-text need and a section number that does not exist: no node,
        so no edge (check reports each of them)."""
        plan = self.fixture('rich-sample')
        p = plan / 'steps' / 'T-4.md'
        p.write_text(p.read_text(encoding='utf-8')
                     .replace('depends_on = ["T-3"]', 'depends_on = ["T-3", "T-99"]')
                     .replace('needs = []', 'needs = ["the harbor master\'s go"]')
                     .replace('decisions = ["X1"]', 'decisions = ["X1", "Z7"]')
                     .replace('own_calls = []', 'own_calls = [9]'), encoding='utf-8')
        res = call_plan(plan, 'graph', '--json')
        self.assertEqual(res.code, 0, res.text)
        g = json.loads(res.out)['data']
        ids = {n['id'] for n in g['nodes']}
        self.assertEqual([e for e in g['edges'] if e['from'] not in ids or e['to'] not in ids], [])
        self.assertEqual(sorted((e['to'], e['type']) for e in g['edges'] if e['from'] == 'step:T-4'),
                         [('decision:X1', 'decisions'), ('glob:Assets/Beacon/Data/TideTable.asset', 'may_change'),
                          ('glob:Docs/Harbor.md', 'may_change'), ('step:T-3', 'depends_on')])
        doc = json.loads(call_plan(plan, 'check', '--json').out)
        self.assertEqual(sorted(f['code'] for f in doc['errors'] + doc['warnings'] if f['step'] == 'T-4'),
                         ['E-DECISION-UNKNOWN', 'E-DEP-UNKNOWN', 'E-FIELD-REF', 'W-NEED-TEXT'])

    def test_ids_of_different_kinds_never_clash(self):
        """A test named like a step and an external named like a decision are nodes of their own; Mermaid ids stay
        unique when two step ids read the same once their signs become '_' (T-1 and T_1)."""
        plan = self.fixture('gates')
        (plan / 'plan.toml').write_text((plan / 'plan.toml').read_text(encoding='utf-8')
                                        .replace("'PACK']", "'PACK', 'T_\\d+']"), encoding='utf-8')
        p = plan / 'steps' / 'T-2.md'
        p.write_text(p.read_text(encoding='utf-8').replace('tests = []', 'tests = ["T-1"]')
                     .replace('gates = ["model-red", "model-blue", "model-green"]', 'gates = ["Q1"]'), encoding='utf-8')
        with open(plan / 'externals.toml', 'a', encoding='utf-8') as f:
            f.write('\n[[external]]\nid = "Q1"\ntitle = "An approval named like a decision"\nkind = "approval"\n'
                    'status = "open"\nmode = "gate"\n')
        q = plan / 'steps' / 'T_1.md'
        q.write_text((plan / 'steps' / 'T-5.md').read_text(encoding='utf-8').replace('id = "T-5"', 'id = "T_1"'),
                     encoding='utf-8')
        s1 = plan / 'stages' / 'S1.toml'
        s1.write_text(s1.read_text(encoding='utf-8').replace('"T-5", "REV-1"]', '"T-5", "REV-1", "T_1"]'),
                      encoding='utf-8')
        g = json.loads(call_plan(plan, 'graph', '--json').out)['data']
        ids = [n['id'] for n in g['nodes']]
        self.assertEqual(len(ids), len(set(ids)))
        for key in ('step:T-1', 'test:T-1', 'decision:Q1', 'external:Q1', 'step:T_1'):
            self.assertIn(key, ids)
        self.assertIn(('step:T-2', 'test:T-1', 'tests'), edge_triples(g))
        self.assertIn(('step:T-2', 'external:Q1', 'gates'), edge_triples(g))
        mermaid = call_plan(plan, 'graph', '--mermaid').out
        self.assertIn('  step_T_1["T-1 Lantern frames"]:::done\n', mermaid)
        self.assertIn('  step_T_1_2["T_1 Blue lantern hook cover"]:::open\n', mermaid)

    def test_every_fixture_graphs_without_a_dangling_edge(self):
        """On a copy of every fixture, which stays byte-identical."""
        root = Path(tempfile.mkdtemp(prefix='plantest-'))
        self.addCleanup(shutil.rmtree, root, True)
        for fixture in sorted(p.name for p in FIXTURES.iterdir() if p.is_dir()):
            shutil.copytree(FIXTURES / fixture, root / fixture)
        before = tree_bytes(root)
        for fixture in sorted(p.name for p in FIXTURES.iterdir() if p.is_dir()):
            with self.subTest(fixture=fixture):
                res = call_plan(root / fixture, 'graph', '--json')
                self.assertEqual(res.code, 0, res.text)
                g = json.loads(res.out)['data']
                ids = [n['id'] for n in g['nodes']]
                self.assertEqual(len(ids), len(set(ids)))
                self.assertTrue(all(i.startswith(n['type'] + ':') for i, n in zip(ids, g['nodes'])))
                self.assertEqual([e for e in g['edges'] if e['from'] not in ids or e['to'] not in ids], [])
        self.assertEqual(tree_bytes(root), before)
