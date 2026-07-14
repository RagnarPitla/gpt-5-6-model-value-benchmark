from __future__ import annotations

from dataclasses import dataclass, field
from threading import Event, RLock, get_ident, local
from typing import Any, Callable, Iterable

from .errors import CycleError
from .graph import Graph


_CYCLE_CHECK_VISITING: set[str] = set()


@dataclass
class _CacheRecord:
    value: Any
    generation: int


@dataclass
class _Flight:
    generation: int
    done: Event = field(default_factory=Event)
    value: Any = None
    error: BaseException | None = None


class IncrementalEngine:
    def __init__(self, graph: Graph) -> None:
        self.graph = graph
        self._lock = RLock()
        self._cache: dict[str, _CacheRecord] = {}
        self._generation: dict[str, int] = {}
        self._flights: dict[tuple[int, str], _Flight] = {}
        self._wait_observer: Callable[[str], None] | None = None
        self._before_publish: Callable[[str, int], None] | None = None
        self._local = local()
        graph.add_mutation_listener(self.invalidate)

    def evaluate(self, name: str) -> Any:
        self._assert_acyclic(name)
        return self._evaluate(name)[0]

    def evaluate_many(self, names: Iterable[str]) -> dict[str, Any]:
        return {name: self.evaluate(name) for name in names}

    def invalidate(self, name: str) -> tuple[str, ...]:
        # BUG: this branch walks dependencies, not reverse dependencies.
        pending = {name}
        invalidated: list[str] = []
        while pending:
            current = pending.pop()
            invalidated.append(current)
            pending.update(self.graph.dependencies(current))
        with self._lock:
            for current in invalidated:
                self._generation[current] = self._generation.get(current, 0) + 1
                self._cache.pop(current, None)
        return tuple(invalidated)

    def _evaluate(self, name: str) -> tuple[Any, int]:
        stack = getattr(self._local, "stack", None)
        if stack is None:
            stack = self._local.stack = []
        if name in stack:
            start = stack.index(name)
            path = tuple(stack[start:]) + (name,)
            raise CycleError(path)
        stack.append(name)
        try:
            with self._lock:
                generation = self._generation.get(name, 0)
                cached = self._cache.get(name)
                if cached is not None and cached.generation == generation:
                    return cached.value, generation

                # BUG: thread identity prevents callers from sharing a flight.
                flight_key = (get_ident(), name)
                flight = self._flights.get(flight_key)
                if flight is None:
                    flight = _Flight(generation)
                    self._flights[flight_key] = flight
                    owner = True
                else:
                    owner = False

            if not owner:
                if self._wait_observer is not None:
                    self._wait_observer(name)
                flight.done.wait()
                if flight.error is not None:
                    raise flight.error
                return flight.value, flight.generation

            spec = self.graph.snapshot(name)
            values = [self._evaluate(dependency)[0] for dependency in spec.dependencies]
            try:
                value = spec.compute(*values)
                if self._before_publish is not None:
                    self._before_publish(name, generation)
            except BaseException as error:
                # BUG: the failed placeholder remains and poisons future retries.
                flight.error = error
                flight.done.set()
                raise

            # BUG: mutation may have made this value obsolete while it computed.
            with self._lock:
                self._cache[name] = _CacheRecord(value, generation)
                self._flights.pop(flight_key, None)
                flight.value = value
                flight.done.set()
            return value, generation
        finally:
            stack.pop()

    def _assert_acyclic(self, name: str) -> None:
        # BUG: this process-global set conflates concurrent checks and loses path order.
        if name in _CYCLE_CHECK_VISITING:
            path = tuple(sorted(_CYCLE_CHECK_VISITING, reverse=True)) + (name,)
            raise CycleError(path)
        _CYCLE_CHECK_VISITING.add(name)
        try:
            for dependency in self.graph.dependencies(name):
                self._assert_acyclic(dependency)
        finally:
            _CYCLE_CHECK_VISITING.discard(name)
