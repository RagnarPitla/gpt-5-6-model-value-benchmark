import unittest

from incremental_graph import Graph, IncrementalEngine


class CachingTests(unittest.TestCase):
    def test_value_is_cached(self):
        calls = []
        graph = Graph()
        graph.register("a", lambda: calls.append("a") or 3)
        engine = IncrementalEngine(graph)
        self.assertEqual((engine.evaluate("a"), engine.evaluate("a")), (3, 3))
        self.assertEqual(calls, ["a"])

    def test_direct_invalidation_recomputes_target(self):
        calls = []
        graph = Graph()
        graph.register("a", lambda: calls.append("a") or len(calls))
        engine = IncrementalEngine(graph)
        self.assertEqual(engine.evaluate("a"), 1)
        self.assertEqual(engine.invalidate("a"), ("a",))
        self.assertEqual(engine.evaluate("a"), 2)

    def test_replace_recomputes_replaced_node(self):
        graph = Graph()
        graph.register("a", lambda: 1)
        engine = IncrementalEngine(graph)
        self.assertEqual(engine.evaluate("a"), 1)
        graph.replace("a", lambda: 2)
        self.assertEqual(engine.evaluate("a"), 2)

    def test_unrelated_branch_stays_cached(self):
        calls = {"a": 0, "b": 0}
        graph = Graph()
        graph.register("a", lambda: calls.__setitem__("a", calls["a"] + 1) or 1)
        graph.register("b", lambda: calls.__setitem__("b", calls["b"] + 1) or 2)
        engine = IncrementalEngine(graph)
        self.assertEqual(engine.evaluate_many(("a", "b")), {"a": 1, "b": 2})
        engine.invalidate("a")
        self.assertEqual(engine.evaluate("b"), 2)
        self.assertEqual(calls["b"], 1)

    def test_evaluate_many_preserves_order(self):
        graph = Graph()
        graph.register("b", lambda: 2)
        graph.register("a", lambda: 1)
        result = IncrementalEngine(graph).evaluate_many(("a", "b"))
        self.assertEqual(tuple(result), ("a", "b"))

    def test_initial_exception_is_propagated(self):
        graph = Graph()
        graph.register("a", lambda: (_ for _ in ()).throw(RuntimeError("boom")))
        with self.assertRaisesRegex(RuntimeError, "boom"):
            IncrementalEngine(graph).evaluate("a")


if __name__ == "__main__":
    unittest.main()
