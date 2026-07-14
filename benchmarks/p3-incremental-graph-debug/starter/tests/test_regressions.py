import threading
import unittest

from incremental_graph import CycleError, Graph, IncrementalEngine


class RegressionTests(unittest.TestCase):
    def test_transitive_reverse_invalidation(self):
        source = {"value": 2}
        graph = Graph()
        graph.register("source", lambda: source["value"])
        graph.register("double", lambda value: value * 2, ("source",))
        graph.register("display", lambda value: f"<{value}>", ("double",))
        engine = IncrementalEngine(graph)
        self.assertEqual(engine.evaluate("display"), "<4>")
        source["value"] = 3
        self.assertEqual(engine.invalidate("source"), ("source", "double", "display"))
        self.assertEqual(engine.evaluate("display"), "<6>")

    def test_concurrent_diamond_shares_one_computation(self):
        entered = threading.Event()
        contender = threading.Event()
        release = threading.Event()
        calls = 0
        calls_lock = threading.Lock()

        def shared():
            nonlocal calls
            with calls_lock:
                calls += 1
                current = calls
            if current == 1:
                entered.set()
            else:
                contender.set()
            self.assertTrue(release.wait(2))
            return 10

        graph = Graph()
        graph.register("shared", shared)
        graph.register("left", lambda value: value + 1, ("shared",))
        graph.register("right", lambda value: value + 2, ("shared",))
        engine = IncrementalEngine(graph)
        engine._wait_observer = lambda name: contender.set() if name == "shared" else None
        results = {}

        first = threading.Thread(target=lambda: results.setdefault("left", engine.evaluate("left")))
        second = threading.Thread(target=lambda: results.setdefault("right", engine.evaluate("right")))
        first.start()
        self.assertTrue(entered.wait(2))
        second.start()
        self.assertTrue(contender.wait(2))
        release.set()
        first.join(2)
        second.join(2)
        self.assertFalse(first.is_alive() or second.is_alive())
        self.assertEqual(results, {"left": 11, "right": 12})
        self.assertEqual(calls, 1)

    def test_true_cycle_has_complete_stable_path(self):
        graph = Graph()
        graph.register("a", lambda: 1)
        graph.register("b", lambda value: value, ("a",))
        graph.register("c", lambda value: value, ("b",))
        graph.replace("a", dependencies=("c",))
        with self.assertRaises(CycleError) as caught:
            IncrementalEngine(graph).evaluate("a")
        self.assertEqual(caught.exception.path, ("a", "c", "b", "a"))

    def test_exception_is_retried(self):
        calls = 0

        def flaky():
            nonlocal calls
            calls += 1
            if calls == 1:
                raise RuntimeError("first attempt")
            return 7

        graph = Graph()
        graph.register("flaky", flaky)
        engine = IncrementalEngine(graph)
        with self.assertRaises(RuntimeError):
            engine.evaluate("flaky")
        self.assertEqual(engine.evaluate("flaky"), 7)
        self.assertEqual(calls, 2)

    def test_invalidation_order_is_stable(self):
        graph = Graph()
        graph.register("root", lambda: 1)
        graph.register("zeta", lambda value: value, ("root",))
        graph.register("alpha", lambda value: value, ("root",))
        graph.register("final", lambda z, a: z + a, ("zeta", "alpha"))
        engine = IncrementalEngine(graph)
        self.assertEqual(
            engine.invalidate("root"), ("root", "zeta", "alpha", "final")
        )


if __name__ == "__main__":
    unittest.main()
