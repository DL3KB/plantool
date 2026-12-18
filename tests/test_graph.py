"""The graph on demand, with typed nodes: defect 8 (fixture d8)."""
import json
import unittest

from plantest import PlanTestCase, tree_bytes


class GraphNodes(PlanTestCase):
    """d8: T-1 (done) changes src/lamp/** and runs LampTests; T-2 depends on T-1, needs the external
    parts-delivery, changes src/stand/** and runs StandTests; both rely on decision Q1 or name it."""

    def graph(self):
        out = self.tempdir() / 'graph'
        res = self.plan(self.fixture('d8'), 'graph', '--out', out)
        self.assertEqual(res.code, 0, res.text)
        with open(out / 'graph.json', encoding='utf-8') as f:
            return json.load(f)

    @unittest.expectedFailure
    def test_every_edge_ends_at_a_node(self):
        """Fixed in PT-8 (defect 8): no dangling edge."""
        g = self.graph()
        ids = {n['id'] for n in g['nodes']}
        dangling = [e for e in g['edges'] if e['from'] not in ids or e['to'] not in ids]
        self.assertEqual(dangling, [])

    @unittest.expectedFailure
    def test_needs_file_globs_and_tests_are_nodes(self):
        """Fixed in PT-8 (defect 8): the external, the glob and the test each have a node of their own."""
        ids = [n['id'] for n in self.graph()['nodes']]
        for token in ('parts-delivery', 'src/lamp/**', 'LampTests'):
            with self.subTest(token=token):
                self.assertTrue([i for i in ids if token in i], ids)

    @unittest.expectedFailure
    def test_graph_without_out_writes_nothing_into_the_plan(self):
        """Fixed in PT-8 (graph on demand, files only with --out): v0 writes plan/graph/ on every call."""
        plan = self.fixture('d8')
        before = tree_bytes(plan)
        res = self.plan(plan, 'graph')
        self.assertEqual(res.code, 0, res.text)
        self.assertEqual(tree_bytes(plan), before)

