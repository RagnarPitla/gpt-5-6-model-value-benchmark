import unittest

from incremental_graph import (
    Graph,
    IncrementalEngine,
    NodeExistsError,
    UnknownNodeError,
)


class ApiTests(unittest.TestCase):
    def test_constant(self):
        graph = Graph()
        graph.register("answer", lambda: 42)
        self.assertEqual(IncrementalEngine(graph).evaluate("answer"), 42)

    def test_dependencies_are_positional(self):
        graph = Graph()
        graph.register("a", lambda: 2)
        graph.register("b", lambda: 5)
        graph.register("sum", lambda a, b: a + b, ("a", "b"))
        self.assertEqual(IncrementalEngine(graph).evaluate("sum"), 7)

    def test_duplicate_registration(self):
        graph = Graph()
        graph.register("a", lambda: 1)
        with self.assertRaises(NodeExistsError):
            graph.register("a", lambda: 2)

    def test_unknown_dependency(self):
        graph = Graph()
        with self.assertRaises(UnknownNodeError):
            graph.register("a", lambda value: value, ("missing",))

    def test_unknown_evaluation(self):
        with self.assertRaises(UnknownNodeError):
            IncrementalEngine(Graph()).evaluate("missing")

    def test_nodes_preserve_registration_order(self):
        graph = Graph()
        graph.register("z", lambda: 1)
        graph.register("a", lambda: 2)
        self.assertEqual(graph.nodes(), ("z", "a"))

    def test_dependency_views(self):
        graph = Graph()
        graph.register("a", lambda: 1)
        graph.register("b", lambda a: a, ("a",))
        self.assertEqual(graph.dependencies("b"), ("a",))
        self.assertEqual(graph.dependents("a"), ("b",))

    def test_remove_leaf(self):
        graph = Graph()
        graph.register("a", lambda: 1)
        graph.remove("a")
        self.assertEqual(graph.nodes(), ())


if __name__ == "__main__":
    unittest.main()
