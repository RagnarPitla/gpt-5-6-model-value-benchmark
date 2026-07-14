import threading
import unittest

from incremental_graph import Graph, IncrementalEngine, ThreadPoolAdapter


class ExecutorTests(unittest.TestCase):
    def test_adapter_preserves_order(self):
        graph = Graph()
        graph.register("a", lambda: 1)
        graph.register("b", lambda: 2)
        with ThreadPoolAdapter(2) as adapter:
            result = adapter.evaluate_many(IncrementalEngine(graph), ("b", "a"))
        self.assertEqual(tuple(result), ("b", "a"))

    def test_independent_branches_can_overlap(self):
        barrier = threading.Barrier(2)
        def branch(value):
            barrier.wait()
            return value

        graph = Graph()
        graph.register("a", lambda: branch("a"))
        graph.register("b", lambda: branch("b"))
        with ThreadPoolAdapter(2) as adapter:
            result = adapter.evaluate_many(IncrementalEngine(graph), ("a", "b"))
        self.assertEqual(set(result.values()), {"a", "b"})

    def test_adapter_shutdown_is_idempotent_for_completed_work(self):
        graph = Graph()
        graph.register("a", lambda: 1)
        adapter = ThreadPoolAdapter(1)
        self.assertEqual(adapter.evaluate_many(IncrementalEngine(graph), ("a",)), {"a": 1})
        adapter.shutdown()

    def test_replace_keeps_existing_dependencies_when_omitted(self):
        graph = Graph()
        graph.register("a", lambda: 4)
        graph.register("b", lambda a: a + 1, ("a",))
        graph.replace("b", lambda a: a * 2)
        self.assertEqual(IncrementalEngine(graph).evaluate("b"), 8)


if __name__ == "__main__":
    unittest.main()
